
from flask import Blueprint, request, jsonify, session
from pathlib import Path

from werkzeug.security import generate_password_hash
from config.db import get_db_connection

user_bp = Blueprint("users", __name__)


# -----------------------------------
# ADMIN AUTHORIZATION
# -----------------------------------
def is_admin():
    return (
        "user_id" in session
        and session.get("role") == "admin"
    )


# -----------------------------------
# GET ALL USERS
# Admin only
# -----------------------------------
@user_bp.route("/users", methods=["GET"])
def get_users():

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    user_id,
                    full_name,
                    email,
                    role,
                    organization_name,
                    is_active,
                    account_status,
                    created_at
                FROM users
                ORDER BY created_at DESC
            """)

            users = cursor.fetchall()

        return jsonify({
            "success": True,
            "users": users
        }), 200

    except Exception:
        return jsonify({
            "success": False,
            "message": "Unable to retrieve users."
        }), 500

    finally:
        if connection:
            connection.close()


@user_bp.route("/users/assignments", methods=["GET"])
def get_disaster_user_assignments():

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    disaster_id = request.args.get("disaster_id", type=int)
    if disaster_id is None or disaster_id <= 0:
        return jsonify({
            "success": False,
            "message": "A valid disaster_id is required."
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT disaster_id FROM disasters WHERE disaster_id = %s",
                (disaster_id,)
            )
            if not cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "Disaster not found."
                }), 404

            cursor.execute("""
                SELECT
                    u.user_id,
                    u.full_name,
                    u.role,
                    u.is_active,
                    u.account_status,
                    CASE
                        WHEN COUNT(DISTINCT uas.location_id) = 0
                            THEN 'All affected areas'
                        ELSE GROUP_CONCAT(
                            DISTINCT l.location_name
                            ORDER BY l.location_name
                            SEPARATOR ', '
                        )
                    END AS assigned_area,
                    NULL AS assignment_status
                FROM user_disaster_scope AS uds
                INNER JOIN users AS u
                    ON u.user_id = uds.user_id
                LEFT JOIN user_area_scope AS uas
                    ON uas.user_id = uds.user_id
                   AND uas.disaster_id = uds.disaster_id
                LEFT JOIN locations AS l
                    ON l.location_id = uas.location_id
                WHERE uds.disaster_id = %s
                  AND u.role IN ('coordinator', 'ngo')
                GROUP BY
                    u.user_id,
                    u.full_name,
                    u.role,
                    u.is_active,
                    u.account_status
            """, (disaster_id,))
            assignments = cursor.fetchall()

            cursor.execute("""
                SELECT
                    u.user_id,
                    u.full_name,
                    u.role,
                    u.is_active,
                    u.account_status,
                    COALESCE(parent.location_name, l.location_name, 'Unassigned')
                        AS assigned_area,
                    GROUP_CONCAT(
                        DISTINCT va.assignment_status
                        ORDER BY va.assignment_status
                        SEPARATOR ', '
                    ) AS assignment_status
                FROM volunteer_assignments AS va
                INNER JOIN volunteers AS v
                    ON v.volunteer_id = va.volunteer_id
                INNER JOIN users AS u
                    ON u.user_id = v.user_id
                LEFT JOIN locations AS l
                    ON l.location_id = v.location_id
                LEFT JOIN locations AS parent
                    ON parent.location_id = l.parent_location_id
                WHERE va.disaster_id = %s
                  AND va.assignment_status != 'cancelled'
                  AND u.role = 'volunteer'
                GROUP BY
                    u.user_id,
                    u.full_name,
                    u.role,
                    u.is_active,
                    u.account_status,
                    COALESCE(parent.location_name, l.location_name, 'Unassigned')
            """, (disaster_id,))
            assignments.extend(cursor.fetchall())

        assignments.sort(key=lambda row: row["full_name"].lower())

        return jsonify({
            "success": True,
            "data": assignments
        }), 200

    except Exception:
        import logging
        logging.exception("Could not load disaster user assignments")
        return jsonify({
            "success": False,
            "message": "Unable to load users assigned to this disaster."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# CREATE COORDINATOR OR NGO
# Admin only
# -----------------------------------
@user_bp.route("/users", methods=["POST"])
def create_user():

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    data = request.get_json(silent=True) or {}

    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    role = (data.get("role") or "").strip().lower()

    if not full_name or not email or not password or not role:
        return jsonify({
            "success": False,
            "message": "All fields are required."
        }), 400

    if role not in ["coordinator", "ngo"]:
        return jsonify({
            "success": False,
            "message": "Only Coordinator and NGO accounts can be created here."
        }), 400

    if len(password) < 8:
        return jsonify({
            "success": False,
            "message": "Password must contain at least 8 characters."
        }), 400

    if len(full_name) > 100 or len(email) > 150:
        return jsonify({
            "success": False,
            "message": "Name or email exceeds the allowed length."
        }), 400

    password_hash = generate_password_hash(password)

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute(
                "SELECT user_id FROM users WHERE email = %s",
                (email,)
            )

            if cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "An account with this email already exists."
                }), 409

            cursor.execute("""
                INSERT INTO users
                (full_name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                full_name,
                email,
                password_hash,
                role,
                1
            ))

        connection.commit()

        return jsonify({
            "success": True,
            "message": f"{role.capitalize()} account created successfully."
        }), 201

    except Exception:
        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Unable to create user."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# ACTIVATE / DEACTIVATE USER
# Admin only
# -----------------------------------
@user_bp.route("/users/<int:user_id>/status", methods=["PATCH"])
def update_user_status(user_id):

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    data = request.get_json(silent=True) or {}

    if "is_active" not in data or not isinstance(data["is_active"], bool):
        return jsonify({
            "success": False,
            "message": "A valid is_active value is required."
        }), 400

    new_status = data["is_active"]

    # Prevent an admin from deactivating their own account.
    if user_id == session.get("user_id") and not new_status:
        return jsonify({
            "success": False,
            "message": "You cannot deactivate your own account."
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id, account_status FROM users WHERE user_id = %s",
                (user_id,)
            )
            target = cursor.fetchone()

            if not target:
                return jsonify({
                    "success": False,
                    "message": "User not found."
                }), 404

            # Module 14: activation must go through approval.
            if target.get("account_status") in ("pending", "rejected"):
                return jsonify({
                    "success": False,
                    "message": "This account has not been approved. Use the pending approvals list."
                }), 400

            cursor.execute("""
                UPDATE users
                SET is_active = %s
                WHERE user_id = %s
            """, (1 if new_status else 0, user_id))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "User status updated successfully."
        }), 200

    except Exception:
        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Unable to update user status."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# ASSIGNED SCOPE (Module 10)
# Admin only. Applies to coordinator and NGO users.
# -----------------------------------
SCOPED_ROLES = {"coordinator", "ngo"}


def _scoped_user(cursor, user_id):
    cursor.execute(
        "SELECT user_id, full_name, role FROM users WHERE user_id = %s",
        (user_id,)
    )
    user = cursor.fetchone()
    if not user or str(user["role"]).lower() not in SCOPED_ROLES:
        return None
    return user


@user_bp.route("/users/<int:user_id>/scope", methods=["GET"])
def get_user_scope(user_id):

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _scoped_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "Only coordinator and NGO users have an assigned scope."
                }), 404

            cursor.execute("""
                SELECT d.disaster_id, d.disaster_type, d.status
                FROM disasters AS d
                ORDER BY d.disaster_id DESC
            """)
            disasters = cursor.fetchall()

            cursor.execute(
                "SELECT disaster_id FROM user_disaster_scope WHERE user_id = %s",
                (user_id,)
            )
            assigned = {row["disaster_id"] for row in cursor.fetchall()}

            cursor.execute(
                "SELECT disaster_id, location_id FROM user_area_scope WHERE user_id = %s",
                (user_id,)
            )
            narrowed = {}
            for row in cursor.fetchall():
                narrowed.setdefault(row["disaster_id"], []).append(row["location_id"])

            cursor.execute("""
                SELECT da.disaster_id, l.location_id, l.location_name
                FROM disaster_areas AS da
                INNER JOIN locations AS l ON l.location_id = da.location_id
                ORDER BY l.location_name
            """)
            areas = {}
            for row in cursor.fetchall():
                areas.setdefault(row["disaster_id"], []).append({
                    "location_id": row["location_id"],
                    "location_name": row["location_name"]
                })

        for disaster in disasters:
            disaster["assigned"] = disaster["disaster_id"] in assigned
            disaster["areas"] = areas.get(disaster["disaster_id"], [])
            disaster["area_ids"] = narrowed.get(disaster["disaster_id"], [])
            disaster["all_areas"] = (
                disaster["disaster_id"] in assigned
                and len(disaster["area_ids"]) == 0
            )

        return jsonify({"success": True, "data": disasters}), 200

    except Exception:
        import logging
        logging.exception("Could not load user scope")
        return jsonify({"success": False, "message": "Unable to load assigned scope."}), 500

    finally:
        if connection:
            connection.close()


@user_bp.route("/users/<int:user_id>/scope", methods=["PUT"])
def set_user_scope(user_id):
    """
    Body: {"disasters": [{"disaster_id": 5, "area_ids": [31]}, ...]}
    Specific scopes use area_ids.  Full-disaster scope requires all_areas=true
    and an empty area_ids list.  Empty selections are never inferred implicitly.
    The submitted list REPLACES the user's current scope.
    """

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not isinstance(data.get("disasters"), list):
        return jsonify({"success": False, "message": "Invalid request data."}), 400

    wanted = {}

    if not data["disasters"]:
        return jsonify({"success": False, "message": "Assign at least one disaster."}), 400

    for item in data["disasters"]:
        if not isinstance(item, dict):
            return jsonify({"success": False, "message": "Invalid request data."}), 400
        try:
            disaster_id = int(item.get("disaster_id"))
            area_ids = sorted({int(x) for x in (item.get("area_ids") or [])})
            all_areas = item.get("all_areas") is True
        except (ValueError, TypeError):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        if disaster_id <= 0 or any(x <= 0 for x in area_ids):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        if all_areas and area_ids:
            return jsonify({"success": False, "message": "All-areas scope cannot include specific area selections."}), 400
        if not all_areas and not area_ids:
            return jsonify({"success": False, "message": "Select at least one area or explicitly choose all areas."}), 400
        wanted[disaster_id] = area_ids

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _scoped_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "Only coordinator and NGO users have an assigned scope."
                }), 404

            for disaster_id, area_ids in wanted.items():

                cursor.execute(
                    "SELECT disaster_id FROM disasters WHERE disaster_id = %s",
                    (disaster_id,)
                )
                if not cursor.fetchone():
                    return jsonify({"success": False, "message": "A selected disaster does not exist."}), 400

                if not area_ids:
                    cursor.execute(
                        "SELECT COUNT(*) AS area_count FROM disaster_areas WHERE disaster_id = %s",
                        (disaster_id,)
                    )
                    if cursor.fetchone()["area_count"] == 0:
                        return jsonify({
                            "success": False,
                            "message": "A disaster with no affected areas cannot be assigned."
                        }), 400

                for location_id in area_ids:
                    cursor.execute(
                        "SELECT 1 FROM disaster_areas WHERE disaster_id = %s AND location_id = %s",
                        (disaster_id, location_id)
                    )
                    if not cursor.fetchone():
                        return jsonify({
                            "success": False,
                            "message": "A selected area is not an affected area of that disaster."
                        }), 400

            cursor.execute("DELETE FROM user_area_scope WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM user_disaster_scope WHERE user_id = %s", (user_id,))

            for disaster_id, area_ids in wanted.items():
                cursor.execute(
                    "INSERT INTO user_disaster_scope (user_id, disaster_id, assigned_by) VALUES (%s, %s, %s)",
                    (user_id, disaster_id, session.get("user_id"))
                )
                for location_id in area_ids:
                    cursor.execute(
                        "INSERT INTO user_area_scope (user_id, disaster_id, location_id) VALUES (%s, %s, %s)",
                        (user_id, disaster_id, location_id)
                    )

        connection.commit()

        return jsonify({"success": True, "message": "Assigned scope saved."}), 200

    except Exception:
        if connection:
            connection.rollback()
        import logging
        logging.exception("Could not save user scope")
        return jsonify({"success": False, "message": "Unable to save assigned scope."}), 500

    finally:
        if connection:
            connection.close()



# -----------------------------------
# REGISTRATION APPROVAL (Module 14)
# Admin only. Pending coordinator / NGO sign-ups.
# -----------------------------------
@user_bp.route("/users/pending", methods=["GET"])
def get_pending_users():

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT user_id, full_name, email, role, phone,
                       organization_name, registration_reason, created_at,
                       authority_type, designation_office, jurisdiction_text,
                       proof_file,
                       proof_original_name
                FROM users
                WHERE account_status = 'pending'
                ORDER BY created_at ASC
            """)
            rows = cursor.fetchall()
            proof_dir = Path(__file__).resolve().parent.parent / "uploads" / "authority_proofs"
            for row in rows:
                proof_file = row.get("proof_file")
                row["has_proof"] = bool(
                    proof_file
                    and Path(proof_file).name == proof_file
                    and (proof_dir / proof_file).is_file()
                )

        return jsonify({"success": True, "data": rows}), 200

    except Exception:
        import logging
        logging.exception("Could not load pending users")
        return jsonify({"success": False, "message": "Unable to load pending approvals."}), 500

    finally:
        if connection:
            connection.close()


def _pending_user(cursor, user_id):
    cursor.execute(
        "SELECT user_id, role, account_status FROM users WHERE user_id = %s",
        (user_id,)
    )
    user = cursor.fetchone()
    if (
        not user
        or user.get("account_status") != "pending"
        or str(user["role"]).lower() not in SCOPED_ROLES
    ):
        return None
    return user


@user_bp.route("/users/<int:user_id>/approve", methods=["PUT"])
def approve_user(user_id):
    """
    Body: {"disasters": [{"disaster_id": 5, "area_ids": [31]}, ...]}
    At least one disaster is mandatory.  A disaster item must explicitly set
    all_areas=true or provide at least one specific affected-area ID.
    """

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not isinstance(data.get("disasters", []), list):
        return jsonify({"success": False, "message": "Invalid request data."}), 400

    verification_notes = str(data.get("verification_notes") or "").strip()[:500]
    if not verification_notes:
        return jsonify({
            "success": False,
            "message": "Verification notes are required before approval."
        }), 400

    if data.get("proof_verified") is not True:
        return jsonify({
            "success": False,
            "message": "Confirm that you have verified the applicant's proof before approving."
        }), 400

    disaster_items = data.get("disasters", [])
    if not isinstance(disaster_items, list) or not disaster_items:
        return jsonify({"success": False, "message": "Assign at least one disaster before approval."}), 400

    wanted = {}

    for item in disaster_items:
        if not isinstance(item, dict):
            return jsonify({"success": False, "message": "Invalid request data."}), 400
        try:
            disaster_id = int(item.get("disaster_id"))
            area_ids = sorted({int(x) for x in (item.get("area_ids") or [])})
            all_areas = item.get("all_areas") is True
        except (ValueError, TypeError):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        if disaster_id <= 0 or any(x <= 0 for x in area_ids):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        if all_areas and area_ids:
            return jsonify({"success": False, "message": "All-areas scope cannot include specific area selections."}), 400
        if not all_areas and not area_ids:
            return jsonify({"success": False, "message": "Select at least one area or explicitly choose all areas."}), 400
        wanted[disaster_id] = area_ids

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _pending_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "No pending registration found for this user."
                }), 404

            cursor.execute(
                "SELECT proof_file, proof_original_name FROM users WHERE user_id = %s",
                (user_id,)
            )
            proof = cursor.fetchone()
            proof_file = proof.get("proof_file") if proof else None
            if not proof_file:
                return jsonify({
                    "success": False,
                    "message": "This applicant has no proof-file metadata. Obtain or re-upload the proof before approval."
                }), 400

            proof_dir = Path(__file__).resolve().parent.parent / "uploads" / "authority_proofs"
            if Path(proof_file).name != proof_file:
                return jsonify({
                    "success": False,
                    "message": "The stored proof filename is invalid."
                }), 400
            proof_path = proof_dir / proof_file
            if not proof_path.is_file():
                return jsonify({
                    "success": False,
                    "message": "The uploaded proof file is missing from the server. Re-upload it before approval."
                }), 400

            for disaster_id, area_ids in wanted.items():
                cursor.execute(
                    "SELECT disaster_id FROM disasters WHERE disaster_id = %s",
                    (disaster_id,)
                )
                if not cursor.fetchone():
                    return jsonify({"success": False, "message": "A selected disaster does not exist."}), 400

                if not area_ids:
                    cursor.execute(
                        "SELECT COUNT(*) AS area_count FROM disaster_areas WHERE disaster_id = %s",
                        (disaster_id,)
                    )
                    if cursor.fetchone()["area_count"] == 0:
                        return jsonify({
                            "success": False,
                            "message": "A disaster with no affected areas cannot be assigned."
                        }), 400

                for location_id in area_ids:
                    cursor.execute(
                        "SELECT 1 FROM disaster_areas WHERE disaster_id = %s AND location_id = %s",
                        (disaster_id, location_id)
                    )
                    if not cursor.fetchone():
                        return jsonify({
                            "success": False,
                            "message": "A selected area is not an affected area of that disaster."
                        }), 400

            cursor.execute("DELETE FROM user_area_scope WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM user_disaster_scope WHERE user_id = %s", (user_id,))

            for disaster_id, area_ids in wanted.items():
                cursor.execute(
                    "INSERT INTO user_disaster_scope (user_id, disaster_id, assigned_by) VALUES (%s, %s, %s)",
                    (user_id, disaster_id, session.get("user_id"))
                )
                for location_id in area_ids:
                    cursor.execute(
                        "INSERT INTO user_area_scope (user_id, disaster_id, location_id) VALUES (%s, %s, %s)",
                        (user_id, disaster_id, location_id)
                    )

            cursor.execute("""
                UPDATE users
                SET account_status = 'active', is_active = 1,
                    reviewed_by = %s, reviewed_at = NOW(), rejection_reason = NULL,
                    proof_verified = 1, verification_notes = %s
                WHERE user_id = %s AND account_status = 'pending'
            """, (session.get("user_id"), verification_notes or None, user_id))

        connection.commit()

        return jsonify({"success": True, "message": "Account approved and scope assigned."}), 200

    except Exception:
        if connection:
            connection.rollback()
        import logging
        logging.exception("Could not approve user")
        return jsonify({"success": False, "message": "Unable to approve this registration."}), 500

    finally:
        if connection:
            connection.close()


@user_bp.route("/users/<int:user_id>/reject", methods=["PUT"])
def reject_user(user_id):

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    data = request.get_json(silent=True) or {}
    reason = (data.get("reason") or "").strip()

    if not reason:
        return jsonify({"success": False, "message": "A rejection reason is required."}), 400

    if len(reason) > 500:
        return jsonify({"success": False, "message": "The reason is too long (500 characters max)."}), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _pending_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "No pending registration found for this user."
                }), 404

            cursor.execute("""
                UPDATE users
                SET account_status = 'rejected', is_active = 0,
                    reviewed_by = %s, reviewed_at = NOW(), rejection_reason = %s
                WHERE user_id = %s AND account_status = 'pending'
            """, (session.get("user_id"), reason, user_id))

        connection.commit()

        return jsonify({"success": True, "message": "Registration rejected."}), 200

    except Exception:
        if connection:
            connection.rollback()
        import logging
        logging.exception("Could not reject user")
        return jsonify({"success": False, "message": "Unable to reject this registration."}), 500

    finally:
        if connection:
            connection.close()


@user_bp.route("/users/<int:user_id>/proof", methods=["GET"])
def get_authority_proof(user_id):
    """Admin only (the /api/users/ prefix is admin-only in security.py)."""
    from pathlib import Path
    from flask import send_from_directory

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT proof_file FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
    finally:
        if connection:
            connection.close()

    if not row or not row.get("proof_file"):
        return jsonify({"success": False, "message": "No proof was uploaded for this user."}), 404

    folder = Path(__file__).resolve().parent.parent / "uploads" / "authority_proofs"
    inline = row["proof_file"].rsplit(".", 1)[-1].lower() in ("pdf", "jpg", "jpeg", "png", "webp")
    return send_from_directory(folder, row["proof_file"], as_attachment=not inline)
