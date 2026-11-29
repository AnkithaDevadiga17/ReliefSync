import logging

from flask import Blueprint, jsonify, request, session

from config.db import get_db_connection


volunteer_dashboard_bp = Blueprint(
    "volunteer_dashboard",
    __name__
)


VOLUNTEER_PROFILE_SQL = """
    SELECT
        v.volunteer_id,
        v.user_id,
        v.full_name,
        v.email,
        v.phone,
        v.skills,
        v.location_id,
        v.availability,
        v.registered_at,

        l.location_name,
        l.district,
        l.state,
        l.country,
        l.parent_location_id,

        COALESCE(l.parent_location_id, l.location_id) AS area_id,
        COALESCE(pl.location_name, l.location_name) AS area_name

    FROM volunteers AS v

    INNER JOIN users AS u
        ON u.user_id = %s

    LEFT JOIN locations AS l
        ON l.location_id = v.location_id

    LEFT JOIN locations AS pl
        ON pl.location_id = l.parent_location_id

    WHERE
        v.user_id = %s

        OR (
            v.user_id IS NULL
            AND u.email IS NOT NULL
            AND LOWER(v.email) = LOWER(u.email)
        )

    ORDER BY
        CASE
            WHEN v.user_id = %s THEN 0
            ELSE 1
        END,

        v.registered_at DESC

    LIMIT 1
"""


def find_volunteer(cursor, user_id):
    """Volunteer profile linked to this login (user_id first, then email)."""
    cursor.execute(VOLUNTEER_PROFILE_SQL, (user_id, user_id, user_id))
    return cursor.fetchone()


def volunteer_access_error():
    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    role = str(session.get("role", "")).strip().lower()

    if role != "volunteer":
        return jsonify({
            "success": False,
            "message": "This action is available only to volunteers."
        }), 403

    return None


@volunteer_dashboard_bp.route(
    "/volunteer/my-dashboard",
    methods=["GET"]
)
def get_my_volunteer_dashboard():

    # Only volunteers can access their personal dashboard.
    if not session.get("user_id"):

        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    role = str(
        session.get("role", "")
    ).strip().lower()

    if role != "volunteer":

        return jsonify({
            "success": False,
            "message": "This dashboard is available only to volunteers."
        }), 403


    user_id = session.get("user_id")

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            volunteer = find_volunteer(cursor, user_id)


            # The volunteer account may exist without a profile.
            if not volunteer:

                return jsonify({
                    "success": True,
                    "profile": None,
                    "assignments": [],
                    "areas": [],
                    "sites": [],
                    "stats": {
                        "total_assignments": 0,
                        "active_assignments": 0,
                        "completed_assignments": 0,
                        "cancelled_assignments": 0
                    },
                    "message": (
                        "Your volunteer profile is not linked to this "
                        "login account. Please contact your coordinator."
                    )
                }), 200


            # Retrieve only this volunteer's assignments.
            cursor.execute("""
                SELECT
                    a.assignment_id,
                    a.volunteer_id,
                    a.disaster_id,
                    a.assigned_role,
                    a.assignment_status,
                    a.assigned_at,
                    a.notes,

                    d.disaster_type,
                    d.severity,
                    d.status AS disaster_status,
                    d.description AS disaster_description,
                    d.incident_date,

                    l.location_name,
                    l.district,
                    l.state,

                    u.full_name AS assigned_by_name

                FROM volunteer_assignments AS a

                INNER JOIN disasters AS d
                    ON d.disaster_id = a.disaster_id

                LEFT JOIN locations AS l
                    ON l.location_id = d.location_id

                LEFT JOIN users AS u
                    ON u.user_id = a.assigned_by

                WHERE a.volunteer_id = %s

                ORDER BY a.assigned_at DESC
            """, (volunteer["volunteer_id"],))

            assignments = cursor.fetchall()

            # Affected areas of the assigned disasters, plus the
            # volunteer's own home area.
            disaster_ids = sorted({
                item["disaster_id"] for item in assignments
            })

            for item in assignments:
                item["areas"] = []

            areas_by_id = {}

            if volunteer["area_id"] is not None:
                areas_by_id[volunteer["area_id"]] = {
                    "area_id": volunteer["area_id"],
                    "area_name": volunteer["area_name"],
                    "is_home_area": True
                }

            if disaster_ids:
                marks = ",".join(["%s"] * len(disaster_ids))

                cursor.execute(f"""
                    SELECT
                        da.disaster_id,
                        l.location_id AS area_id,
                        l.location_name AS area_name
                    FROM disaster_areas AS da
                    INNER JOIN locations AS l
                        ON l.location_id = da.location_id
                    WHERE da.disaster_id IN ({marks})
                    ORDER BY l.location_name
                """, tuple(disaster_ids))

                for row in cursor.fetchall():
                    for item in assignments:
                        if item["disaster_id"] == row["disaster_id"]:
                            item["areas"].append({
                                "area_id": row["area_id"],
                                "area_name": row["area_name"]
                            })

                    areas_by_id.setdefault(row["area_id"], {
                        "area_id": row["area_id"],
                        "area_name": row["area_name"],
                        "is_home_area": False
                    })

            # Shelters and other operational sites inside those areas.
            sites = []

            if areas_by_id:
                area_ids = sorted(areas_by_id)
                marks = ",".join(["%s"] * len(area_ids))

                cursor.execute(f"""
                    SELECT
                        s.shelter_id,
                        s.shelter_name,
                        s.status,
                        s.capacity,
                        s.occupied_count,
                        l.location_id,
                        l.location_name,
                        COALESCE(l.parent_location_id, l.location_id)
                            AS area_id
                    FROM shelters AS s
                    INNER JOIN locations AS l
                        ON l.location_id = s.location_id
                    WHERE COALESCE(l.parent_location_id, l.location_id)
                          IN ({marks})
                    ORDER BY s.shelter_name
                """, tuple(area_ids))

                for row in cursor.fetchall():
                    row["area_name"] = areas_by_id[row["area_id"]]["area_name"]
                    sites.append(row)


        # Calculate statistics from this volunteer's own records.
        total = len(assignments)

        active = sum(
            1 for item in assignments
            if item["assignment_status"] in {
                "assigned",
                "in_progress"
            }
        )

        completed = sum(
            1 for item in assignments
            if item["assignment_status"] == "completed"
        )

        cancelled = sum(
            1 for item in assignments
            if item["assignment_status"] == "cancelled"
        )


        return jsonify({
            "success": True,

            "profile": volunteer,

            "assignments": assignments,

            "areas": list(areas_by_id.values()),

            "sites": sites,

            "stats": {
                "total_assignments": total,
                "active_assignments": active,
                "completed_assignments": completed,
                "cancelled_assignments": cancelled
            }

        }), 200


    except Exception:

        logging.exception(
            "Could not load volunteer dashboard"
        )

        return jsonify({
            "success": False,
            "message": "Unable to load your volunteer dashboard."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# VOLUNTEER MARKS OWN TASK AS COMPLETED
# Only {"assignment_status": "completed"} is accepted.
# --------------------------------------------------

@volunteer_dashboard_bp.route(
    "/volunteer/my-assignments/<int:assignment_id>",
    methods=["PUT"]
)
def complete_my_assignment(assignment_id):

    access_error = volunteer_access_error()

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if (
        not isinstance(data, dict)
        or set(data.keys()) != {"assignment_status"}
        or data.get("assignment_status") != "completed"
    ):
        return jsonify({
            "success": False,
            "message": "Volunteers may only mark a task as completed."
        }), 400

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            volunteer = find_volunteer(cursor, session.get("user_id"))

            if not volunteer:
                return jsonify({
                    "success": False,
                    "message": "Your volunteer profile is not linked to this login."
                }), 404

            cursor.execute("""
                SELECT assignment_id, volunteer_id, assignment_status
                FROM volunteer_assignments
                WHERE assignment_id = %s
                FOR UPDATE
            """, (assignment_id,))

            assignment = cursor.fetchone()

            # Same answer for "missing" and "someone else's".
            if (
                not assignment
                or int(assignment["volunteer_id"])
                != int(volunteer["volunteer_id"])
            ):
                return jsonify({
                    "success": False,
                    "message": "Assignment not found."
                }), 404

            if assignment["assignment_status"] not in {
                "assigned",
                "in_progress"
            }:
                return jsonify({
                    "success": False,
                    "message": "Only an active task can be completed."
                }), 409

            cursor.execute("""
                UPDATE volunteer_assignments
                SET assignment_status = 'completed'
                WHERE assignment_id = %s
            """, (assignment_id,))

            # Free the volunteer if no other active task remains.
            cursor.execute("""
                SELECT COUNT(*) AS active_count
                FROM volunteer_assignments
                WHERE volunteer_id = %s
                  AND assignment_status IN ('assigned', 'in_progress')
            """, (volunteer["volunteer_id"],))

            remaining = cursor.fetchone()

            if int(remaining["active_count"]) == 0:
                cursor.execute("""
                    UPDATE volunteers
                    SET availability = 'available'
                    WHERE volunteer_id = %s
                      AND availability = 'assigned'
                """, (volunteer["volunteer_id"],))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Task marked as completed."
        }), 200

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not complete volunteer assignment")

        return jsonify({
            "success": False,
            "message": "Unable to update the task."
        }), 500

    finally:

        if connection:
            connection.close()
