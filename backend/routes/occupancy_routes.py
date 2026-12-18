"""Phase 2 - volunteer shelter occupancy reporting.

Volunteers assigned to a shelter submit aggregate occupancy snapshots.
A coordinator (or admin) approves or rejects each one. Only an approved
report changes the shelter's official occupancy, and it REPLACES the old
number (a snapshot) - it is never added to it.

Volunteer endpoints
    GET  /api/volunteer/my-shelters
    GET  /api/volunteer/occupancy-reports
    POST /api/volunteer/occupancy-reports

Coordinator / admin endpoints (coordinators only see their assigned scope)
    GET  /api/occupancy-reports
    GET  /api/occupancy-reports/<id>
    PUT  /api/occupancy-reports/<id>/review
"""

import logging
from datetime import date

import pymysql
from flask import Blueprint, jsonify, request, session

import scope
from config.db import get_db_connection
from routes.volunteer_dashboard_routes import find_volunteer

occupancy_bp = Blueprint("occupancy", __name__)

SHIFTS = ("morning", "afternoon", "evening", "night")
OPEN_ASSIGNMENT_STATUSES = ("assigned", "in_progress")
CLOSED_DISASTER_STATUSES = {"resolved", "closed"}
REVIEW_DECISIONS = {"approve": "verified", "reject": "rejected"}


def fail(message, status=400, **extra):
    return jsonify({"success": False, "message": message, **extra}), status


def read_int(data, name, label, default=None):
    """Whole number >= 0 from JSON. Raises ValueError with a readable message."""
    raw = data.get(name)
    if raw in (None, ""):
        if default is not None:
            return default
        raise ValueError(f"{label} is required.")
    if isinstance(raw, bool) or isinstance(raw, float) and not raw.is_integer():
        raise ValueError(f"{label} must be a whole number.")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.")
    if value < 0:
        raise ValueError(f"{label} cannot be negative.")
    if value > 10_000_000:
        raise ValueError(f"{label} is too large.")
    return value


def in_scope(disaster_id, area_id):
    """Admin (no scope) always passes; coordinators need the exact pair."""
    current = scope.current()
    return current is None or (disaster_id, area_id) in current.pairs


def shelter_status_for(status, occupied, capacity):
    """Same rule the Shelters module uses: full only at capacity."""
    if status == "temporarily_closed":
        return status
    return "full" if occupied >= capacity else "operational"


def audit(cursor, report, user_id, action, from_status, to_status, remarks=None):
    cursor.execute(
        """
        INSERT INTO shelter_occupancy_audit (
            report_id, shelter_id, disaster_id, area_id, user_id,
            action, from_status, to_status, remarks
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            report["report_id"], report["shelter_id"], report["disaster_id"],
            report["area_id"], user_id, action, from_status, to_status, remarks,
        ),
    )


def with_consistency(row):
    """Add the arrivals/departures cross-check shown to the reviewer.

    expected = official occupancy at submission + arrivals - departures.
    A difference is only a hint: the reported snapshot stays authoritative.
    """
    # Send the date as YYYY-MM-DD instead of an HTTP-style date string.
    row["report_date"] = str(row["report_date"])
    previous = row.get("previous_occupancy")
    if previous is None:
        row["expected_occupancy"] = None
        row["difference"] = None
    else:
        expected = previous + row["new_arrivals"] - row["departures"]
        row["expected_occupancy"] = expected
        row["difference"] = row["current_occupancy"] - expected
    return row


# ----------------------------------------------------------------- volunteer


def volunteer_only():
    if not session.get("user_id"):
        return None, fail("Please log in first.", 401)
    if str(session.get("role", "")).strip().lower() != "volunteer":
        return None, fail("This action is available only to volunteers.", 403)
    return session.get("user_id"), None


@occupancy_bp.route("/volunteer/my-shelters", methods=["GET"])
def my_shelters():
    user_id, error = volunteer_only()
    if error:
        return error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            volunteer = find_volunteer(cursor, user_id)
            if not volunteer:
                return jsonify({"success": True, "shelters": [], "report_date": str(date.today())})

            cursor.execute(
                """
                SELECT
                    a.assignment_id, a.assigned_role, a.assignment_status,
                    a.reporting_shift, a.assigned_at, a.disaster_id, a.area_id,
                    a.shelter_id,
                    d.disaster_type, d.severity, d.status AS disaster_status,
                    area.location_name AS area_name,
                    s.shelter_name, s.capacity, s.occupied_count,
                    s.status AS shelter_status, s.occupancy_source,
                    s.occupancy_verified_at
                FROM volunteer_assignments AS a
                INNER JOIN disasters AS d ON d.disaster_id = a.disaster_id
                INNER JOIN shelters AS s ON s.shelter_id = a.shelter_id
                LEFT JOIN locations AS area ON area.location_id = a.area_id
                WHERE a.volunteer_id = %s
                  AND a.shelter_id IS NOT NULL
                  AND a.assignment_status IN ('assigned', 'in_progress')
                ORDER BY a.assigned_at DESC
                """,
                (volunteer["volunteer_id"],),
            )
            shelters = cursor.fetchall()

            today = date.today()
            for item in shelters:
                cursor.execute(
                    """
                    SELECT report_id, volunteer_id, reporting_shift, status
                    FROM shelter_occupancy_reports
                    WHERE shelter_id = %s AND report_date = %s
                      AND status IN ('pending', 'verified')
                    """,
                    (item["shelter_id"], today),
                )
                live = {row["reporting_shift"]: row for row in cursor.fetchall()}
                allowed = (
                    SHIFTS if item["reporting_shift"] in (None, "any")
                    else (item["reporting_shift"],)
                )
                slots = []
                for shift in allowed:
                    existing = live.get(shift)
                    if existing is None:
                        state = "open"
                    elif existing["volunteer_id"] == volunteer["volunteer_id"]:
                        state = f"yours_{existing['status']}"
                    else:
                        state = "taken"
                    slots.append({"shift": shift, "state": state})
                item["slots"] = slots
                item["available"] = item["capacity"] - item["occupied_count"]
                item["can_report"] = (
                    item["disaster_status"] not in CLOSED_DISASTER_STATUSES
                    and item["shelter_status"] != "temporarily_closed"
                )

        return jsonify({
            "success": True,
            "shelters": shelters,
            "report_date": str(today),
        })
    except Exception:
        logging.exception("Could not load assigned shelters")
        return fail("Unable to load your assigned shelters.", 500)
    finally:
        if connection:
            connection.close()


@occupancy_bp.route("/volunteer/occupancy-reports", methods=["GET"])
def my_reports():
    user_id, error = volunteer_only()
    if error:
        return error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            volunteer = find_volunteer(cursor, user_id)
            if not volunteer:
                return jsonify({"success": True, "reports": []})
            cursor.execute(
                """
                SELECT r.report_id, r.shelter_id, s.shelter_name, r.report_date,
                       r.reporting_shift, r.current_occupancy, r.new_arrivals,
                       r.departures, r.remarks, r.status, r.submitted_at,
                       r.reviewed_at, r.review_remarks
                FROM shelter_occupancy_reports AS r
                INNER JOIN shelters AS s ON s.shelter_id = r.shelter_id
                WHERE r.volunteer_id = %s
                ORDER BY r.submitted_at DESC, r.report_id DESC
                LIMIT 100
                """,
                (volunteer["volunteer_id"],),
            )
            reports = cursor.fetchall()
        for report in reports:
            report["report_date"] = str(report["report_date"])
        return jsonify({"success": True, "reports": reports})
    except Exception:
        logging.exception("Could not load volunteer occupancy reports")
        return fail("Unable to load your reports.", 500)
    finally:
        if connection:
            connection.close()


@occupancy_bp.route("/volunteer/occupancy-reports", methods=["POST"])
def submit_report():
    user_id, error = volunteer_only()
    if error:
        return error

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Please provide valid JSON.")

    try:
        assignment_id = read_int(data, "assignment_id", "Assignment")
        occupancy = read_int(data, "current_occupancy", "Current occupancy")
        arrivals = read_int(data, "new_arrivals", "New arrivals", default=0)
        departures = read_int(data, "departures", "Departures", default=0)
    except ValueError as problem:
        return fail(str(problem))

    remarks = data.get("remarks")
    if remarks is not None and not isinstance(remarks, str):
        return fail("Remarks must be text.")
    remarks = (remarks or "").strip() or None
    if remarks and len(remarks) > 500:
        return fail("Remarks cannot exceed 500 characters.")

    requested_shift = str(data.get("reporting_shift") or "").strip().lower() or None
    if requested_shift and requested_shift not in SHIFTS:
        return fail("Choose a valid reporting shift.")

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            volunteer = find_volunteer(cursor, user_id)
            if not volunteer or volunteer["verification_status"] != "Approved":
                connection.rollback()
                return fail("Only approved volunteers can submit reports.", 403)

            # The assignment must belong to THIS volunteer and name a shelter.
            cursor.execute(
                """
                SELECT a.assignment_id, a.disaster_id, a.area_id, a.shelter_id,
                       a.assignment_status, a.reporting_shift,
                       d.status AS disaster_status
                FROM volunteer_assignments AS a
                INNER JOIN disasters AS d ON d.disaster_id = a.disaster_id
                WHERE a.assignment_id = %s AND a.volunteer_id = %s
                  AND a.shelter_id IS NOT NULL
                """,
                (assignment_id, volunteer["volunteer_id"]),
            )
            assignment = cursor.fetchone()
            if not assignment:
                connection.rollback()
                return fail("You are not assigned to report for this shelter.", 403)

            if assignment["assignment_status"] not in OPEN_ASSIGNMENT_STATUSES:
                connection.rollback()
                return fail("This assignment is no longer active.", 409)
            if assignment["disaster_status"] in CLOSED_DISASTER_STATUSES:
                connection.rollback()
                return fail("This disaster is closed, so reports are no longer accepted.", 409)

            # Lock the shelter row so a report and an approval cannot interleave.
            cursor.execute(
                """
                SELECT shelter_id, capacity, occupied_count, status
                FROM shelters WHERE shelter_id = %s FOR UPDATE
                """,
                (assignment["shelter_id"],),
            )
            shelter = cursor.fetchone()
            if not shelter or shelter["status"] == "temporarily_closed":
                connection.rollback()
                return fail("This shelter is temporarily closed. Contact your coordinator.", 409)

            fixed_shift = assignment["reporting_shift"]
            if fixed_shift in (None, "any"):
                shift = requested_shift
                if not shift:
                    connection.rollback()
                    return fail("Choose the reporting shift.")
            else:
                if requested_shift and requested_shift != fixed_shift:
                    connection.rollback()
                    return fail(f"You are assigned to the {fixed_shift} shift only.")
                shift = fixed_shift

            if occupancy > shelter["capacity"]:
                connection.rollback()
                return fail(
                    f"Occupancy ({occupancy}) is above this shelter's capacity "
                    f"({shelter['capacity']}). Ask your coordinator to review the capacity first."
                )

            today = date.today()
            cursor.execute(
                """
                SELECT report_id, volunteer_id, status
                FROM shelter_occupancy_reports
                WHERE shelter_id = %s AND report_date = %s AND reporting_shift = %s
                  AND status IN ('pending', 'verified')
                FOR UPDATE
                """,
                (shelter["shelter_id"], today, shift),
            )
            existing = cursor.fetchone()
            if existing:
                connection.rollback()
                if existing["volunteer_id"] == volunteer["volunteer_id"]:
                    return fail(
                        f"You have already submitted the {shift} report for this shelter today.",
                        409, duplicate=True,
                    )
                return fail(
                    f"A {shift} report for this shelter has already been submitted today. "
                    "Tell your coordinator if it looks wrong.",
                    409, duplicate=True,
                )

            try:
                cursor.execute(
                    """
                    INSERT INTO shelter_occupancy_reports (
                        assignment_id, volunteer_id, shelter_id, disaster_id,
                        area_id, report_date, reporting_shift, current_occupancy,
                        new_arrivals, departures, remarks, previous_occupancy
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        assignment["assignment_id"], volunteer["volunteer_id"],
                        shelter["shelter_id"], assignment["disaster_id"],
                        assignment["area_id"], today, shift, occupancy,
                        arrivals, departures, remarks, shelter["occupied_count"],
                    ),
                )
            except pymysql.err.IntegrityError as problem:
                # The unique key is the final guard against two submissions racing.
                connection.rollback()
                if problem.args and problem.args[0] == 1062:
                    return fail("A report for this shelter and shift already exists.", 409, duplicate=True)
                raise

            report = {
                "report_id": cursor.lastrowid,
                "shelter_id": shelter["shelter_id"],
                "disaster_id": assignment["disaster_id"],
                "area_id": assignment["area_id"],
            }
            audit(cursor, report, user_id, "submitted", None, "pending", remarks)

        connection.commit()
        return jsonify({
            "success": True,
            "message": "Report submitted. It will update the shelter after your coordinator approves it.",
            "report_id": report["report_id"],
            "status": "pending",
        }), 201
    except Exception:
        if connection:
            connection.rollback()
        logging.exception("Could not submit occupancy report")
        return fail("Unable to submit the report.", 500)
    finally:
        if connection:
            connection.close()


# ------------------------------------------------------- coordinator / admin

REPORT_SELECT = """
    SELECT
        r.report_id, r.assignment_id, r.volunteer_id, r.shelter_id,
        r.disaster_id, r.area_id, r.report_date, r.reporting_shift,
        r.current_occupancy, r.new_arrivals, r.departures, r.remarks,
        r.previous_occupancy, r.status, r.submitted_at, r.reviewed_by,
        r.reviewed_at, r.review_remarks, r.official_before, r.official_after,
        s.shelter_name, s.capacity, s.occupied_count AS official_occupancy,
        s.occupancy_source,
        v.full_name AS volunteer_name,
        d.disaster_type, d.status AS disaster_status,
        area.location_name AS area_name,
        u.full_name AS reviewed_by_name
    FROM shelter_occupancy_reports AS r
    INNER JOIN shelters AS s ON s.shelter_id = r.shelter_id
    INNER JOIN volunteers AS v ON v.volunteer_id = r.volunteer_id
    INNER JOIN disasters AS d ON d.disaster_id = r.disaster_id
    INNER JOIN locations AS area ON area.location_id = r.area_id
    LEFT JOIN users AS u ON u.user_id = r.reviewed_by
"""


@occupancy_bp.route("/occupancy-reports", methods=["GET"])
def list_reports():
    status = str(request.args.get("status") or "").strip().lower()
    if status and status not in {"pending", "verified", "rejected"}:
        return fail("Unknown status filter.")

    conditions, params = [], []
    if status:
        conditions.append("r.status = %s")
        params.append(status)
    for name in ("shelter_id", "disaster_id"):
        raw = request.args.get(name)
        if raw not in (None, ""):
            try:
                params.append(int(raw))
            except ValueError:
                return fail("Invalid filter value.")
            conditions.append(f"r.{name} = %s")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                f"{REPORT_SELECT} {where} "
                "ORDER BY FIELD(r.status, 'pending', 'verified', 'rejected'), "
                "r.submitted_at DESC, r.report_id DESC LIMIT 500",
                tuple(params),
            )
            rows = cursor.fetchall()

        rows = [
            with_consistency(row) for row in rows
            if in_scope(row["disaster_id"], row["area_id"])
        ]
        counts = {"pending": 0, "verified": 0, "rejected": 0}
        for row in rows:
            counts[row["status"]] += 1
        return jsonify({"success": True, "reports": rows, "counts": counts})
    except Exception:
        logging.exception("Could not list occupancy reports")
        return fail("Unable to load occupancy reports.", 500)
    finally:
        if connection:
            connection.close()


@occupancy_bp.route("/occupancy-reports/<int:report_id>", methods=["GET"])
def report_detail(report_id):
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(f"{REPORT_SELECT} WHERE r.report_id = %s", (report_id,))
            row = cursor.fetchone()
            if not row or not in_scope(row["disaster_id"], row["area_id"]):
                return fail("Report not found.", 404)
            cursor.execute(
                """
                SELECT a.action, a.from_status, a.to_status, a.remarks,
                       a.created_at, u.full_name AS user_name
                FROM shelter_occupancy_audit AS a
                LEFT JOIN users AS u ON u.user_id = a.user_id
                WHERE a.report_id = %s
                ORDER BY a.audit_id
                """,
                (report_id,),
            )
            history = cursor.fetchall()
        return jsonify({"success": True, "report": with_consistency(row), "history": history})
    except Exception:
        logging.exception("Could not load occupancy report")
        return fail("Unable to load the report.", 500)
    finally:
        if connection:
            connection.close()


@occupancy_bp.route("/occupancy-reports/<int:report_id>/review", methods=["PUT"])
def review_report(report_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Please provide valid JSON.")

    decision = str(data.get("decision") or "").strip().lower()
    if decision not in REVIEW_DECISIONS:
        return fail("Decision must be approve or reject.")
    remarks = data.get("remarks")
    if remarks is not None and not isinstance(remarks, str):
        return fail("Remarks must be text.")
    remarks = (remarks or "").strip() or None
    if remarks and len(remarks) > 500:
        return fail("Remarks cannot exceed 500 characters.")
    if decision == "reject" and (not remarks or len(remarks) < 3):
        return fail("Give a reason for rejecting this report.")

    reviewer_id = session.get("user_id")
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            # Lock order is always shelter first, then report (same as a
            # volunteer submission), so two simultaneous actions cannot deadlock.
            cursor.execute(
                "SELECT shelter_id FROM shelter_occupancy_reports WHERE report_id = %s",
                (report_id,),
            )
            found = cursor.fetchone()
            if not found:
                connection.rollback()
                return fail("Report not found.", 404)
            cursor.execute(
                """
                SELECT shelter_id, capacity, occupied_count, status
                FROM shelters WHERE shelter_id = %s FOR UPDATE
                """,
                (found["shelter_id"],),
            )
            shelter = cursor.fetchone()
            cursor.execute(
                "SELECT * FROM shelter_occupancy_reports WHERE report_id = %s FOR UPDATE",
                (report_id,),
            )
            report = cursor.fetchone()
            if not report or not in_scope(report["disaster_id"], report["area_id"]):
                connection.rollback()
                return fail("Report not found.", 404)
            if report["status"] != "pending":
                connection.rollback()
                return fail("This report has already been reviewed.", 409)

            new_status = REVIEW_DECISIONS[decision]
            official_before = official_after = None

            if decision == "approve":
                if shelter["status"] == "temporarily_closed":
                    connection.rollback()
                    return fail("The shelter is temporarily closed. Reopen it before approving.", 409)
                if report["current_occupancy"] > shelter["capacity"]:
                    connection.rollback()
                    return fail(
                        "The reported occupancy is above the shelter's current capacity. "
                        "Reject it or correct the capacity first.", 409,
                    )

                # Never let an older snapshot overwrite a newer verified one.
                cursor.execute(
                    """
                    SELECT report_id FROM shelter_occupancy_reports
                    WHERE shelter_id = %s AND status = 'verified'
                      AND (report_date > %s
                           OR (report_date = %s
                               AND FIELD(reporting_shift, 'morning', 'afternoon', 'evening', 'night')
                                 > FIELD(%s, 'morning', 'afternoon', 'evening', 'night')))
                    LIMIT 1
                    """,
                    (report["shelter_id"], report["report_date"],
                     report["report_date"], report["reporting_shift"]),
                )
                if cursor.fetchone():
                    connection.rollback()
                    return fail(
                        "A newer report for this shelter has already been approved. "
                        "Reject this older one instead.", 409,
                    )

                official_before = shelter["occupied_count"]
                official_after = report["current_occupancy"]
                cursor.execute(
                    """
                    UPDATE shelters
                    SET occupied_count = %s, status = %s,
                        occupancy_source = 'volunteer_report',
                        occupancy_verified_at = NOW(), occupancy_report_id = %s
                    WHERE shelter_id = %s
                    """,
                    (official_after,
                     shelter_status_for(shelter["status"], official_after, shelter["capacity"]),
                     report_id, report["shelter_id"]),
                )

            cursor.execute(
                """
                UPDATE shelter_occupancy_reports
                SET status = %s, reviewed_by = %s, reviewed_at = NOW(),
                    review_remarks = %s, official_before = %s, official_after = %s
                WHERE report_id = %s AND status = 'pending'
                """,
                (new_status, reviewer_id, remarks, official_before, official_after, report_id),
            )
            audit(cursor, report, reviewer_id,
                  "approved" if decision == "approve" else "rejected",
                  "pending", new_status, remarks)

        connection.commit()
        return jsonify({
            "success": True,
            "message": (
                f"Report approved. Official occupancy is now {official_after}."
                if decision == "approve" else "Report rejected. Shelter occupancy is unchanged."
            ),
            "status": new_status,
            "official_occupancy": official_after,
        })
    except Exception:
        if connection:
            connection.rollback()
        logging.exception("Could not review occupancy report")
        return fail("Unable to review the report.", 500)
    finally:
        if connection:
            connection.close()
