import logging
import re

import pymysql
from flask import Blueprint, jsonify, request, session

from config.db import get_db_connection


import scope
from location_types import category_of, is_known_type
volunteer_bp = Blueprint("volunteers", __name__)

MANAGER_ROLES = {"admin", "coordinator", "ngo"}
READ_ROLES = {"admin", "coordinator", "ngo"}

VOLUNTEER_AVAILABILITY = {
    "available",
    "assigned",
    "unavailable"
}

ACTIVE_ASSIGNMENT_STATUSES = {
    "assigned",
    "in_progress"
}

ASSIGNMENT_TRANSITIONS = {
    "assigned": ["in_progress", "completed", "cancelled"],
    "in_progress": ["completed", "cancelled"],
    "completed": [],
    "cancelled": []
}


# --------------------------------------------------
# ACCESS CHECKS
# --------------------------------------------------

def check_role(allowed_roles):

    user_id = session.get("user_id")

    role = str(
        session.get("role", "")
    ).strip().lower()

    if not user_id:
        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    if role not in allowed_roles:
        return jsonify({
            "success": False,
            "message": "You do not have permission to perform this action."
        }), 403

    return None


def check_ngo_assignment_scope(disaster_id, area_id):
    if str(session.get("role", "")).strip().lower() != "ngo":
        return None

    current_scope = scope.current()
    if (
        current_scope is None
        or (disaster_id, area_id) not in current_scope.pairs
    ):
        return jsonify({
            "success": False,
            "message": "You do not have access to that disaster and affected area."
        }), 403

    return None


def ngo_assignment_within_scope(cursor, assignment, current_scope):
    if current_scope is None or (
        assignment["disaster_id"],
        assignment["volunteer_area_id"],
    ) not in current_scope.pairs:
        return False

    transfer_match = re.search(
        r"\[ReliefSync allocation:A(\d+)\]",
        assignment.get("notes") or "",
    )
    if not transfer_match:
        return True

    cursor.execute("""
        SELECT
            a.disaster_id,
            COALESCE(source.parent_location_id, source.location_id)
                AS source_area_id,
            COALESCE(destination.parent_location_id, destination.location_id)
                AS destination_area_id
        FROM resource_allocations AS a
        INNER JOIN resources AS r ON r.resource_id = a.resource_id
        INNER JOIN locations AS source ON source.location_id = r.location_id
        INNER JOIN locations AS destination
            ON destination.location_id = a.destination_location_id
        WHERE a.allocation_id = %s
    """, (int(transfer_match.group(1)),))
    transfer = cursor.fetchone()
    return bool(
        transfer
        and transfer["disaster_id"] == assignment["disaster_id"]
        and (
            assignment["disaster_id"],
            transfer["source_area_id"],
        ) in current_scope.pairs
        and (
            assignment["disaster_id"],
            transfer["destination_area_id"],
        ) in current_scope.pairs
    )


def validate_transfer_assignment_scope(cursor, allocation_id, disaster_id):
    cursor.execute("""
        SELECT a.allocation_status, a.disaster_id,
               a.destination_shelter_id,
               COALESCE(source.parent_location_id, source.location_id)
                   AS source_area_id,
               COALESCE(destination.parent_location_id, destination.location_id)
                   AS destination_area_id,
               destination.location_type AS destination_type
        FROM resource_allocations AS a
        INNER JOIN resources AS r ON r.resource_id = a.resource_id
        INNER JOIN locations AS source ON source.location_id = r.location_id
        INNER JOIN locations AS destination
            ON destination.location_id = a.destination_location_id
        WHERE a.allocation_id = %s AND a.disaster_id = %s
        FOR UPDATE
    """, (allocation_id, disaster_id))
    transfer = cursor.fetchone()
    if not transfer:
        return None, "Transfer allocation not found."
    source_area_id = transfer["source_area_id"]
    destination_area_id = transfer["destination_area_id"]
    if (
        transfer["destination_shelter_id"] is not None
        or not is_known_type(transfer["destination_type"])
        or category_of(transfer["destination_type"]) != "geographical"
        or source_area_id == destination_area_id
    ):
        return None, "The linked allocation is not an area-to-area transfer."

    cursor.execute("""
        SELECT location_id
        FROM disaster_areas
        WHERE disaster_id = %s AND location_id IN (%s, %s)
    """, (disaster_id, source_area_id, destination_area_id))
    linked_areas = {row["location_id"] for row in cursor.fetchall()}
    if linked_areas != {source_area_id, destination_area_id}:
        return None, "The transfer areas are no longer linked to this disaster."

    current_scope = scope.current()
    if current_scope is not None and (
        (disaster_id, source_area_id) not in current_scope.pairs
        or (disaster_id, destination_area_id) not in current_scope.pairs
    ):
        return None, "You do not have access to both transfer areas."
    return transfer, None


# --------------------------------------------------
# VALIDATE VOLUNTEER DATA
# --------------------------------------------------

def validate_volunteer(data, existing=None):

    if not isinstance(data, dict):
        return None, "Please provide valid volunteer details."

    values = {
        "location_id": None,
        "full_name": "",
        "email": None,
        "phone": "",
        "skills": None,
        "availability": "available"
    }

    if existing:
        values.update(existing)

    values.update({
        key: value
        for key, value in data.items()
        if key in values
    })

    # Every registered volunteer must belong to a location.
    try:

        if values["location_id"] in ("", None):
            return None, "Please select a volunteer location."

        values["location_id"] = int(values["location_id"])

        if values["location_id"] <= 0:
            raise ValueError

    except (ValueError, TypeError):

        return None, "Please select a valid location."


    # Name
    values["full_name"] = str(
        values["full_name"] or ""
    ).strip()

    if not values["full_name"] or len(values["full_name"]) > 120:

        return None, "Name is required and must be within 120 characters."


    # Phone
    values["phone"] = str(
        values["phone"] or ""
    ).strip()

    if not values["phone"] or len(values["phone"]) > 20:

        return None, "A valid phone number is required."


    # Email
    if values["email"] is not None:

        values["email"] = str(
            values["email"]
        ).strip().lower() or None

        if values["email"] and len(values["email"]) > 150:

            return None, "Email cannot exceed 150 characters."


    # Skills
    if values["skills"] is not None:

        values["skills"] = str(
            values["skills"]
        ).strip() or None


    # Availability
    values["availability"] = str(
        values["availability"] or ""
    ).strip().lower()

    if values["availability"] not in VOLUNTEER_AVAILABILITY:

        return None, "Invalid availability status."


    # Assignment status is controlled by assignment operations.
    if (
        "availability" in data
        and values["availability"] == "assigned"
    ):

        return None, (
            "Assigned status is managed automatically when "
            "a volunteer is assigned to a disaster."
        )

    return values, None


# --------------------------------------------------
# CHECK LOCATION
# --------------------------------------------------

def location_exists(cursor, location_id):

    cursor.execute("""
        SELECT location_id
        FROM locations
        WHERE location_id = %s
    """, (location_id,))

    return cursor.fetchone() is not None


# --------------------------------------------------
# LINK VOLUNTEER TO A MATCHING LOGIN ACCOUNT
# --------------------------------------------------

def find_linked_user(cursor, email, exclude_volunteer_id=None):

    if not email:
        return None, None

    cursor.execute("""
        SELECT user_id, role
        FROM users
        WHERE LOWER(email) = LOWER(%s)
        LIMIT 1
    """, (email,))

    account = cursor.fetchone()

    if not account:
        return None, None

    # Only link actual volunteer login accounts.
    if str(account["role"]).strip().lower() != "volunteer":
        return None, None

    user_id = account["user_id"]

    query = """
        SELECT volunteer_id
        FROM volunteers
        WHERE user_id = %s
    """

    parameters = [user_id]

    if exclude_volunteer_id is not None:

        query += " AND volunteer_id != %s"

        parameters.append(exclude_volunteer_id)

    query += " LIMIT 1"

    cursor.execute(query, tuple(parameters))

    existing_profile = cursor.fetchone()

    if existing_profile:

        return None, (
            "This volunteer login account is already linked "
            "to another volunteer profile."
        )

    return user_id, None


# --------------------------------------------------
# LOCATION-WISE VOLUNTEER SUMMARY
# --------------------------------------------------

def get_volunteer_location_summary(cursor, location_id=None):

    query = """
        SELECT
            l.location_id,
            l.location_name,
            l.district,
            l.state,

            COUNT(v.volunteer_id) AS total_volunteers,

            COALESCE(
                SUM(
                    CASE
                        WHEN v.availability = 'available'
                        THEN 1 ELSE 0
                    END
                ), 0
            ) AS available_volunteers,

            COALESCE(
                SUM(
                    CASE
                        WHEN v.availability = 'assigned'
                        THEN 1 ELSE 0
                    END
                ), 0
            ) AS assigned_volunteers,

            COALESCE(
                SUM(
                    CASE
                        WHEN v.availability = 'unavailable'
                        THEN 1 ELSE 0
                    END
                ), 0
            ) AS unavailable_volunteers

        FROM locations AS l

        LEFT JOIN volunteers AS v
            ON l.location_id = v.location_id
    """

    parameters = []

    if location_id is not None:

        query += " WHERE l.location_id = %s"

        parameters.append(location_id)

    query += """
        GROUP BY
            l.location_id,
            l.location_name,
            l.district,
            l.state

        ORDER BY l.location_name
    """

    cursor.execute(query, tuple(parameters))

    return cursor.fetchall()


# --------------------------------------------------
# GET VOLUNTEER LOCATIONS
# --------------------------------------------------

@volunteer_bp.route("/volunteer-locations", methods=["GET"])
def get_volunteer_locations():

    access_error = check_role(READ_ROLES)

    if access_error:
        return access_error

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    location_id,
                    location_name,
                    district,
                    state
                FROM locations
                ORDER BY location_name
            """)

            locations = scope.restrict(cursor.fetchall(), "location_id")

        return jsonify({
            "success": True,
            "data": locations
        }), 200

    except Exception:

        logging.exception("Could not fetch volunteer locations")

        return jsonify({
            "success": False,
            "message": "Unable to fetch volunteer locations."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# GET VOLUNTEERS
# Admin: All locations or selected location
# Coordinator: Must select a monitoring location
# --------------------------------------------------

@volunteer_bp.route("/volunteers", methods=["GET"])
def get_volunteers():

    access_error = check_role(READ_ROLES)

    if access_error:
        return access_error

    role = str(
        session.get("role", "")
    ).strip().lower()

    location_param = request.args.get("location_id")

    selected_location_id = None

    if location_param:

        try:
            selected_location_id = int(location_param)

            if selected_location_id <= 0:
                raise ValueError

        except (ValueError, TypeError):

            return jsonify({
                "success": False,
                "message": "Invalid location selection."
            }), 400

    if role in {"coordinator", "ngo"} and selected_location_id is None:

        return jsonify({
            "success": True,
            "count": 0,
            "data": [],
            "location_summary": [],
            "requires_location_selection": True
        }), 200

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            if selected_location_id is not None:

                if not location_exists(cursor, selected_location_id):

                    return jsonify({
                        "success": False,
                        "message": "Selected location does not exist."
                    }), 404


            query = """
                SELECT
                    v.volunteer_id,
                    v.user_id,
                    v.location_id,
                    l.location_name,
                    l.district,
                    l.state,
                    v.full_name,
                    v.email,
                    v.phone,
                    v.skills,
                    v.availability,
                    EXISTS (
                        SELECT 1
                        FROM volunteer_assignments AS active_assignment
                        WHERE active_assignment.volunteer_id = v.volunteer_id
                          AND active_assignment.assignment_status
                              IN ('assigned', 'in_progress')
                    ) AS has_active_assignment,
                    v.registered_at

                FROM volunteers AS v

                LEFT JOIN locations AS l
                    ON v.location_id = l.location_id
            """

            parameters = []

            if selected_location_id is not None:

                # An area also includes volunteers based at its
                # operational sites (home bases, camps, shelters).
                query += """
                    WHERE (
                        v.location_id = %s
                        OR l.parent_location_id = %s
                    )
                """

                parameters.extend([selected_location_id, selected_location_id])

            query += " ORDER BY v.registered_at DESC"

            cursor.execute(query, tuple(parameters))

            volunteers = cursor.fetchall()


            # Admin gets an overview of every registered location.
            if role in {"admin", "ngo"} and selected_location_id is None:

                location_summary = get_volunteer_location_summary(cursor)

            elif selected_location_id is not None:

                location_summary = get_volunteer_location_summary(
                    cursor,
                    selected_location_id
                )

            else:

                location_summary = []


        volunteers = scope.restrict(volunteers, "location_id")
        location_summary = scope.restrict(location_summary, "location_id")

        return jsonify({
            "success": True,
            "count": len(volunteers),
            "data": volunteers,
            "location_summary": location_summary,
            "selected_location_id": selected_location_id
        }), 200

    except Exception:

        logging.exception("Could not retrieve volunteers")

        return jsonify({
            "success": False,
            "message": "Unable to retrieve volunteers."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# ADD VOLUNTEER
# --------------------------------------------------

@volunteer_bp.route("/volunteers", methods=["POST"])
def add_volunteer():

    access_error = check_role(MANAGER_ROLES)

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if not isinstance(data, dict):

        return jsonify({
            "success": False,
            "message": "Please provide valid JSON."
        }), 400

    required = [
        "location_id",
        "full_name",
        "phone"
    ]

    missing = [
        field
        for field in required
        if field not in data or data[field] in (None, "")
    ]

    if missing:

        return jsonify({
            "success": False,
            "message": "Missing required fields.",
            "missing_fields": missing
        }), 400

    values, error = validate_volunteer(data)

    if error:

        return jsonify({
            "success": False,
            "message": error
        }), 400

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not location_exists(cursor, values["location_id"]):

                return jsonify({
                    "success": False,
                    "message": "Selected location does not exist."
                }), 404


            user_id, link_error = find_linked_user(
                cursor,
                values["email"]
            )

            if link_error:

                return jsonify({
                    "success": False,
                    "message": link_error
                }), 409


            cursor.execute("""
                INSERT INTO volunteers (
                    user_id,
                    location_id,
                    full_name,
                    email,
                    phone,
                    skills,
                    availability
                )

                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (
                user_id,
                values["location_id"],
                values["full_name"],
                values["email"],
                values["phone"],
                values["skills"],
                values["availability"]
            ))

            new_id = cursor.lastrowid

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Volunteer registered successfully.",
            "volunteer_id": new_id,
            "linked_user_account": user_id is not None
        }), 201

    except pymysql.err.IntegrityError:

        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": (
                "This volunteer may already be linked to another "
                "profile or the submitted details are invalid."
            )
        }), 409

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not add volunteer")

        return jsonify({
            "success": False,
            "message": "Unable to register volunteer."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# UPDATE VOLUNTEER
# --------------------------------------------------

@volunteer_bp.route(
    "/volunteers/<int:volunteer_id>",
    methods=["PUT"]
)
def update_volunteer(volunteer_id):

    access_error = check_role(MANAGER_ROLES)

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not data:

        return jsonify({
            "success": False,
            "message": "Provide volunteer update details."
        }), 400

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    user_id,
                    location_id,
                    full_name,
                    email,
                    phone,
                    skills,
                    availability

                FROM volunteers

                WHERE volunteer_id = %s

                FOR UPDATE
            """, (volunteer_id,))

            existing = cursor.fetchone()

            if not existing:

                return jsonify({
                    "success": False,
                    "message": "Volunteer not found."
                }), 404


            values, error = validate_volunteer(data, existing)

            if error:

                return jsonify({
                    "success": False,
                    "message": error
                }), 400


            if not location_exists(cursor, values["location_id"]):

                return jsonify({
                    "success": False,
                    "message": "Selected location does not exist."
                }), 404


            # Do not move a volunteer while they have active assignments.
            if int(existing["location_id"]) != values["location_id"]:

                cursor.execute("""
                    SELECT COUNT(*) AS active_count
                    FROM volunteer_assignments
                    WHERE volunteer_id = %s
                      AND assignment_status IN ('assigned', 'in_progress')
                """, (volunteer_id,))

                active = cursor.fetchone()

                if active["active_count"] > 0:

                    return jsonify({
                        "success": False,
                        "message": (
                            "This volunteer has active disaster assignments. "
                            "Complete or cancel them before changing the location."
                        )
                    }), 409


            user_id, link_error = find_linked_user(
                cursor,
                values["email"],
                exclude_volunteer_id=volunteer_id
            )

            if link_error:

                return jsonify({
                    "success": False,
                    "message": link_error
                }), 409


            cursor.execute("""
                UPDATE volunteers

                SET
                    user_id = %s,
                    location_id = %s,
                    full_name = %s,
                    email = %s,
                    phone = %s,
                    skills = %s,
                    availability = %s

                WHERE volunteer_id = %s
            """, (
                user_id,
                values["location_id"],
                values["full_name"],
                values["email"],
                values["phone"],
                values["skills"],
                values["availability"],
                volunteer_id
            ))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Volunteer updated successfully.",
            "volunteer_id": volunteer_id,
            "linked_user_account": user_id is not None
        }), 200

    except pymysql.err.IntegrityError:

        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Invalid volunteer details or duplicate account link."
        }), 409

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not update volunteer")

        return jsonify({
            "success": False,
            "message": "Unable to update volunteer."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# DELETE VOLUNTEER
# --------------------------------------------------

@volunteer_bp.route(
    "/volunteers/<int:volunteer_id>",
    methods=["DELETE"]
)
def delete_volunteer(volunteer_id):

    access_error = check_role(MANAGER_ROLES)

    if access_error:
        return access_error

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT volunteer_id
                FROM volunteers
                WHERE volunteer_id = %s
                FOR UPDATE
            """, (volunteer_id,))

            if not cursor.fetchone():

                return jsonify({
                    "success": False,
                    "message": "Volunteer not found."
                }), 404


            cursor.execute("""
                SELECT COUNT(*) AS active_count
                FROM volunteer_assignments
                WHERE volunteer_id = %s
                  AND assignment_status IN ('assigned', 'in_progress')
            """, (volunteer_id,))

            active = cursor.fetchone()

            if active["active_count"] > 0:

                return jsonify({
                    "success": False,
                    "message": (
                        "This volunteer has active assignments. "
                        "Complete or cancel them before deleting the profile."
                    )
                }), 409

            cursor.execute("""
                SELECT document_id
                FROM volunteer_identity_documents
                WHERE volunteer_id = %s
                LIMIT 1
            """, (volunteer_id,))

            if cursor.fetchone():

                return jsonify({
                    "success": False,
                    "message": (
                        "This volunteer has identity-verification records that "
                        "must be retained for the audit trail. Mark the profile "
                        "unavailable instead of deleting it."
                    )
                }), 409


            # Historical assignment rows are protected by the foreign key.
            cursor.execute("""
                DELETE FROM volunteers
                WHERE volunteer_id = %s
            """, (volunteer_id,))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Volunteer deleted successfully.",
            "deleted_volunteer_id": volunteer_id
        }), 200

    except pymysql.err.IntegrityError:

        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": (
                "This volunteer has assignment history and cannot be deleted. "
                "Keep the profile for historical records."
            )
        }), 409

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not delete volunteer")

        return jsonify({
            "success": False,
            "message": "Unable to delete volunteer."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# GET VOLUNTEER ASSIGNMENTS
# --------------------------------------------------

@volunteer_bp.route("/volunteer-assignments", methods=["GET"])
def get_assignments():

    access_error = check_role(READ_ROLES)

    if access_error:
        return access_error

    role = str(
        session.get("role", "")
    ).strip().lower()

    location_param = request.args.get("location_id")

    selected_location_id = None

    if location_param:

        try:
            selected_location_id = int(location_param)

            if selected_location_id <= 0:
                raise ValueError

        except (ValueError, TypeError):

            return jsonify({
                "success": False,
                "message": "Invalid location selection."
            }), 400

    if role in {"coordinator", "ngo"} and selected_location_id is None:

        return jsonify({
            "success": True,
            "count": 0,
            "data": [],
            "requires_location_selection": True
        }), 200

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            if selected_location_id is not None:

                if not location_exists(cursor, selected_location_id):

                    return jsonify({
                        "success": False,
                        "message": "Selected location does not exist."
                    }), 404


            query = """
                SELECT
                    a.assignment_id,
                    a.volunteer_id,
                    v.full_name,
                    v.location_id AS volunteer_location_id,
                    COALESCE(volunteer_location.parent_location_id, v.location_id)
                        AS volunteer_area_id,

                    a.disaster_id,
                    d.disaster_type,
                    d.severity,
                    d.status AS disaster_status,

                    d.location_id AS disaster_location_id,
                    l.location_name,
                    l.district,
                    l.state,

                    a.assigned_role,
                    a.assignment_type,
                    a.shelter_id,
                    sh.shelter_name,
                    a.reporting_shift,
                    a.assignment_status,
                    a.assigned_by,
                    u.full_name AS assigned_by_name,
                    a.assigned_at,
                    a.notes

                FROM volunteer_assignments AS a

                LEFT JOIN shelters AS sh
                    ON sh.shelter_id = a.shelter_id

                INNER JOIN volunteers AS v
                    ON a.volunteer_id = v.volunteer_id

                INNER JOIN disasters AS d
                    ON a.disaster_id = d.disaster_id

                LEFT JOIN locations AS volunteer_location
                    ON v.location_id = volunteer_location.location_id

                LEFT JOIN locations AS l
                    ON d.location_id = l.location_id

                LEFT JOIN users AS u
                    ON a.assigned_by = u.user_id
            """

            parameters = []

            if selected_location_id is not None:

                if role == "ngo":
                    query += """
                        WHERE COALESCE(
                            volunteer_location.parent_location_id,
                            v.location_id
                        ) = %s
                    """
                    parameters.append(selected_location_id)
                else:
                    query += """
                        WHERE (
                            d.location_id = %s
                            OR d.disaster_id IN (
                                SELECT da.disaster_id
                                FROM disaster_areas AS da
                                WHERE da.location_id = %s
                            )
                        )
                    """
                    parameters.extend([
                        selected_location_id,
                        selected_location_id
                    ])


            query += " ORDER BY a.assigned_at DESC"

            cursor.execute(query, tuple(parameters))

            assignments = cursor.fetchall()

            if role == "ngo":
                current_scope = scope.current()
                assignments = [
                    assignment
                    for assignment in assignments
                    if ngo_assignment_within_scope(
                        cursor, assignment, current_scope
                    )
                ]

        assignments = scope.restrict(assignments, "disaster_id")
        current_scope = scope.current()
        if current_scope is not None and role != "ngo":
            assignments = [
                row for row in assignments
                if (row.get("disaster_id"), row.get("disaster_location_id")) in current_scope.pairs
            ]

        for assignment in assignments:
            assignment.pop("volunteer_area_id", None)

        return jsonify({
            "success": True,
            "count": len(assignments),
            "data": assignments,
            "selected_location_id": selected_location_id
        }), 200

    except Exception:

        logging.exception("Could not retrieve volunteer assignments")

        return jsonify({
            "success": False,
            "message": "Unable to retrieve volunteer assignments."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# ASSIGN VOLUNTEER TO A DISASTER
# --------------------------------------------------

@volunteer_bp.route(
    "/volunteer-assignments",
    methods=["POST"]
)
def add_assignment():

    access_error = check_role(MANAGER_ROLES)

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if not isinstance(data, dict):

        return jsonify({
            "success": False,
            "message": "Please provide valid JSON."
        }), 400

    required = [
        "volunteer_id",
        "disaster_id",
        "area_id",
        "assigned_role"
    ]

    missing = [
        field
        for field in required
        if field not in data or data[field] in (None, "")
    ]

    if missing:

        return jsonify({
            "success": False,
            "message": "Missing required fields.",
            "missing_fields": missing
        }), 400

    try:

        volunteer_id = int(data["volunteer_id"])
        disaster_id = int(data["disaster_id"])
        area_id = int(data["area_id"])
        allocation_id = (
            int(data["allocation_id"])
            if data.get("allocation_id") not in (None, "")
            else None
        )

        if (
            volunteer_id <= 0
            or disaster_id <= 0
            or area_id <= 0
            or (allocation_id is not None and allocation_id <= 0)
        ):
            raise ValueError

    except (ValueError, TypeError):

        return jsonify({
            "success": False,
            "message": "Invalid volunteer or disaster ID."
        }), 400

    scope_error = check_ngo_assignment_scope(disaster_id, area_id)
    if scope_error:
        return scope_error


    assigned_role = str(
        data["assigned_role"]
    ).strip()

    if not assigned_role or len(assigned_role) > 100:

        return jsonify({
            "success": False,
            "message": "Assignment role is required and cannot exceed 100 characters."
        }), 400


    notes = data.get("notes")

    if notes is not None and not isinstance(notes, str):

        return jsonify({
            "success": False,
            "message": "Notes must be text."
        }), 400

    notes = notes.strip() if notes else None

    # Optional (Phase 2): make this a shelter occupancy-reporting assignment.
    shelter_id = None
    reporting_shift = None
    if data.get("shelter_id") not in (None, ""):
        try:
            shelter_id = int(data["shelter_id"])
            if shelter_id <= 0:
                raise ValueError
        except (ValueError, TypeError):
            return jsonify({
                "success": False,
                "message": "Invalid shelter."
            }), 400
        reporting_shift = str(
            data.get("reporting_shift") or "any"
        ).strip().lower()
        if reporting_shift not in {
            "morning", "afternoon", "evening", "night", "any"
        }:
            return jsonify({
                "success": False,
                "message": "Choose a valid reporting shift."
            }), 400
        if allocation_id is not None:
            return jsonify({
                "success": False,
                "message": "A transport task cannot also be a shelter reporting assignment."
            }), 400

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            transfer_details = None
            if allocation_id is not None:
                cursor.execute("""
                    SELECT a.allocation_id, a.disaster_id, a.resource_id,
                           a.destination_location_id, a.destination_shelter_id,
                           a.quantity_allocated, a.allocation_status,
                           a.source_stock_moved, r.resource_name, r.unit,
                           r.location_id AS source_location_id,
                           source.parent_location_id AS source_parent_id,
                           destination.location_type AS destination_type,
                           destination.parent_location_id AS destination_parent_id,
                           destination.location_name AS destination_name,
                           source_area.location_name AS source_area_name,
                           destination_area.location_name AS destination_area_name
                    FROM resource_allocations AS a
                    INNER JOIN resources AS r ON r.resource_id = a.resource_id
                    INNER JOIN locations AS source ON source.location_id = r.location_id
                    INNER JOIN locations AS source_area
                        ON source_area.location_id = COALESCE(
                            source.parent_location_id, source.location_id
                        )
                    INNER JOIN locations AS destination
                        ON destination.location_id = a.destination_location_id
                    INNER JOIN locations AS destination_area
                        ON destination_area.location_id = COALESCE(
                            destination.parent_location_id, destination.location_id
                        )
                    WHERE a.allocation_id = %s
                    FOR UPDATE
                """, (allocation_id,))
                transfer = cursor.fetchone()
                if not transfer:
                    return jsonify({
                        "success": False,
                        "message": "Transfer allocation not found.",
                    }), 404
                source_area_id = transfer["source_parent_id"] or transfer["source_location_id"]
                destination_area_id = (
                    transfer["destination_parent_id"]
                    or transfer["destination_location_id"]
                )
                cursor.execute("""
                    SELECT location_id
                    FROM disaster_areas
                    WHERE disaster_id = %s
                """, (disaster_id,))
                area_ids = {row["location_id"] for row in cursor.fetchall()}
                current_scope = scope.current()
                if (
                    transfer["disaster_id"] != disaster_id
                    or transfer["allocation_status"] != "approved"
                    or transfer["source_stock_moved"]
                    or transfer["destination_shelter_id"] is not None
                    or not is_known_type(transfer["destination_type"])
                    or category_of(transfer["destination_type"]) != "geographical"
                    or source_area_id == destination_area_id
                    or area_id != destination_area_id
                    or source_area_id not in area_ids
                    or destination_area_id not in area_ids
                ):
                    return jsonify({
                        "success": False,
                        "message": "A transport task can only be assigned to an approved area-to-area transfer.",
                    }), 409
                if current_scope is not None and (
                    (disaster_id, source_area_id) not in current_scope.pairs
                    or (disaster_id, destination_area_id) not in current_scope.pairs
                ):
                    return jsonify({
                        "success": False,
                        "message": "You do not have access to both transfer areas.",
                    }), 403
                marker = f"[ReliefSync allocation:A{allocation_id}]"
                cursor.execute("""
                    SELECT assignment_id
                    FROM volunteer_assignments
                    WHERE disaster_id = %s
                      AND LOCATE(%s, COALESCE(notes, '')) > 0
                      AND assignment_status IN ('assigned', 'in_progress')
                    LIMIT 1
                """, (disaster_id, marker))
                if cursor.fetchone():
                    return jsonify({
                        "success": False,
                        "message": "This transfer already has an active transport task.",
                    }), 409
                transfer_details = {
                    "marker": marker,
                    "source_area_id": source_area_id,
                    "destination_area_id": destination_area_id,
                    "source_area_name": transfer["source_area_name"],
                    "destination_area_name": transfer["destination_area_name"],
                    "resource_name": transfer["resource_name"],
                    "quantity": transfer["quantity_allocated"],
                    "unit": transfer["unit"],
                }

            # Lock volunteer to prevent simultaneous assignment.
            cursor.execute("""
                SELECT
                    volunteer_id,
                    location_id,
                    availability,
                    verification_status
                FROM volunteers
                WHERE volunteer_id = %s
                FOR UPDATE
            """, (volunteer_id,))

            volunteer = cursor.fetchone()

            if not volunteer:

                return jsonify({
                    "success": False,
                    "message": "Volunteer not found."
                }), 404

            if volunteer["verification_status"] != "Approved":

                return jsonify({
                    "success": False,
                    "message": "Only volunteers with approved identity verification can be assigned."
                }), 409


            if volunteer["location_id"] is None:

                return jsonify({
                    "success": False,
                    "message": (
                        "This volunteer has no registered location. "
                        "Assign a location before creating a disaster assignment."
                    )
                }), 400


            if volunteer["availability"] != "available":

                return jsonify({
                    "success": False,
                    "message": "Volunteer is not currently available."
                }), 409


            # Get disaster location and status.
            cursor.execute("""
                SELECT
                    disaster_id,
                    location_id,
                    disaster_type,
                    status
                FROM disasters
                WHERE disaster_id = %s
            """, (disaster_id,))

            disaster = cursor.fetchone()

            if not disaster:

                return jsonify({
                    "success": False,
                    "message": "Disaster not found."
                }), 404


            if disaster["status"] in {"resolved", "closed"}:

                return jsonify({
                    "success": False,
                    "message": (
                        "Volunteers cannot be assigned to a "
                        "resolved or closed disaster."
                    )
                }), 400


            # The selected affected area must belong to the selected disaster.
            cursor.execute("""
                SELECT 1
                FROM disaster_areas
                WHERE disaster_id = %s AND location_id = %s
                LIMIT 1
            """, (disaster_id, area_id))

            if not cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "The selected affected area is not linked to this disaster."
                }), 400

            # The volunteer must be based in the exact selected area, or in
            # an operational site whose parent_location_id is that area.
            cursor.execute("""
                SELECT 1
                FROM locations AS volunteer_location
                WHERE volunteer_location.location_id = %s
                  AND COALESCE(
                        volunteer_location.parent_location_id,
                        volunteer_location.location_id
                      ) = %s
                LIMIT 1
            """, (volunteer["location_id"], area_id))

            if not cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": (
                        "The selected volunteer is not registered in the "
                        "chosen affected area or one of its operational sites."
                    )
                }), 400


            # Prevent duplicate active assignment records.
            cursor.execute("""
                SELECT assignment_id
                FROM volunteer_assignments
                WHERE volunteer_id = %s
                  AND assignment_status IN ('assigned', 'in_progress')
                LIMIT 1
            """, (volunteer_id,))

            if cursor.fetchone():

                return jsonify({
                    "success": False,
                    "message": "This volunteer already has an active assignment for this disaster."
                }), 409

            if shelter_id is not None:
                # The shelter must sit in the chosen affected area, be open,
                # and the coordinator must hold this exact disaster + area.
                current_scope = scope.current()
                if (
                    current_scope is not None
                    and (disaster_id, area_id) not in current_scope.pairs
                ):
                    connection.rollback()
                    return jsonify({
                        "success": False,
                        "message": "You do not have access to that disaster and affected area."
                    }), 403

                cursor.execute("""
                    SELECT s.shelter_id, s.status
                    FROM shelters AS s
                    INNER JOIN locations AS l
                        ON l.location_id = s.location_id
                    WHERE s.shelter_id = %s
                      AND COALESCE(l.parent_location_id, l.location_id) = %s
                    FOR UPDATE
                """, (shelter_id, area_id))
                chosen_shelter = cursor.fetchone()
                if not chosen_shelter:
                    connection.rollback()
                    return jsonify({
                        "success": False,
                        "message": "That shelter does not belong to the selected affected area."
                    }), 400
                if chosen_shelter["status"] == "temporarily_closed":
                    connection.rollback()
                    return jsonify({
                        "success": False,
                        "message": "Volunteers cannot be assigned to a temporarily closed shelter."
                    }), 409

                # One active reporting responsibility per shelter and shift.
                cursor.execute("""
                    SELECT assignment_id
                    FROM volunteer_assignments
                    WHERE shelter_id = %s
                      AND assignment_status IN ('assigned', 'in_progress')
                      AND (
                          reporting_shift = %s
                          OR reporting_shift = 'any'
                          OR %s = 'any'
                      )
                    LIMIT 1
                """, (shelter_id, reporting_shift, reporting_shift))
                if cursor.fetchone():
                    connection.rollback()
                    return jsonify({
                        "success": False,
                        "message": "Another volunteer already has this shelter's reporting responsibility for that shift."
                    }), 409

            if transfer_details:
                delivery_instructions = data.get("delivery_instructions")
                if (
                    delivery_instructions is not None
                    and not isinstance(delivery_instructions, str)
                ):
                    return jsonify({
                        "success": False,
                        "message": "Delivery instructions must be text.",
                    }), 400
                instructions = (
                    delivery_instructions.strip()
                    if delivery_instructions
                    else "Follow the coordinator's delivery instructions."
                )
                notes = (
                    f"{transfer_details['marker']}\n"
                    f"Disaster ID: {disaster_id}\n"
                    f"Resource: {transfer_details['resource_name']} "
                    f"{transfer_details['quantity']} {transfer_details['unit']}\n"
                    f"Source area: {transfer_details['source_area_name']}\n"
                    f"Destination area: {transfer_details['destination_area_name']}\n"
                    f"Delivery instructions: {instructions}"
                )
                assigned_role = "Resource transfer driver"
                if len(notes) > 2000:
                    return jsonify({
                        "success": False,
                        "message": "Delivery instructions are too long.",
                    }), 400

            cursor.execute("""
                INSERT INTO volunteer_assignments (
                    volunteer_id,
                    disaster_id,
                    area_id,
                    shelter_id,
                    assignment_type,
                    reporting_shift,
                    assigned_role,
                    assignment_status,
                    assigned_by,
                    notes
                )

                VALUES (%s, %s, %s, %s, %s, %s, %s, 'assigned', %s, %s)
            """, (
                volunteer_id,
                disaster_id,
                area_id,
                shelter_id,
                "shelter_reporting" if shelter_id is not None else "general",
                reporting_shift,
                assigned_role,
                session.get("user_id"),
                notes
            ))

            new_id = cursor.lastrowid

            cursor.execute("""
                UPDATE volunteers
                SET availability = 'assigned'
                WHERE volunteer_id = %s
            """, (volunteer_id,))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Volunteer assigned successfully.",
            "assignment_id": new_id,
            "assignment_status": "assigned"
        }), 201

    except pymysql.err.IntegrityError:

        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Invalid volunteer or disaster assignment details."
        }), 409

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not assign volunteer")

        return jsonify({
            "success": False,
            "message": "Unable to create volunteer assignment."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# UPDATE ASSIGNMENT STATUS
# --------------------------------------------------

@volunteer_bp.route(
    "/volunteer-assignments/<int:assignment_id>",
    methods=["PUT"]
)
def update_assignment(assignment_id):

    access_error = check_role(MANAGER_ROLES)

    if access_error:
        return access_error

    role = str(session.get("role", "")).strip().lower()

    data = request.get_json(silent=True)

    if not isinstance(data, dict):

        return jsonify({
            "success": False,
            "message": "Provide valid update data."
        }), 400

    new_status = data.get("assignment_status")

    allowed_statuses = {
        "assigned",
        "in_progress",
        "completed",
        "cancelled"
    }

    if new_status not in allowed_statuses:

        return jsonify({
            "success": False,
            "message": "Invalid assignment status."
        }), 400

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            if role == "ngo":
                cursor.execute("""
                    SELECT
                        a.disaster_id,
                        a.notes,
                        COALESCE(volunteer_location.parent_location_id, v.location_id)
                            AS volunteer_area_id
                    FROM volunteer_assignments AS a
                    INNER JOIN volunteers AS v
                        ON v.volunteer_id = a.volunteer_id
                    LEFT JOIN locations AS volunteer_location
                        ON volunteer_location.location_id = v.location_id
                    WHERE a.assignment_id = %s
                """, (assignment_id,))
            else:
                cursor.execute("""
                    SELECT disaster_id, notes
                    FROM volunteer_assignments
                    WHERE assignment_id = %s
                """, (assignment_id,))
            reference = cursor.fetchone()
            if reference:
                if role == "ngo":
                    scope_error = check_ngo_assignment_scope(
                        reference["disaster_id"],
                        reference["volunteer_area_id"],
                    )
                    if scope_error:
                        return scope_error

                marker = re.search(
                    r"\[ReliefSync allocation:A(\d+)\]",
                    reference.get("notes") or "",
                )
                if marker:
                    linked_allocation, scope_error = validate_transfer_assignment_scope(
                        cursor,
                        int(marker.group(1)),
                        reference["disaster_id"],
                    )
                    if scope_error:
                        status = 403 if "access" in scope_error.lower() else 409
                        return jsonify({
                            "success": False,
                            "message": scope_error,
                        }), status
                    if (
                        new_status == "completed"
                        and linked_allocation["allocation_status"] != "dispatched"
                    ):
                        return jsonify({
                            "success": False,
                            "message": "A transfer task can only be completed after dispatch.",
                        }), 409

            cursor.execute("""
                SELECT
                    assignment_id,
                    volunteer_id,
                    assignment_status

                FROM volunteer_assignments

                WHERE assignment_id = %s

                FOR UPDATE
            """, (assignment_id,))

            assignment = cursor.fetchone()

            if not assignment:

                return jsonify({
                    "success": False,
                    "message": "Assignment not found."
                }), 404


            old_status = assignment["assignment_status"]

            allowed_next = ASSIGNMENT_TRANSITIONS[old_status]

            if (
                new_status != old_status
                and new_status not in allowed_next
            ):

                return jsonify({
                    "success": False,
                    "message": (
                        f"Cannot change assignment from "
                        f"{old_status} to {new_status}."
                    )
                }), 400


            cursor.execute("""
                UPDATE volunteer_assignments
                SET assignment_status = %s
                WHERE assignment_id = %s
            """, (new_status, assignment_id))


            # Release volunteer when no active assignments remain.
            if new_status in {"completed", "cancelled"}:

                cursor.execute("""
                    SELECT COUNT(*) AS active_count
                    FROM volunteer_assignments
                    WHERE volunteer_id = %s
                      AND assignment_id != %s
                      AND assignment_status IN ('assigned', 'in_progress')
                """, (
                    assignment["volunteer_id"],
                    assignment_id
                ))

                active = cursor.fetchone()

                if active["active_count"] == 0:

                    cursor.execute("""
                        UPDATE volunteers
                        SET availability = 'available'
                        WHERE volunteer_id = %s
                    """, (assignment["volunteer_id"],))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Assignment status updated successfully.",
            "assignment_id": assignment_id,
            "assignment_status": new_status
        }), 200

    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not update assignment")

        return jsonify({
            "success": False,
            "message": "Unable to update assignment."
        }), 500

    finally:

        if connection:
            connection.close()