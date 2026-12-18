import logging
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, session

from config.db import get_db_connection
import scope
from location_types import (
    GEOGRAPHICAL_TYPES,
    OPERATIONAL_TYPES,
    category_of,
    is_known_type
)


location_bp = Blueprint("locations", __name__)


# --------------------------------------------------
# HELPER: CHECK USER PERMISSION
# --------------------------------------------------

def has_location_permission():
    return (
        "user_id" in session
        and str(session.get("role", "")).lower()
        in {"admin", "coordinator", "ngo"}
    )


# --------------------------------------------------
# HELPER: VALIDATE LOCATION DATA
# --------------------------------------------------

def validate_location_data(data):

    if not isinstance(data, dict):
        return None, "Please provide valid location details."

    location_name = str(
        data.get("location_name") or ""
    ).strip()

    location_type = str(
        data.get("location_type") or ""
    ).strip()

    district = str(
        data.get("district") or ""
    ).strip()

    state = str(
        data.get("state") or ""
    ).strip()

    country = str(
        data.get("country") or ""
    ).strip()

    pincode = str(
        data.get("pincode") or ""
    ).strip()

    required_fields = {
        "Location name": location_name,
        "Location type": location_type,
        "District": district,
        "State": state,
        "Country": country
    }

    for field, value in required_fields.items():
        if not value:
            return None, f"{field} is required."

    # Match the database column lengths.
    if len(location_name) > 100:
        return None, "Location name must not exceed 100 characters."

    if len(location_type) > 30:
        return None, "Location type must not exceed 30 characters."

    if not is_known_type(location_type):
        return None, (
            "Select a valid location type: "
            + ", ".join(GEOGRAPHICAL_TYPES + OPERATIONAL_TYPES) + "."
        )

    category = category_of(location_type)

    # Operational locations must belong to an affected geographical area.
    parent_location_id = None

    if category == "operational":

        try:
            parent_location_id = int(data.get("parent_location_id"))

            if parent_location_id <= 0:
                raise ValueError

        except (ValueError, TypeError):
            return None, "Select the affected area this location belongs to."

    # Geographical areas can be linked to the disasters that affected them.
    # None = the request did not mention disasters (leave links unchanged).
    disaster_ids = None

    if category == "geographical" and "disaster_ids" in data:

        raw_ids = data.get("disaster_ids")

        if not isinstance(raw_ids, list):
            return None, "Disaster selection must be a list."

        try:
            disaster_ids = sorted({int(value) for value in raw_ids})

        except (ValueError, TypeError):
            return None, "Select valid disasters."

        if any(value <= 0 for value in disaster_ids):
            return None, "Select valid disasters."

    if len(district) > 100:
        return None, "District must not exceed 100 characters."

    if len(state) > 100:
        return None, "State must not exceed 100 characters."

    if len(country) > 100:
        return None, "Country must not exceed 100 characters."

    if len(pincode) > 10:
        return None, "Pincode must not exceed 10 characters."

    try:
        latitude = data.get("latitude")
        longitude = data.get("longitude")

        if latitude in (None, ""):
            latitude = None
        else:
            latitude = Decimal(str(latitude))

            if not latitude.is_finite():
                raise InvalidOperation

            if not Decimal("-90") <= latitude <= Decimal("90"):
                return None, "Latitude must be between -90 and 90."

        if longitude in (None, ""):
            longitude = None
        else:
            longitude = Decimal(str(longitude))

            if not longitude.is_finite():
                raise InvalidOperation

            if not Decimal("-180") <= longitude <= Decimal("180"):
                return None, "Longitude must be between -180 and 180."

    except (InvalidOperation, ValueError, TypeError):
        return None, "Enter valid latitude and longitude values."

    # Coordinates must be supplied together.
    if (latitude is None) != (longitude is None):
        return None, "Enter both latitude and longitude, or leave both empty."

    return {
        "location_name": location_name,
        "location_type": location_type,
        "district": district,
        "state": state,
        "country": country,
        "latitude": latitude,
        "longitude": longitude,
        "pincode": pincode or None,
        "category": category,
        "parent_location_id": parent_location_id,
        "disaster_ids": disaster_ids
    }, None


# --------------------------------------------------
# HELPER: CHECK DUPLICATE LOCATION
# --------------------------------------------------

def location_exists(cursor, location, exclude_id=None):

    query = """
        SELECT location_id
        FROM locations
        WHERE LOWER(location_name) = LOWER(%s)
          AND LOWER(district) = LOWER(%s)
          AND LOWER(state) = LOWER(%s)
    """

    values = [
        location["location_name"],
        location["district"],
        location["state"]
    ]

    if exclude_id is not None:
        query += " AND location_id != %s"
        values.append(exclude_id)

    query += " LIMIT 1"

    cursor.execute(query, values)

    return cursor.fetchone() is not None


# --------------------------------------------------
# HELPER: CHECK PARENT AREA AND DISASTERS
# --------------------------------------------------
# Returns (error_message, status_code) or (None, None).

def check_relations(cursor, location, location_id=None):

    if location["category"] == "operational":

        parent_id = location["parent_location_id"]

        if location_id is not None and parent_id == location_id:
            return "A location cannot belong to itself.", 400

        cursor.execute(
            "SELECT location_type FROM locations WHERE location_id = %s",
            (parent_id,)
        )

        parent = cursor.fetchone()

        if not parent:
            return "The selected affected area does not exist.", 404

        if category_of(parent["location_type"]) != "geographical":
            return (
                "An operational location must belong to an affected "
                "geographical area, not to another operational site."
            ), 400

    elif location["disaster_ids"]:

        placeholders = ", ".join(["%s"] * len(location["disaster_ids"]))

        cursor.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM disasters
            WHERE disaster_id IN ({placeholders})
            """,
            tuple(location["disaster_ids"])
        )

        if cursor.fetchone()["total"] != len(location["disaster_ids"]):
            return "One or more selected disasters do not exist.", 404

    return None, None


# --------------------------------------------------
# HELPER: SAVE DISASTER LINKS OF AN AFFECTED AREA
# --------------------------------------------------
# A disaster's own location (disasters.location_id) is always kept linked.

def sync_disaster_links(cursor, location_id, disaster_ids):

    cursor.execute(
        "SELECT disaster_id FROM disasters WHERE location_id = %s",
        (location_id,)
    )

    wanted = set(disaster_ids or [])
    wanted.update(row["disaster_id"] for row in cursor.fetchall())

    cursor.execute(
        "SELECT disaster_id FROM disaster_areas WHERE location_id = %s",
        (location_id,)
    )

    existing = {row["disaster_id"] for row in cursor.fetchall()}

    for disaster_id in existing - wanted:
        cursor.execute(
            """
            DELETE FROM disaster_areas
            WHERE location_id = %s AND disaster_id = %s
            """,
            (location_id, disaster_id)
        )

    for disaster_id in wanted - existing:
        cursor.execute(
            """
            INSERT INTO disaster_areas (disaster_id, location_id)
            VALUES (%s, %s)
            """,
            (disaster_id, location_id)
        )


# --------------------------------------------------
# GET: VIEW ALL LOCATIONS
# --------------------------------------------------

@location_bp.route("/locations", methods=["GET"])
def get_locations():

    # Optional filters used by the disaster-first workflow:
    #   ?disaster_id=4  -> only the affected areas of that disaster
    #   ?parent_id=21   -> only the operational locations of that area
    # Without a filter every location is returned (used by other modules).

    filters = []
    values = []

    for argument in ("disaster_id", "parent_id"):

        if argument in request.args:

            number = request.args.get(argument, type=int)

            if number is None or number <= 0:
                return jsonify({
                    "success": False,
                    "message": f"Invalid {argument}."
                }), 400

            if argument == "disaster_id":
                filters.append(
                    """
                    l.location_id IN (
                        SELECT location_id FROM disaster_areas
                        WHERE disaster_id = %s
                    )
                    """
                )
            else:
                filters.append("l.parent_location_id = %s")

            values.append(number)

    where_clause = (
        "WHERE " + " AND ".join(filters) if filters else ""
    )

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute(f"""
                SELECT
                    l.location_id,
                    l.location_name,
                    l.location_type,
                    l.district,
                    l.state,
                    l.country,
                    l.latitude,
                    l.longitude,
                    l.pincode,
                    l.created_at,
                    l.parent_location_id,
                    p.location_name AS parent_location_name,

                    (SELECT COUNT(*) FROM locations c
                      WHERE c.parent_location_id = l.location_id
                    ) AS operational_count,

                    (SELECT COUNT(*) FROM shelters s
                      WHERE s.location_id = l.location_id
                    ) AS shelter_count,

                    (SELECT COALESCE(SUM(s.capacity), 0) FROM shelters s
                      WHERE s.location_id = l.location_id
                    ) AS shelter_capacity,

                    (SELECT COALESCE(SUM(s.occupied_count), 0) FROM shelters s
                      WHERE s.location_id = l.location_id
                    ) AS shelter_occupied,

                    (SELECT COUNT(*) FROM volunteers v
                      WHERE v.location_id = l.location_id
                    ) AS volunteer_count,

                    (SELECT COUNT(*) FROM resources r
                      WHERE r.location_id = l.location_id
                    ) AS resource_count

                FROM locations l

                LEFT JOIN locations p
                    ON p.location_id = l.parent_location_id

                {where_clause}

                ORDER BY l.location_name ASC
            """, values)

            locations = cursor.fetchall()

            # Which disasters affected which area.
            cursor.execute("""
                SELECT disaster_id, location_id FROM disaster_areas
            """)

            disasters_by_area = {}

            for link in cursor.fetchall():
                disasters_by_area.setdefault(
                    link["location_id"], []
                ).append(link["disaster_id"])

        for location in locations:

            category = category_of(location["location_type"])

            location["location_category"] = category

            # An operational location inherits the disasters of its area.
            area_id = (
                location["location_id"]
                if category == "geographical"
                else location["parent_location_id"]
            )

            location["disaster_ids"] = sorted(
                disasters_by_area.get(area_id, [])
            )

            for key in (
                "shelter_capacity",
                "shelter_occupied"
            ):
                location[key] = int(location[key] or 0)

        locations = scope.restrict(locations, "location_id")

        return jsonify({
            "success": True,
            "count": len(locations),
            "data": locations
        }), 200

    except Exception:
        logging.exception("Could not retrieve locations")

        return jsonify({
            "success": False,
            "message": "Unable to retrieve locations."
        }), 500

    finally:
        if connection:
            connection.close()


# --------------------------------------------------
# POST: ADD NEW LOCATION
# --------------------------------------------------

@location_bp.route("/locations", methods=["POST"])
def add_location():

    if not has_location_permission():
        return jsonify({
            "success": False,
            "message": "You do not have permission to add locations."
        }), 403

    data = request.get_json(silent=True)

    location, error = validate_location_data(data)

    if error:
        return jsonify({
            "success": False,
            "message": error
        }), 400

    if (
        str(session.get("role", "")).lower() == "ngo"
        and location["category"] != "operational"
    ):
        return jsonify({
            "success": False,
            "message": "NGOs can add operational locations only."
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if location_exists(cursor, location):
                return jsonify({
                    "success": False,
                    "message": "This location already exists."
                }), 409

            relation_error, relation_status = check_relations(
                cursor, location
            )

            if relation_error:
                return jsonify({
                    "success": False,
                    "message": relation_error
                }), relation_status

            cursor.execute("""
                INSERT INTO locations (
                    location_name,
                    location_type,
                    district,
                    state,
                    country,
                    latitude,
                    longitude,
                    pincode,
                    parent_location_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                location["location_name"],
                location["location_type"],
                location["district"],
                location["state"],
                location["country"],
                location["latitude"],
                location["longitude"],
                location["pincode"],
                location["parent_location_id"]
            ))

            new_location_id = cursor.lastrowid

            if location["category"] == "geographical":
                sync_disaster_links(
                    cursor, new_location_id, location["disaster_ids"]
                )

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Location added successfully.",
            "data": {
                "location_id": new_location_id,
                **location
            }
        }), 201

    except Exception:
        if connection:
            connection.rollback()

        logging.exception("Could not add location")

        return jsonify({
            "success": False,
            "message": "Unable to add location."
        }), 500

    finally:
        if connection:
            connection.close()


# --------------------------------------------------
# PUT: UPDATE EXISTING LOCATION
# --------------------------------------------------

@location_bp.route(
    "/locations/<int:location_id>",
    methods=["PUT"]
)
def update_location(location_id):

    if not has_location_permission():
        return jsonify({
            "success": False,
            "message": "You do not have permission to edit locations."
        }), 403

    data = request.get_json(silent=True)

    location, error = validate_location_data(data)

    if error:
        return jsonify({
            "success": False,
            "message": error
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT location_id, location_type
                FROM locations
                WHERE location_id = %s
                FOR UPDATE
            """, (location_id,))

            existing_location = cursor.fetchone()

            if not existing_location:
                return jsonify({
                    "success": False,
                    "message": "Location not found."
                }), 404

            if str(session.get("role", "")).lower() == "ngo" and (
                category_of(existing_location["location_type"]) != "operational"
                or location["category"] != "operational"
            ):
                return jsonify({
                    "success": False,
                    "message": "NGOs can edit operational locations only."
                }), 403

            relation_error, relation_status = check_relations(
                cursor, location, location_id
            )

            if relation_error:
                return jsonify({
                    "success": False,
                    "message": relation_error
                }), relation_status

            # An affected area that is already in use cannot be turned
            # into an operational site.
            if (
                location["category"] == "operational"
                and category_of(existing_location["location_type"])
                == "geographical"
            ):
                cursor.execute("""
                    SELECT
                      (SELECT COUNT(*) FROM locations
                        WHERE parent_location_id = %s)
                      + (SELECT COUNT(*) FROM disasters
                        WHERE location_id = %s)
                      + (SELECT COUNT(*) FROM disaster_areas
                        WHERE location_id = %s) AS total
                """, (location_id, location_id, location_id))

                if cursor.fetchone()["total"] > 0:
                    return jsonify({
                        "success": False,
                        "message": (
                            "This affected area has operational locations "
                            "or disasters linked to it, so it cannot be "
                            "changed to an operational type."
                        )
                    }), 409

            if location_exists(
                cursor,
                location,
                exclude_id=location_id
            ):
                return jsonify({
                    "success": False,
                    "message": "Another location with these details already exists."
                }), 409

            cursor.execute("""
                UPDATE locations
                SET
                    location_name = %s,
                    location_type = %s,
                    district = %s,
                    state = %s,
                    country = %s,
                    latitude = %s,
                    longitude = %s,
                    pincode = %s,
                    parent_location_id = %s
                WHERE location_id = %s
            """, (
                location["location_name"],
                location["location_type"],
                location["district"],
                location["state"],
                location["country"],
                location["latitude"],
                location["longitude"],
                location["pincode"],
                location["parent_location_id"],
                location_id
            ))

            if location["category"] == "geographical":

                # Only change disaster links when the form sent them.
                if location["disaster_ids"] is not None:
                    sync_disaster_links(
                        cursor, location_id, location["disaster_ids"]
                    )

            else:
                cursor.execute(
                    "DELETE FROM disaster_areas WHERE location_id = %s",
                    (location_id,)
                )

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Location updated successfully.",
            "data": {
                "location_id": location_id,
                **location
            }
        }), 200

    except Exception:
        if connection:
            connection.rollback()

        logging.exception("Could not update location")

        return jsonify({
            "success": False,
            "message": "Unable to update location."
        }), 500

    finally:
        if connection:
            connection.close()


# --------------------------------------------------
# DELETE: DELETE LOCATION
# --------------------------------------------------

@location_bp.route(
    "/locations/<int:location_id>",
    methods=["DELETE"]
)
def delete_location(location_id):

    if not has_location_permission():
        return jsonify({
            "success": False,
            "message": "You do not have permission to delete locations."
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT location_id, location_name, location_type
                FROM locations
                WHERE location_id = %s
                FOR UPDATE
            """, (location_id,))

            location = cursor.fetchone()

            if not location:
                return jsonify({
                    "success": False,
                    "message": "Location not found."
                }), 404

            if (
                str(session.get("role", "")).lower() == "ngo"
                and category_of(location["location_type"]) != "operational"
            ):
                return jsonify({
                    "success": False,
                    "message": "NGOs can delete operational locations only."
                }), 403

            # Do not delete locations already used by other modules.
            linked_tables = [
                ("disasters", "location_id"),
                ("shelters", "location_id"),
                ("resources", "location_id"),
                ("volunteers", "location_id"),
                ("donations", "location_id"),
                ("risk_predictions", "location_id"),
                ("donation_distributions", "location_id")
            ]

            linked_records = []

            for table_name, column_name in linked_tables:

                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS total
                    FROM {table_name}
                    WHERE {column_name} = %s
                    """,
                    (location_id,)
                )

                result = cursor.fetchone()

                if result["total"] > 0:
                    linked_records.append(table_name)

            cursor.execute("""
                SELECT COUNT(*) AS total
                FROM locations
                WHERE parent_location_id = %s
            """, (location_id,))

            if cursor.fetchone()["total"] > 0:
                linked_records.append("operational_locations")

            if linked_records:
                return jsonify({
                    "success": False,
                    "message": (
                        "This location is already connected to other "
                        "modules and cannot be deleted."
                    ),
                    "linked_modules": linked_records
                }), 409

            # Remove the area's disaster links first.
            cursor.execute(
                "DELETE FROM disaster_areas WHERE location_id = %s",
                (location_id,)
            )

            cursor.execute("""
                DELETE FROM locations
                WHERE location_id = %s
            """, (location_id,))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Location deleted successfully.",
            "deleted_location_id": location_id
        }), 200

    except Exception:
        if connection:
            connection.rollback()

        logging.exception("Could not delete location")

        return jsonify({
            "success": False,
            "message": "Unable to delete location."
        }), 500

    finally:
        if connection:
            connection.close()