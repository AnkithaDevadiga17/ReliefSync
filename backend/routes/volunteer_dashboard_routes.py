import logging
import re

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
        v.address,
        v.skills,
        v.location_id,
        v.availability,
        v.verification_status,
        v.registered_at,
        EXISTS (
            SELECT 1
            FROM volunteer_verification_audit AS audit
            WHERE audit.volunteer_id = v.volunteer_id
              AND audit.action = 'request_resubmission'
              AND audit.created_at > COALESCE(
                  (
                      SELECT MAX(document.submitted_at)
                      FROM volunteer_identity_documents AS document
                      WHERE document.volunteer_id = v.volunteer_id
                  ),
                  v.registered_at
              )
        ) AS resubmission_requested,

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
                    "resources": [],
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
                    a.assignment_type,
                    a.shelter_id,
                    a.reporting_shift,
                    sh.shelter_name AS assigned_shelter_name,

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

                LEFT JOIN shelters AS sh
                    ON sh.shelter_id = a.shelter_id

                WHERE a.volunteer_id = %s

                ORDER BY a.assigned_at DESC
            """, (volunteer["volunteer_id"],))

            assignments = cursor.fetchall()

            areas_by_id = {}

            if volunteer["area_id"] is not None:
                areas_by_id[volunteer["area_id"]] = {
                    "area_id": volunteer["area_id"],
                    "area_name": volunteer["area_name"],
                    "is_home_area": True
                }

            home_area = next(iter(areas_by_id.values()), None)
            for item in assignments:
                destination_match = re.search(
                    r"Destination area:\s*([^\r\n]+)",
                    str(item.get("notes") or ""),
                    re.IGNORECASE
                )
                item["destination_name"] = (
                    destination_match.group(1).strip()
                    if destination_match
                    else volunteer["area_name"]
                )
                item["areas"] = (
                    [{
                        "area_id": (
                            volunteer["area_id"]
                            if item["destination_name"] == volunteer["area_name"]
                            else None
                        ),
                        "area_name": item["destination_name"]
                    }]
                    if item["destination_name"]
                    else []
                )

            # Show only sites in the volunteer's registered area.
            sites = []

            if home_area:
                cursor.execute("""
                    SELECT
                        l.location_id AS site_id,
                        l.location_name,
                        l.location_type,
                        COALESCE(l.parent_location_id, l.location_id)
                            AS area_id,
                        s.shelter_id,
                        COALESCE(s.shelter_name, l.location_name)
                            AS shelter_name,
                        s.status,
                        s.capacity,
                        s.occupied_count,
                        (s.capacity - s.occupied_count) AS available
                    FROM locations AS l
                    LEFT JOIN shelters AS s
                        ON s.location_id = l.location_id
                    WHERE l.parent_location_id = %s
                       OR (
                           l.location_id = %s
                           AND s.shelter_id IS NOT NULL
                       )
                    ORDER BY l.location_name
                """, (volunteer["area_id"], volunteer["area_id"]))

                for row in cursor.fetchall():
                    row["area_name"] = home_area["area_name"]
                    sites.append(row)

            resources = []

            if volunteer["location_id"] is not None:
                cursor.execute("""
                    SELECT
                        r.resource_id,
                        r.location_id,
                        l.location_name,
                        r.resource_name,
                        r.category,
                        r.quantity_available,
                        r.unit,
                        r.minimum_stock,
                        CASE
                            WHEN r.quantity_available <= 0
                                THEN 'out_of_stock'
                            WHEN r.quantity_available <= r.minimum_stock
                                THEN 'low_stock'
                            ELSE 'available'
                        END AS stock_status
                    FROM resources AS r
                    LEFT JOIN locations AS l
                        ON l.location_id = r.location_id
                    WHERE r.location_id = %s
                    ORDER BY r.resource_name
                """, (volunteer["location_id"],))
                resources = cursor.fetchall()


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

            "resources": resources,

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
                SELECT assignment_id, volunteer_id, assignment_status,
                       disaster_id, notes
                FROM volunteer_assignments
                WHERE assignment_id = %s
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

            marker = re.search(
                r"\[ReliefSync allocation:A(\d+)\]",
                assignment.get("notes") or "",
            )
            if marker:
                cursor.execute("""
                    SELECT allocation_status
                    FROM resource_allocations
                    WHERE allocation_id = %s AND disaster_id = %s
                    FOR UPDATE
                """, (int(marker.group(1)), assignment["disaster_id"]))
                linked_allocation = cursor.fetchone()
                if (
                    not linked_allocation
                    or linked_allocation["allocation_status"] != "dispatched"
                ):
                    return jsonify({
                        "success": False,
                        "message": "A transfer task can only be completed after dispatch.",
                    }), 409

            cursor.execute("""
                SELECT assignment_id, volunteer_id, assignment_status
                FROM volunteer_assignments
                WHERE assignment_id = %s
                FOR UPDATE
            """, (assignment_id,))
            assignment = cursor.fetchone()
            if (
                not assignment
                or int(assignment["volunteer_id"])
                != int(volunteer["volunteer_id"])
            ):
                return jsonify({
                    "success": False,
                    "message": "Assignment not found.",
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
