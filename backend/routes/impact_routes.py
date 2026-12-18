import logging
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request, session

from config.db import get_db_connection


import scope
# Module 9: append-only impact report snapshots per (disaster, affected area).
impact_bp = Blueprint("impact", __name__)

READ_ROLES = {"admin", "coordinator", "ngo"}
ADD_ROLES = {"admin", "coordinator", "ngo"}
VERIFY_ROLES = {"admin"}
CORRECT_ROLES = {"admin"}

COUNT_FIELDS = [
    ("deaths_count", "Deaths"),
    ("injured_count", "Injured"),
    ("missing_count", "Missing"),
    ("rescued_count", "Rescued"),
    ("affected_population", "Affected population"),
]
COUNT_KEYS = [key for key, _ in COUNT_FIELDS]
MAX_COUNT = 100_000_000

VERIFIED_STATES = {"partially_verified", "verified"}

REPORT_COLUMNS = """
    r.impact_id, r.disaster_id, d.disaster_type,
    r.location_id, l.location_name AS area_name,
    r.deaths_count, r.injured_count, r.missing_count,
    r.rescued_count, r.affected_population,
    r.statistics_date, r.source_name, r.source_reference,
    r.verification_status, r.notes, r.correction_of,
    r.reported_by, ru.full_name AS reported_by_name,
    r.verified_by, vu.full_name AS verified_by_name, r.verified_at,
    r.reported_at, r.updated_at
"""

REPORT_JOINS = """
    FROM disaster_impact_statistics AS r
    INNER JOIN disasters AS d ON d.disaster_id = r.disaster_id
    INNER JOIN locations AS l ON l.location_id = r.location_id
    LEFT JOIN users AS ru ON ru.user_id = r.reported_by
    LEFT JOIN users AS vu ON vu.user_id = r.verified_by
"""


def fail(message, status=400):
    return jsonify({"success": False, "message": message}), status


def check_role(allowed):
    if not session.get("user_id"):
        return fail("Please log in first.", 401)
    role = str(session.get("role", "")).strip().lower()
    if role not in allowed:
        return fail("You do not have permission to perform this action.", 403)
    return None


def sort_key(row):
    return (str(row["statistics_date"]), int(row["impact_id"]))


def latest_per_area(rows):
    """Latest applicable report for each area (never a sum of history)."""
    latest = {}
    for row in sorted(rows, key=sort_key):
        latest[row["location_id"]] = row
    return latest


def build_summary(areas, latest):
    totals = {key: 0 for key in COUNT_KEYS}
    statuses = {"unverified": 0, "partially_verified": 0, "verified": 0}
    last_date = None

    for row in latest.values():
        for key in COUNT_KEYS:
            totals[key] += int(row[key] or 0)
        statuses[row["verification_status"]] += 1
        if last_date is None or str(row["statistics_date"]) > str(last_date):
            last_date = row["statistics_date"]

    reported = len(latest)

    if reported and statuses["verified"] == reported and reported == len(areas):
        overall = "verified"
    elif statuses["verified"] or statuses["partially_verified"]:
        overall = "partially_verified"
    else:
        overall = "unverified"

    return {
        **totals,
        "areas_total": len(areas),
        "areas_reported": reported,
        "status_counts": statuses,
        "overall_status": overall if reported else None,
        "last_statistics_date": last_date,
        "basis": "Latest report per affected area",
    }


def scoped_disaster_areas(cursor, disaster_id):
    areas = disaster_areas(cursor, disaster_id)
    current = scope.current()
    if current is None:
        return areas
    return [
        area for area in areas
        if (disaster_id, area["location_id"]) in current.pairs
    ]


def parse_date(value):
    if not isinstance(value, str) or not value.strip():
        return None, "Statistics date is required."
    text = value.strip().replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, pattern)
            break
        except ValueError:
            parsed = None
    if parsed is None:
        return None, "Statistics date is not a valid date."
    if parsed > datetime.now() + timedelta(days=1):
        return None, "Statistics date cannot be in the future."
    if parsed.year < 1990:
        return None, "Statistics date is not a valid date."
    return parsed, None


def parse_counts(data):
    values = {}
    for key, label in COUNT_FIELDS:
        raw = data.get(key)
        if raw in (None, ""):
            raw = 0
        if isinstance(raw, bool) or isinstance(raw, float) and raw != int(raw):
            return None, f"{label} must be a whole number."
        try:
            number = int(str(raw).strip()) if not isinstance(raw, int) else raw
        except (ValueError, TypeError):
            return None, f"{label} must be a whole number."
        if number < 0 or number > MAX_COUNT:
            return None, f"{label} must be between 0 and {MAX_COUNT}."
        values[key] = number
    return values, None


def positive_int(value):
    try:
        number = int(value)
        return number if number > 0 else None
    except (ValueError, TypeError):
        return None


def disaster_exists(cursor, disaster_id):
    cursor.execute("SELECT disaster_id FROM disasters WHERE disaster_id = %s", (disaster_id,))
    return cursor.fetchone() is not None


def permitted_areas(disaster_id):
    """None = unrestricted (admin); otherwise the set of assigned areas."""
    current = scope.current()
    if current is None:
        return None
    return {a for (d, a) in current.pairs if d == disaster_id}


def disaster_areas(cursor, disaster_id):
    cursor.execute("""
        SELECT l.location_id, l.location_name, l.district, l.state
        FROM disaster_areas AS da
        INNER JOIN locations AS l ON l.location_id = da.location_id
        WHERE da.disaster_id = %s
        ORDER BY l.location_name
    """, (disaster_id,))
    rows = cursor.fetchall()
    allowed = permitted_areas(disaster_id)
    if allowed is not None:
        rows = [r for r in rows if r["location_id"] in allowed]
    return rows


def disaster_rows(cursor, disaster_id, area_id=None):
    query = "SELECT " + REPORT_COLUMNS + REPORT_JOINS + " WHERE r.disaster_id = %s"
    params = [disaster_id]
    if area_id is not None:
        query += " AND r.location_id = %s"
        params.append(area_id)
    cursor.execute(query, tuple(params))
    rows = cursor.fetchall()
    allowed = permitted_areas(disaster_id)
    if allowed is not None:
        rows = [r for r in rows if r["location_id"] in allowed]
    return sorted(rows, key=sort_key, reverse=True)


def with_connection(handler):
    """Run handler(cursor) and map unexpected errors to a safe 500."""
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            result = handler(cursor)
        connection.commit()
        return result
    except Exception:
        if connection:
            connection.rollback()
        logging.exception("Impact statistics request failed")
        return fail("Unable to process the impact statistics request.", 500)
    finally:
        if connection:
            connection.close()


# ---------------- reads ----------------

@impact_bp.route("/impact-statistics/disasters", methods=["GET"])
def list_disasters():
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        cursor.execute("""
            SELECT disaster_id, disaster_type, status, severity
            FROM disasters
            ORDER BY disaster_id DESC
        """)
        rows = scope.restrict(cursor.fetchall(), "disaster_id")
        return jsonify({"success": True, "data": rows}), 200

    return with_connection(run)


@impact_bp.route("/impact-statistics/areas/<int:disaster_id>", methods=["GET"])
def list_areas(disaster_id):
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)
        return jsonify({"success": True, "data": scoped_disaster_areas(cursor, disaster_id)}), 200

    return with_connection(run)


@impact_bp.route("/impact-statistics/<int:disaster_id>", methods=["GET"])
def get_statistics(disaster_id):
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)

        areas = scoped_disaster_areas(cursor, disaster_id)
        rows = disaster_rows(cursor, disaster_id)
        allowed_ids = {area["location_id"] for area in areas}
        rows = [row for row in rows if row["location_id"] in allowed_ids]
        latest = latest_per_area(rows)

        table = []
        for area in areas:
            row = latest.get(area["location_id"])
            table.append({
                "location_id": area["location_id"],
                "area_name": area["location_name"],
                "district": area["district"],
                "report": row,
            })

        return jsonify({
            "success": True,
            "areas": table,
            "summary": build_summary(areas, latest),
        }), 200

    return with_connection(run)


@impact_bp.route("/impact-statistics/<int:disaster_id>/area/<int:location_id>", methods=["GET"])
def get_area_statistics(disaster_id, location_id):
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)
        if location_id not in {a["location_id"] for a in scoped_disaster_areas(cursor, disaster_id)}:
            return fail("That area is not an affected area of this disaster.", 404)
        rows = disaster_rows(cursor, disaster_id, location_id)
        return jsonify({
            "success": True,
            "latest": rows[0] if rows else None,
            "history": rows,
        }), 200

    return with_connection(run)


@impact_bp.route("/impact-statistics/<int:disaster_id>/history", methods=["GET"])
def get_history(disaster_id):
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)
        areas = scoped_disaster_areas(cursor, disaster_id)
        allowed_ids = {area["location_id"] for area in areas}
        rows = [
            row for row in disaster_rows(cursor, disaster_id)
            if row["location_id"] in allowed_ids
        ]
        return jsonify({"success": True, "count": len(rows), "data": rows}), 200

    return with_connection(run)


@impact_bp.route("/impact-statistics/<int:disaster_id>/summary", methods=["GET"])
def get_summary(disaster_id):
    error = check_role(READ_ROLES)
    if error:
        return error

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)
        areas = scoped_disaster_areas(cursor, disaster_id)
        allowed_ids = {area["location_id"] for area in areas}
        rows = [row for row in disaster_rows(cursor, disaster_id) if row["location_id"] in allowed_ids]
        latest = latest_per_area(rows)
        return jsonify({"success": True, "summary": build_summary(areas, latest)}), 200

    return with_connection(run)


# ---------------- create (append-only) ----------------

@impact_bp.route("/impact-statistics", methods=["POST"])
def add_report():
    error = check_role(ADD_ROLES)
    if error:
        return error

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Invalid request data.")

    disaster_id = positive_int(data.get("disaster_id"))
    location_id = positive_int(data.get("location_id"))

    if not disaster_id:
        return fail("Select a disaster.")
    if not location_id:
        return fail("Select an affected area.")

    counts, message = parse_counts(data)
    if message:
        return fail(message)

    stats_date, message = parse_date(data.get("statistics_date"))
    if message:
        return fail(message)

    source_name = data.get("source_name")
    source_reference = data.get("source_reference")
    notes = data.get("notes")

    for value, label in ((source_name, "Source name"), (source_reference, "Source reference"), (notes, "Notes")):
        if value is not None and not isinstance(value, str):
            return fail(f"{label} must be text.")

    source_name = (source_name or "").strip()
    source_reference = (source_reference or "").strip() or None
    notes = (notes or "").strip() or None

    if not source_name:
        return fail("Source name is required (the agency or organisation providing the figures).")
    if len(source_name) > 150:
        return fail("Source name must be 150 characters or fewer.")
    if source_reference and len(source_reference) > 255:
        return fail("Source reference must be 255 characters or fewer.")
    if notes and len(notes) > 1000:
        return fail("Notes must be 1000 characters or fewer.")

    correction_of = data.get("correction_of")
    if correction_of not in (None, ""):
        correction_of = positive_int(correction_of)
        if not correction_of:
            return fail("Invalid correction reference.")
        denied = check_role(CORRECT_ROLES)
        if denied:
            return denied
    else:
        correction_of = None

    def run(cursor):
        if not disaster_exists(cursor, disaster_id):
            return fail("Disaster not found.", 404)

        if location_id not in {a["location_id"] for a in disaster_areas(cursor, disaster_id)}:
            return fail("That area is not an affected area of the selected disaster.")

        if correction_of:
            cursor.execute("""
                SELECT impact_id FROM disaster_impact_statistics
                WHERE impact_id = %s AND disaster_id = %s AND location_id = %s
            """, (correction_of, disaster_id, location_id))
            if not cursor.fetchone():
                return fail("The report being corrected does not exist for this disaster and area.")

        # New reports are always Unverified; verification is a separate action.
        cursor.execute("""
            INSERT INTO disaster_impact_statistics (
                disaster_id, location_id,
                deaths_count, injured_count, missing_count,
                rescued_count, affected_population,
                statistics_date, source_name, source_reference,
                verification_status, notes, correction_of, reported_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    'unverified', %s, %s, %s)
        """, (
            disaster_id, location_id,
            counts["deaths_count"], counts["injured_count"], counts["missing_count"],
            counts["rescued_count"], counts["affected_population"],
            stats_date.strftime("%Y-%m-%d %H:%M:%S"), source_name, source_reference,
            notes, correction_of, session.get("user_id"),
        ))

        return jsonify({
            "success": True,
            "message": "Impact report saved as Unverified.",
            "impact_id": cursor.lastrowid,
        }), 201

    return with_connection(run)


# ---------------- verify (status only; figures are never edited) ----------------

@impact_bp.route("/impact-statistics/<int:impact_id>/verify", methods=["PUT"])
def verify_report(impact_id):
    error = check_role(VERIFY_ROLES)
    if error:
        return error

    data = request.get_json(silent=True)

    if (
        not isinstance(data, dict)
        or set(data.keys()) != {"verification_status"}
        or data.get("verification_status") not in VERIFIED_STATES
    ):
        return fail("Choose Partially verified or Verified.")

    new_status = data["verification_status"]

    def run(cursor):
        cursor.execute("""
            SELECT impact_id, verification_status
            FROM disaster_impact_statistics
            WHERE impact_id = %s
            FOR UPDATE
        """, (impact_id,))
        row = cursor.fetchone()

        if not row:
            return fail("Impact report not found.", 404)

        current = row["verification_status"]

        if current == "verified":
            return fail("This report is already verified.", 409)
        if current == new_status:
            return fail("This report already has that status.", 409)

        cursor.execute("""
            UPDATE disaster_impact_statistics
            SET verification_status = %s,
                verified_by = %s,
                verified_at = CURRENT_TIMESTAMP
            WHERE impact_id = %s
        """, (new_status, session.get("user_id"), impact_id))

        return jsonify({"success": True, "message": "Verification status updated."}), 200

    return with_connection(run)
