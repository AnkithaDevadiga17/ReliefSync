import json
import uuid

from flask import Blueprint, current_app, g, jsonify, request, send_file, session

from config.db import get_db_connection
import scope
from volunteer_verification import (
    IDENTITY_DIRECTORY,
    create_area_notifications,
    document_fingerprint,
    evaluate_document,
    read_identity_upload,
    run_document_ocr,
)


volunteer_verification_bp = Blueprint(
    "volunteer_verification",
    __name__,
)

def _role():
    return str(g.current_user["role"]).strip().lower()


def _reviewer_role():
    return _role() in {"coordinator", "ngo"}


def _review_access_error():
    if not _reviewer_role():
        return jsonify({
            "success": False,
            "message": "Only coordinators assigned to this disaster area can review volunteer applications.",
        }), 403
    return None


def _application(cursor, volunteer_id, lock=False):
    cursor.execute(
        f"""
        SELECT
            v.volunteer_id,
            v.user_id,
            v.location_id AS area_id,
            v.full_name,
            v.email,
            v.phone,
            v.address,
            v.skills,
            v.availability,
            v.verification_status,
            v.registered_at,
            l.location_name AS area_name,
            l.district,
            l.state,
            doc.document_id,
            doc.submitted_at,
            doc.storage_key,
            doc.original_filename,
            doc.mime_type,
            doc.file_size,
            doc.ocr_status,
            doc.extracted_name,
            doc.readability,
            doc.name_match,
            doc.duplicate_document,
            doc.verification_flags,
            doc.reviewer_id,
            doc.reviewer_remarks,
            doc.reviewed_at
        FROM volunteers AS v
        LEFT JOIN locations AS l ON l.location_id = v.location_id
        LEFT JOIN volunteer_identity_documents AS doc
            ON doc.volunteer_id = v.volunteer_id
           AND doc.is_current = 1
        WHERE v.volunteer_id = %s
        {"FOR UPDATE" if lock else ""}
        """,
        (volunteer_id,),
    )
    return cursor.fetchone()


def _reviewer_can_access_area(cursor, area_id):
    current_scope = scope.current()
    if current_scope is None:
        return False
    return any(
        scoped_area == area_id
        for _, scoped_area in current_scope.pairs
    )


def _reviewer_disasters(cursor, area_id):
    current_scope = scope.current()
    disaster_ids = sorted(
        disaster_id
        for disaster_id, scoped_area in current_scope.pairs
        if scoped_area == area_id
    ) if current_scope else []
    if not disaster_ids:
        return []
    placeholders = ", ".join(["%s"] * len(disaster_ids))
    cursor.execute(
        f"""
        SELECT d.disaster_id, d.disaster_type
        FROM disaster_areas AS da
        INNER JOIN disasters AS d ON d.disaster_id = da.disaster_id
        WHERE da.location_id = %s
          AND d.disaster_id IN ({placeholders})
        ORDER BY d.disaster_id
        """,
        (area_id, *disaster_ids),
    )
    return cursor.fetchall()


def _serialize_application(application):
    row = dict(application)
    raw_flags = row.pop("verification_flags", None)
    try:
        row["verification_flags"] = json.loads(raw_flags or "[]")
    except (TypeError, ValueError):
        row["verification_flags"] = ["verification_flags_unreadable"]
    row.pop("storage_key", None)
    row.pop("fingerprint", None)
    return row


def _scoped_applications_query():
    return """
        SELECT
            v.volunteer_id,
            v.full_name,
            v.email,
            v.phone,
            v.location_id AS area_id,
            l.location_name AS area_name,
            l.district,
            v.verification_status,
            v.registered_at,
            doc.document_id,
            doc.submitted_at,
            doc.ocr_status,
            doc.extracted_name,
            doc.readability,
            doc.name_match,
            doc.duplicate_document,
            doc.verification_flags
        FROM volunteers AS v
        LEFT JOIN locations AS l ON l.location_id = v.location_id
        LEFT JOIN volunteer_identity_documents AS doc
            ON doc.volunteer_id = v.volunteer_id
           AND doc.is_current = 1
        WHERE v.verification_status IN (
            'Pending', 'Processing', 'Checks Passed', 'Flagged for Review'
        )
          AND EXISTS (
              SELECT 1
              FROM disaster_areas AS da
              INNER JOIN user_disaster_scope AS uds
                  ON uds.disaster_id = da.disaster_id
                 AND uds.user_id = %s
              WHERE da.location_id = v.location_id
                AND (
                    NOT EXISTS (
                        SELECT 1
                        FROM user_area_scope AS limited_area
                        WHERE limited_area.user_id = uds.user_id
                          AND limited_area.disaster_id = da.disaster_id
                    )
                    OR EXISTS (
                        SELECT 1
                        FROM user_area_scope AS matching_area
                        WHERE matching_area.user_id = uds.user_id
                          AND matching_area.disaster_id = da.disaster_id
                          AND matching_area.location_id = da.location_id
                    )
                )
          )
        ORDER BY v.registered_at ASC, v.volunteer_id ASC
    """


def _notify_applicant(cursor, user_id, volunteer_id, status, remarks):
    if not user_id:
        return
    if status == "Approved":
        notif_type = "volunteer_approved"
        title = "Volunteer application approved"
        message = "Your volunteer verification is approved. You are eligible for assignments when available."
    elif status == "Rejected":
        notif_type = "volunteer_rejected"
        title = "Volunteer application not approved"
        message = f"Your application was not approved. Reviewer remarks: {remarks}"
    else:
        notif_type = "volunteer_resubmission"
        title = "Identity document resubmission requested"
        message = f"Please sign in and upload a replacement identity document. Reviewer remarks: {remarks}"
    cursor.execute(
        """
        INSERT INTO notifications (
            recipient_user_id, notif_type, title, message, link, ref_id
        )
        VALUES (%s, %s, %s, %s, '/dashboard', %s)
        """,
        (user_id, notif_type, title, message[:500], volunteer_id),
    )


@volunteer_verification_bp.get("/volunteer-verifications/queue")
def verification_queue():
    access_error = _review_access_error()
    if access_error:
        return access_error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(_scoped_applications_query(), (session["user_id"],))
            applications = cursor.fetchall()
            for application in applications:
                try:
                    flags = json.loads(application.get("verification_flags") or "[]")
                except (TypeError, ValueError):
                    flags = ["verification_flags_unreadable"]
                create_area_notifications(
                    cursor,
                    application["volunteer_id"],
                    application["full_name"],
                    application["area_id"],
                    application.get("area_name") or "Affected area",
                    application.get("submitted_at") or application["registered_at"],
                    application["verification_status"],
                    flags,
                )
                application["verification_flags"] = flags
        connection.commit()
        return jsonify({"success": True, "data": applications}), 200
    except Exception:
        if connection:
            connection.rollback()
        current_app.logger.exception("Could not load volunteer verification queue.")
        return jsonify({
            "success": False,
            "message": "Unable to load volunteer applications.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.get("/volunteer-verifications/exceptions")
def verification_exceptions():
    if _role() != "admin":
        return jsonify({"success": False, "message": "Admin access required."}), 403

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    v.volunteer_id,
                    v.full_name,
                    v.location_id AS area_id,
                    l.location_name AS area_name,
                    l.district,
                    v.verification_status,
                    v.registered_at
                FROM volunteers AS v
                LEFT JOIN locations AS l ON l.location_id = v.location_id
                WHERE v.verification_status IN (
                    'Pending', 'Processing', 'Checks Passed', 'Flagged for Review'
                )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM disaster_areas AS da
                      INNER JOIN disasters AS d
                          ON d.disaster_id = da.disaster_id
                      INNER JOIN user_disaster_scope AS uds
                          ON uds.disaster_id = da.disaster_id
                      INNER JOIN users AS coordinator
                          ON coordinator.user_id = uds.user_id
                      WHERE da.location_id = v.location_id
                        AND LOWER(d.status) IN ('reported', 'active', 'monitoring')
                        AND LOWER(coordinator.role) IN ('coordinator', 'ngo')
                        AND coordinator.is_active = 1
                        AND coordinator.account_status = 'active'
                        AND (
                            NOT EXISTS (
                                SELECT 1
                                FROM user_area_scope AS limited_area
                                WHERE limited_area.user_id = coordinator.user_id
                                  AND limited_area.disaster_id = da.disaster_id
                            )
                            OR EXISTS (
                                SELECT 1
                                FROM user_area_scope AS matching_area
                                WHERE matching_area.user_id = coordinator.user_id
                                  AND matching_area.disaster_id = da.disaster_id
                                  AND matching_area.location_id = da.location_id
                            )
                        )
                  )
                ORDER BY v.registered_at ASC
                """
            )
            applications = cursor.fetchall()
        return jsonify({
            "success": True,
            "message": "Assign an active coordinator to this exact disaster and affected area using User Management. The coordinator will then receive the application in their review queue.",
            "data": applications,
        }), 200
    except Exception:
        current_app.logger.exception("Could not load unassigned volunteer applications.")
        return jsonify({
            "success": False,
            "message": "Unable to load unassigned volunteer applications.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.get("/volunteer-verifications/notifications")
def reviewer_notifications():
    access_error = _review_access_error()
    if access_error:
        return access_error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(_scoped_applications_query(), (session["user_id"],))
            applications = cursor.fetchall()
            for application in applications:
                try:
                    flags = json.loads(application.get("verification_flags") or "[]")
                except (TypeError, ValueError):
                    flags = ["verification_flags_unreadable"]
                create_area_notifications(
                    cursor,
                    application["volunteer_id"],
                    application["full_name"],
                    application["area_id"],
                    application.get("area_name") or "Affected area",
                    application.get("submitted_at") or application["registered_at"],
                    application["verification_status"],
                    flags,
                )
            cursor.execute(
                """
                SELECT n.notification_id, n.notif_type, n.title, n.message,
                       n.link, n.ref_id, n.is_read, n.created_at
                FROM notifications AS n
                WHERE n.recipient_user_id = %s
                  AND EXISTS (
                      SELECT 1
                      FROM volunteers AS v
                      INNER JOIN disaster_areas AS da
                          ON da.location_id = v.location_id
                      INNER JOIN user_disaster_scope AS uds
                          ON uds.disaster_id = da.disaster_id
                         AND uds.user_id = n.recipient_user_id
                      WHERE v.volunteer_id = n.ref_id
                        AND (
                            NOT EXISTS (
                                SELECT 1
                                FROM user_area_scope AS limited_area
                                WHERE limited_area.user_id = uds.user_id
                                  AND limited_area.disaster_id = da.disaster_id
                            )
                            OR EXISTS (
                                SELECT 1
                                FROM user_area_scope AS matching_area
                                WHERE matching_area.user_id = uds.user_id
                                  AND matching_area.disaster_id = da.disaster_id
                                  AND matching_area.location_id = da.location_id
                            )
                        )
                  )
                ORDER BY n.created_at DESC, n.notification_id DESC
                LIMIT 30
                """,
                (session["user_id"],),
            )
            notifications = cursor.fetchall()
            cursor.execute(
                """
                SELECT COUNT(*) AS count
                FROM notifications AS n
                WHERE n.recipient_user_id = %s
                  AND n.is_read = 0
                  AND EXISTS (
                      SELECT 1
                      FROM volunteers AS v
                      INNER JOIN disaster_areas AS da
                          ON da.location_id = v.location_id
                      INNER JOIN user_disaster_scope AS uds
                          ON uds.disaster_id = da.disaster_id
                         AND uds.user_id = n.recipient_user_id
                      WHERE v.volunteer_id = n.ref_id
                        AND (
                            NOT EXISTS (
                                SELECT 1
                                FROM user_area_scope AS limited_area
                                WHERE limited_area.user_id = uds.user_id
                                  AND limited_area.disaster_id = da.disaster_id
                            )
                            OR EXISTS (
                                SELECT 1
                                FROM user_area_scope AS matching_area
                                WHERE matching_area.user_id = uds.user_id
                                  AND matching_area.disaster_id = da.disaster_id
                                  AND matching_area.location_id = da.location_id
                            )
                        )
                  )
                """,
                (session["user_id"],),
            )
            unread = int(cursor.fetchone()["count"])
        connection.commit()
        return jsonify({
            "success": True,
            "data": notifications,
            "unread": unread,
        }), 200
    except Exception:
        if connection:
            connection.rollback()
        current_app.logger.exception("Could not load coordinator notifications.")
        return jsonify({
            "success": False,
            "message": "Unable to load notifications.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.post("/volunteer-verifications/notifications/read")
def mark_reviewer_notifications_read():
    access_error = _review_access_error()
    if access_error:
        return access_error
    return _mark_recipient_notifications_read(session["user_id"])


@volunteer_verification_bp.get("/volunteer-verifications/my-notifications")
def volunteer_notifications():
    if _role() != "volunteer":
        return jsonify({"success": False, "message": "Volunteer access required."}), 403
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT notification_id, notif_type, title, message, link,
                       ref_id, is_read, created_at
                FROM notifications
                WHERE recipient_user_id = %s
                ORDER BY created_at DESC, notification_id DESC
                LIMIT 30
                """,
                (session["user_id"],),
            )
            notifications = cursor.fetchall()
            cursor.execute(
                """
                SELECT COUNT(*) AS count
                FROM notifications
                WHERE recipient_user_id = %s AND is_read = 0
                """,
                (session["user_id"],),
            )
            unread = int(cursor.fetchone()["count"])
        return jsonify({
            "success": True,
            "data": notifications,
            "unread": unread,
        }), 200
    except Exception:
        current_app.logger.exception("Could not load volunteer notifications.")
        return jsonify({
            "success": False,
            "message": "Unable to load notifications.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.post("/volunteer-verifications/my-notifications/read")
def mark_volunteer_notifications_read():
    if _role() != "volunteer":
        return jsonify({"success": False, "message": "Volunteer access required."}), 403
    return _mark_recipient_notifications_read(session["user_id"])


def _mark_recipient_notifications_read(recipient_id):
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    if ids is not None and (
        not isinstance(ids, list)
        or len(ids) > 100
        or any(not isinstance(value, int) or value <= 0 for value in ids)
    ):
        return jsonify({"success": False, "message": "Provide valid notification IDs."}), 400

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            if ids is None:
                cursor.execute(
                    "UPDATE notifications SET is_read = 1 "
                    "WHERE recipient_user_id = %s AND is_read = 0",
                    (recipient_id,),
                )
            elif ids:
                placeholders = ", ".join(["%s"] * len(ids))
                cursor.execute(
                    "UPDATE notifications SET is_read = 1 "
                    f"WHERE recipient_user_id = %s "
                    f"AND notification_id IN ({placeholders})",
                    (recipient_id, *ids),
                )
        connection.commit()
        return jsonify({"success": True}), 200
    except Exception:
        if connection:
            connection.rollback()
        current_app.logger.exception("Could not mark notifications as read.")
        return jsonify({
            "success": False,
            "message": "Unable to update notifications.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.get("/volunteer-verifications/<int:volunteer_id>")
def verification_detail(volunteer_id):
    access_error = _review_access_error()
    if access_error:
        return access_error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            application = _application(cursor, volunteer_id)
            if not application:
                return jsonify({"success": False, "message": "Volunteer application not found."}), 404
            if not _reviewer_can_access_area(cursor, application["area_id"]):
                return jsonify({"success": False, "message": "You are not assigned to this disaster area."}), 403
            application["disasters"] = _reviewer_disasters(
                cursor,
                application["area_id"],
            )
        return jsonify({
            "success": True,
            "data": _serialize_application(application),
        }), 200
    except Exception:
        current_app.logger.exception("Could not load volunteer verification details.")
        return jsonify({
            "success": False,
            "message": "Unable to load verification details.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.get(
    "/volunteer-verifications/<int:volunteer_id>/document"
)
def identity_document(volunteer_id):
    access_error = _review_access_error()
    if access_error:
        return access_error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            application = _application(cursor, volunteer_id)
            if not application:
                return jsonify({"success": False, "message": "Volunteer application not found."}), 404
            if not _reviewer_can_access_area(cursor, application["area_id"]):
                return jsonify({"success": False, "message": "You are not assigned to this disaster area."}), 403
        if not application.get("storage_key"):
            return jsonify({"success": False, "message": "No identity document is available."}), 404
        extension = {
            "application/pdf": "pdf",
            "image/jpeg": "jpg",
            "image/png": "png",
        }.get(application["mime_type"])
        if not extension:
            return jsonify({"success": False, "message": "Unsupported identity document type."}), 500
        try:
            storage_key = str(uuid.UUID(application["storage_key"]))
        except (TypeError, ValueError, AttributeError):
            return jsonify({"success": False, "message": "The stored identity document is unavailable."}), 404
        path = IDENTITY_DIRECTORY / f"{storage_key}.{extension}"
        if not path.is_file():
            return jsonify({"success": False, "message": "The stored identity document is unavailable."}), 404
        response = send_file(
            path,
            mimetype=application["mime_type"],
            as_attachment=False,
            download_name=application["original_filename"],
            conditional=True,
        )
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    except Exception:
        current_app.logger.exception("Could not serve protected volunteer identity document.")
        return jsonify({
            "success": False,
            "message": "Unable to open the identity document.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.post(
    "/volunteer-verifications/<int:volunteer_id>/decision"
)
def review_application(volunteer_id):
    access_error = _review_access_error()
    if access_error:
        return access_error

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "Provide a valid review decision."}), 400
    action = str(data.get("action") or "").strip().lower()
    remarks = str(data.get("remarks") or "").strip()
    if action not in {"approve", "reject", "request_resubmission"}:
        return jsonify({"success": False, "message": "Choose approve, reject or request_resubmission."}), 400
    if len(remarks) > 1000:
        return jsonify({"success": False, "message": "Reviewer remarks cannot exceed 1000 characters."}), 400
    if action == "reject" and not remarks:
        return jsonify({"success": False, "message": "Remarks are required when rejecting an application."}), 400
    if action == "request_resubmission" and not remarks:
        return jsonify({"success": False, "message": "Explain what document must be resubmitted."}), 400

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            application = _application(cursor, volunteer_id, lock=True)
            if not application:
                return jsonify({"success": False, "message": "Volunteer application not found."}), 404
            if not _reviewer_can_access_area(cursor, application["area_id"]):
                return jsonify({"success": False, "message": "You are not assigned to this disaster area."}), 403
            if application["verification_status"] in {"Approved", "Rejected"}:
                return jsonify({"success": False, "message": "This application has already been decided."}), 409
            if not application.get("document_id"):
                return jsonify({"success": False, "message": "An identity document is required before a decision."}), 409

            old_status = application["verification_status"]
            status_by_action = {
                "approve": "Approved",
                "reject": "Rejected",
                "request_resubmission": "Pending",
            }
            new_status = status_by_action[action]
            cursor.execute(
                """
                UPDATE volunteers
                SET verification_status = %s,
                    availability = CASE
                        WHEN %s = 'Rejected' THEN 'unavailable'
                        ELSE availability
                    END
                WHERE volunteer_id = %s
                """,
                (new_status, new_status, volunteer_id),
            )
            if application.get("document_id"):
                cursor.execute(
                    """
                    UPDATE volunteer_identity_documents
                    SET reviewer_id = %s,
                        reviewer_remarks = %s,
                        reviewed_at = CURRENT_TIMESTAMP
                    WHERE document_id = %s
                    """,
                    (
                        session["user_id"],
                        remarks or None,
                        application["document_id"],
                    ),
                )
            cursor.execute(
                """
                INSERT INTO volunteer_verification_audit (
                    volunteer_id, document_id, reviewer_id, action,
                    from_status, to_status, remarks
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    volunteer_id,
                    application.get("document_id"),
                    session["user_id"],
                    action,
                    old_status,
                    new_status,
                    remarks or None,
                ),
            )
            _notify_applicant(
                cursor,
                application.get("user_id"),
                volunteer_id,
                new_status,
                remarks,
            )
        connection.commit()
        return jsonify({
            "success": True,
            "verification_status": new_status,
            "message": {
                "approve": "Volunteer approved.",
                "reject": "Volunteer rejected.",
                "request_resubmission": "A replacement document has been requested.",
            }[action],
        }), 200
    except Exception:
        if connection:
            connection.rollback()
        current_app.logger.exception("Could not save volunteer verification decision.")
        return jsonify({
            "success": False,
            "message": "Unable to save the verification decision.",
        }), 500
    finally:
        if connection:
            connection.close()


@volunteer_verification_bp.post("/volunteer-verifications/my-document")
def resubmit_identity_document():
    if _role() != "volunteer":
        return jsonify({"success": False, "message": "Volunteer access required."}), 403

    try:
        original_name, extension, mime_type, content = read_identity_upload(
            request.files.get("identity_document")
        )
        fingerprint = document_fingerprint(content, current_app.secret_key)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    connection = None
    stored_path = None
    initial_commit = False
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT volunteer_id, location_id, full_name, verification_status
                FROM volunteers
                WHERE user_id = %s
                LIMIT 1
                FOR UPDATE
                """,
                (session["user_id"],),
            )
            volunteer = cursor.fetchone()
            if not volunteer:
                return jsonify({"success": False, "message": "Volunteer profile not found."}), 404
            if volunteer["verification_status"] != "Pending":
                return jsonify({"success": False, "message": "A replacement document can only be uploaded after a coordinator requests it."}), 409

            cursor.execute(
                "SELECT document_id FROM volunteer_identity_documents WHERE fingerprint = %s LIMIT 1",
                (fingerprint,),
            )
            duplicate = cursor.fetchone() is not None
            storage_key = str(uuid.uuid4())
            stored_path = IDENTITY_DIRECTORY / f"{storage_key}.{extension}"
            IDENTITY_DIRECTORY.mkdir(parents=True, exist_ok=True)
            stored_path.write_bytes(content)
            cursor.execute(
                """
                UPDATE volunteer_identity_documents
                SET is_current = 0
                WHERE volunteer_id = %s AND is_current = 1
                """,
                (volunteer["volunteer_id"],),
            )
            cursor.execute(
                """
                INSERT INTO volunteer_identity_documents (
                    volunteer_id, storage_key, original_filename, mime_type,
                    file_size, fingerprint, ocr_status, duplicate_document,
                    verification_flags
                )
                VALUES (%s, %s, %s, %s, %s, %s, 'processing', %s, '["processing"]')
                """,
                (
                    volunteer["volunteer_id"],
                    storage_key,
                    original_name[:255],
                    mime_type,
                    len(content),
                    fingerprint,
                    int(duplicate),
                ),
            )
            document_id = cursor.lastrowid
            cursor.execute(
                "UPDATE volunteers SET verification_status = 'Processing' WHERE volunteer_id = %s",
                (volunteer["volunteer_id"],),
            )
        connection.commit()
        initial_commit = True

        try:
            ocr_result = run_document_ocr(content, mime_type)
            evaluation = evaluate_document(volunteer["full_name"], ocr_result, duplicate)
            ocr_status = "completed"
        except Exception:
            current_app.logger.exception(
                "OCR failed for resubmitted volunteer document %s.",
                document_id,
            )
            ocr_result = {"readability": "unreadable", "extracted_name": None}
            evaluation = {
                "name_match": "unavailable",
                "flags": ["ocr_failed"],
                "verification_status": "Flagged for Review",
            }
            ocr_status = "failed"

        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE volunteer_identity_documents
                SET ocr_status = %s, extracted_name = %s, readability = %s,
                    name_match = %s, duplicate_document = %s,
                    verification_flags = %s
                WHERE document_id = %s
                """,
                (
                    ocr_status,
                    ocr_result.get("extracted_name"),
                    ocr_result["readability"],
                    evaluation["name_match"],
                    int(duplicate),
                    json.dumps(evaluation["flags"]),
                    document_id,
                ),
            )
            cursor.execute(
                "UPDATE volunteers SET verification_status = %s WHERE volunteer_id = %s",
                (evaluation["verification_status"], volunteer["volunteer_id"]),
            )
            cursor.execute(
                "SELECT submitted_at FROM volunteer_identity_documents WHERE document_id = %s",
                (document_id,),
            )
            submitted = cursor.fetchone()
            cursor.execute(
                "SELECT location_name FROM locations WHERE location_id = %s",
                (volunteer["location_id"],),
            )
            area = cursor.fetchone()
            create_area_notifications(
                cursor,
                volunteer["volunteer_id"],
                volunteer["full_name"],
                volunteer["location_id"],
                area["location_name"] if area else "Affected area",
                submitted["submitted_at"] if submitted else None,
                evaluation["verification_status"],
                evaluation["flags"],
            )
        connection.commit()
        return jsonify({
            "success": True,
            "verification_status": evaluation["verification_status"],
            "message": "Replacement document received for coordinator review.",
        }), 201
    except Exception:
        if connection:
            connection.rollback()
        if not initial_commit and stored_path and stored_path.exists():
            stored_path.unlink(missing_ok=True)
        current_app.logger.exception("Could not process volunteer document resubmission.")
        return jsonify({
            "success": False,
            "message": "Unable to process the replacement document.",
        }), 500
    finally:
        if connection:
            connection.close()
