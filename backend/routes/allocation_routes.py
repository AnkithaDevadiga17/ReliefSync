import logging
import math
import re
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, session

from config.db import (
    get_db_connection,
    is_retryable_transaction_error,
    use_read_committed_transaction,
)
from routes.analytics_routes import (
    NORMS,
    load_latest_impact,
    load_shelters_by_area,
    norm_matches,
    required_quantity,
)
import scope
from location_types import category_of, is_known_type


allocation_bp = Blueprint("allocations", __name__)

OPERATOR_ROLES = {"admin", "coordinator", "ngo"}

ALLOCATION_STATUSES = {
    "pending",
    "approved",
    "dispatched",
    "delivered",
    "cancelled"
}

# Operational sites that can receive supplies.
DESTINATION_TYPES = {
    "relief camp site",
    "shelter",
    "distribution point"
}

ALLOWED_TRANSITIONS = {
    "pending": ["approved", "cancelled"],
    "approved": ["dispatched", "cancelled"],
    "dispatched": ["delivered", "cancelled"],
    "delivered": [],
    "cancelled": []
}

ACTIVE_STATUSES = ("pending", "approved", "dispatched")
TRANSFER_META = re.compile(
    r"\[ReliefSync transfer key=(\w+) days=(\d+) household=(\d+) coverage=(\d+(?:\.\d+)?)\]"
)


class TransferValidationError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


# --------------------------------------------------
# CHECK ACCESS
# --------------------------------------------------

def check_allocation_access():

    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    role = str(
        session.get("role", "")
    ).strip().lower()

    if role not in OPERATOR_ROLES:
        return jsonify({
            "success": False,
            "message": "You do not have permission to manage resource allocations."
        }), 403

    return None


# --------------------------------------------------
# HELPERS: DISASTER AREAS AND DESTINATION
# --------------------------------------------------

def get_disaster_area_ids(cursor, disaster_id):

    cursor.execute("""
        SELECT location_id
        FROM disaster_areas
        WHERE disaster_id = %s
    """, (disaster_id,))

    return {row["location_id"] for row in cursor.fetchall()}


def _decimal(value):
    try:
        result = Decimal(str(value or 0))
        return result if result.is_finite() else Decimal("0")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _area_location(cursor, location_id):
    cursor.execute("""
        SELECT location_id, location_type, parent_location_id
        FROM locations
        WHERE location_id = %s
    """, (location_id,))
    location = cursor.fetchone()
    if not location:
        return None
    if not is_known_type(location["location_type"]):
        return None
    if category_of(location["location_type"]) == "geographical":
        return location["location_id"]
    if category_of(location["location_type"]) == "operational":
        parent_id = location["parent_location_id"]
        if parent_id is None:
            return None
        cursor.execute("""
            SELECT location_id, location_type
            FROM locations
            WHERE location_id = %s
        """, (parent_id,))
        parent = cursor.fetchone()
        if (
            parent
            and is_known_type(parent["location_type"])
            and category_of(parent["location_type"]) == "geographical"
        ):
            return parent["location_id"]
    return None


def _require_disaster_area_pair(cursor, disaster_id, source_area_id, destination_area_id):
    area_ids = get_disaster_area_ids(cursor, disaster_id)
    if source_area_id not in area_ids or destination_area_id not in area_ids:
        raise TransferValidationError(
            "Both transfer areas must be affected areas of the selected disaster.",
            400,
        )
    if (
        _area_location(cursor, source_area_id) != source_area_id
        or _area_location(cursor, destination_area_id) != destination_area_id
    ):
        raise TransferValidationError(
            "Transfer endpoints must be geographical affected areas.",
            400,
        )
    current_scope = scope.current()
    if current_scope is not None and (
        (disaster_id, source_area_id) not in current_scope.pairs
        or (disaster_id, destination_area_id) not in current_scope.pairs
    ):
        raise TransferValidationError(
            "You do not have access to both transfer areas.",
            403,
        )
    if source_area_id == destination_area_id:
        raise TransferValidationError(
            "Source and destination must be different affected areas.",
            400,
        )


def _ensure_disaster_open(cursor, disaster_id):
    cursor.execute("""
        SELECT status
        FROM disasters
        WHERE disaster_id = %s
    """, (disaster_id,))
    disaster = cursor.fetchone()
    if not disaster:
        raise TransferValidationError("Disaster not found.", 404)
    if str(disaster["status"] or "").strip().lower() in {"resolved", "closed"}:
        raise TransferValidationError(
            "Transfers cannot be created or approved for a resolved or closed disaster.",
            409,
        )


def _lock_area_rows(cursor, area_ids):
    for area_id in sorted(set(area_ids)):
        cursor.execute("""
            SELECT location_id
            FROM locations
            WHERE location_id = %s
            FOR UPDATE
        """, (area_id,))
        if not cursor.fetchone():
            raise TransferValidationError("A transfer area no longer exists.", 409)


def _lock_area_inventory(cursor, area_ids):
    area_ids = sorted(set(area_ids))
    placeholders = ", ".join(["%s"] * len(area_ids))
    cursor.execute(f"""
        SELECT r.resource_id
        FROM resources AS r
        INNER JOIN locations AS l ON l.location_id = r.location_id
        WHERE COALESCE(l.parent_location_id, l.location_id)
              IN ({placeholders})
        ORDER BY r.resource_id
        FOR UPDATE
    """, tuple(area_ids))
    cursor.fetchall()


def _transfer_norm(resource):
    matches = [
        norm for norm in NORMS
        if norm_matches(norm, resource)
    ]
    if len(matches) != 1:
        return None
    norm = matches[0]
    if str(resource["unit"] or "").strip().lower() not in norm["units"]:
        return None
    return norm


def _estimated_area_demand(cursor, disaster_id, area_id, norm, parameters):
    shelters_by_area, _, _ = load_shelters_by_area(cursor, {area_id})
    shelters = shelters_by_area.get(area_id, [])
    occupied_shelters = [
        shelter for shelter in shelters
        if shelter["occupied_population"] > 0
    ]
    if occupied_shelters:
        total = 0
        for shelter in occupied_shelters:
            people = math.ceil(
                shelter["occupied_population"] * parameters["coverage_pct"] / 100
            )
            households = math.ceil(people / parameters["household_size"]) if people else 0
            total += math.ceil(required_quantity(
                norm, people, households, parameters["days"]
            ))
        return Decimal(total)

    latest = load_latest_impact(cursor).get((disaster_id, area_id))
    if not latest or _decimal(latest.get("affected_population")) <= 0:
        return None
    people = math.ceil(
        float(latest["affected_population"])
        * parameters["coverage_pct"] / 100
    )
    households = math.ceil(people / parameters["household_size"]) if people else 0
    return Decimal(math.ceil(required_quantity(
        norm, people, households, parameters["days"]
    )))


def _area_inventory(cursor, area_ids, norm):
    cursor.execute("""
        SELECT r.resource_id, r.location_id, r.resource_name, r.category,
               r.quantity_available, r.unit, r.minimum_stock,
               l.parent_location_id
        FROM resources AS r
        INNER JOIN locations AS l ON l.location_id = r.location_id
        WHERE COALESCE(l.parent_location_id, l.location_id) IN (%s, %s)
        ORDER BY r.resource_id
    """, tuple(sorted(area_ids)))
    rows = cursor.fetchall()
    by_area = {area_id: [] for area_id in area_ids}
    for row in rows:
        area_id = row["parent_location_id"] or row["location_id"]
        if norm_matches(norm, row):
            by_area.setdefault(area_id, []).append(row)
    return by_area


def _active_reservations(cursor, resource_ids, exclude_allocation_id=None):
    resource_ids = sorted(set(resource_ids))
    if not resource_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(resource_ids))
    query = f"""
        SELECT resource_id, quantity_allocated
        FROM resource_allocations
        WHERE resource_id IN ({placeholders})
          AND allocation_status IN ('pending', 'approved', 'dispatched')
          AND source_stock_moved = 0
    """
    parameters = list(resource_ids)
    if exclude_allocation_id is not None:
        query += " AND allocation_id <> %s"
        parameters.append(exclude_allocation_id)
    # Reservation writers lock the source area/resource first. READ COMMITTED
    # ensures this read sees any transaction that committed while we waited.
    cursor.execute(query, tuple(parameters))
    reserved = {}
    for row in cursor.fetchall():
        reserved[row["resource_id"]] = (
            reserved.get(row["resource_id"], Decimal("0"))
            + max(Decimal("0"), _decimal(row["quantity_allocated"]))
        )
    return reserved


def _incoming_area_commitments(
    cursor, disaster_id, area_id, norm, exclude_allocation_id=None
):
    query = """
        SELECT a.allocation_id, a.quantity_allocated,
               r.resource_name, r.category, r.unit
        FROM resource_allocations AS a
        INNER JOIN resources AS r ON r.resource_id = a.resource_id
        INNER JOIN locations AS destination
            ON destination.location_id = a.destination_location_id
        WHERE a.disaster_id = %s
          AND a.destination_location_id = %s
          AND a.destination_shelter_id IS NULL
          AND destination.parent_location_id IS NULL
          AND a.allocation_status IN ('pending', 'approved', 'dispatched')
    """
    parameters = [disaster_id, area_id]
    if exclude_allocation_id is not None:
        query += " AND a.allocation_id <> %s"
        parameters.append(exclude_allocation_id)
    cursor.execute(query, tuple(parameters))
    total = Decimal("0")
    for row in cursor.fetchall():
        if (
            norm_matches(norm, row)
            and str(row["unit"] or "").strip().lower() in norm["units"]
        ):
            total += max(Decimal("0"), _decimal(row["quantity_allocated"]))
    return total


def _transfer_snapshot(
    cursor,
    disaster_id,
    source_area_id,
    destination_area_id,
    resource_id,
    norm,
    parameters,
    exclude_allocation_id=None,
):
    _require_disaster_area_pair(
        cursor, disaster_id, source_area_id, destination_area_id
    )
    inventory = _area_inventory(
        cursor, {source_area_id, destination_area_id}, norm
    )
    source_rows = inventory.get(source_area_id, [])
    destination_rows = inventory.get(destination_area_id, [])
    if not source_rows or not destination_rows:
        raise TransferValidationError(
            "Compatible source and destination inventory must both be recorded.",
            409,
        )

    resource = next(
        (row for row in source_rows if row["resource_id"] == resource_id),
        None,
    )
    if not resource:
        raise TransferValidationError(
            "The selected source resource does not match the recommendation.",
            400,
        )

    source_unit_matches = [
        row for row in source_rows
        if str(row["unit"] or "").strip().lower() in norm["units"]
    ]
    destination_unit_matches = [
        row for row in destination_rows
        if str(row["unit"] or "").strip().lower() in norm["units"]
    ]
    if (
        len(source_unit_matches) != len(source_rows)
        or len(destination_unit_matches) != len(destination_rows)
    ):
        raise TransferValidationError(
            "Inventory units are incompatible with this resource norm.",
            409,
        )

    all_resource_ids = [
        row["resource_id"]
        for row in source_unit_matches + destination_unit_matches
    ]
    reservations = _active_reservations(
        cursor, all_resource_ids, exclude_allocation_id
    )

    source_demand = _estimated_area_demand(
        cursor, disaster_id, source_area_id, norm, parameters
    )
    destination_demand = _estimated_area_demand(
        cursor, disaster_id, destination_area_id, norm, parameters
    )
    if source_demand is None or destination_demand is None:
        raise TransferValidationError(
            "Verified shelter occupancy or an impact-report population is required "
            "for both areas.",
            409,
        )

    source_on_hand = sum(
        (_decimal(row["quantity_available"]) for row in source_unit_matches),
        Decimal("0"),
    )
    source_reserved = sum(
        (reservations.get(row["resource_id"], Decimal("0"))
         for row in source_unit_matches),
        Decimal("0"),
    )
    source_minimum = sum(
        (max(Decimal("0"), _decimal(row["minimum_stock"]))
         for row in source_unit_matches),
        Decimal("0"),
    )
    source_net = max(Decimal("0"), source_on_hand - source_reserved)
    source_transferable = max(
        Decimal("0"), source_net - source_demand - source_minimum
    )

    destination_on_hand = sum(
        (_decimal(row["quantity_available"]) for row in destination_unit_matches),
        Decimal("0"),
    )
    destination_reserved = sum(
        (reservations.get(row["resource_id"], Decimal("0"))
         for row in destination_unit_matches),
        Decimal("0"),
    )
    incoming = _incoming_area_commitments(
        cursor, disaster_id, destination_area_id, norm, exclude_allocation_id
    )
    destination_effective = (
        max(Decimal("0"), destination_on_hand - destination_reserved) + incoming
    )
    shortage = max(Decimal("0"), destination_demand - destination_effective)

    selected_available = max(
        Decimal("0"),
        _decimal(resource["quantity_available"])
        - reservations.get(resource_id, Decimal("0"))
        - max(Decimal("0"), _decimal(resource["minimum_stock"])),
    )
    return {
        "source_transferable": source_transferable,
        "selected_resource_transferable": min(source_transferable, selected_available),
        "recipient_shortage": shortage,
        "source_demand": source_demand,
        "destination_demand": destination_demand,
    }


def _transfer_parameters(notes):
    match = TRANSFER_META.search(notes or "")
    if not match:
        return {"days": 7, "household_size": 5, "coverage_pct": 100.0}, None
    key, days, household_size, coverage = match.groups()
    norm = next((item for item in NORMS if item["key"] == key), None)
    if not norm:
        raise TransferValidationError("Transfer resource norm is invalid.", 409)
    return {
        "days": int(days),
        "household_size": int(household_size),
        "coverage_pct": float(coverage),
    }, norm


def _allocation_context(cursor, allocation):
    cursor.execute("""
        SELECT resource_id, location_id, resource_name, category, unit,
               quantity_available, minimum_stock
        FROM resources
        WHERE resource_id = %s
    """, (allocation["resource_id"],))
    resource = cursor.fetchone()
    if not resource:
        raise TransferValidationError("Resource no longer exists.", 404)

    source_area_id = _area_location(cursor, resource["location_id"])
    destination_id = allocation["destination_location_id"]
    cursor.execute("""
        SELECT location_id, location_type, parent_location_id
        FROM locations
        WHERE location_id = %s
    """, (destination_id,))
    destination = cursor.fetchone()
    destination_area_id = (
        _area_location(cursor, destination_id) if destination else None
    )
    area_ids = get_disaster_area_ids(cursor, allocation["disaster_id"])
    if (
        source_area_id not in area_ids
        or destination_area_id not in area_ids
    ):
        raise TransferValidationError(
            "The allocation source and destination must remain within affected areas.",
            409,
        )

    current_scope = scope.current()
    if current_scope is not None and (
        (allocation["disaster_id"], source_area_id) not in current_scope.pairs
        or (allocation["disaster_id"], destination_area_id) not in current_scope.pairs
    ):
        raise TransferValidationError(
            "You do not have access to both allocation areas.",
            403,
        )

    is_area_transfer = (
        allocation.get("destination_shelter_id") is None
        and destination is not None
        and category_of(destination["location_type"]) == "geographical"
        and source_area_id != destination_area_id
    )
    return {
        "resource": resource,
        "source_area_id": source_area_id,
        "destination_area_id": destination_area_id,
        "is_area_transfer": is_area_transfer,
    }


def _transport_assignment(cursor, allocation_id, disaster_id, active_only=False):
    marker = f"[ReliefSync allocation:A{allocation_id}]"
    status_filter = (
        "AND assignment_status IN ('assigned', 'in_progress')"
        if active_only else ""
    )
    cursor.execute(f"""
        SELECT assignment_id, volunteer_id, assignment_status
        FROM volunteer_assignments
        WHERE disaster_id = %s
          AND LOCATE(%s, COALESCE(notes, '')) > 0
          {status_filter}
        ORDER BY assignment_id DESC
        LIMIT 1
        FOR UPDATE
    """, (disaster_id, marker))
    return cursor.fetchone()


def _cancel_transport_assignment(cursor, allocation_id, disaster_id):
    marker = f"[ReliefSync allocation:A{allocation_id}]"
    cursor.execute("""
        SELECT assignment_id, volunteer_id
        FROM volunteer_assignments
        WHERE disaster_id = %s
          AND LOCATE(%s, COALESCE(notes, '')) > 0
          AND assignment_status IN ('assigned', 'in_progress')
        ORDER BY assignment_id DESC
        LIMIT 1
        FOR UPDATE
    """, (disaster_id, marker))
    assignment = cursor.fetchone()
    if not assignment:
        return
    cursor.execute("""
        UPDATE volunteer_assignments
        SET assignment_status = 'cancelled'
        WHERE assignment_id = %s
    """, (assignment["assignment_id"],))
    cursor.execute("""
        SELECT COUNT(*) AS active_count
        FROM volunteer_assignments
        WHERE volunteer_id = %s
          AND assignment_status IN ('assigned', 'in_progress')
    """, (assignment["volunteer_id"],))
    if cursor.fetchone()["active_count"] == 0:
        cursor.execute("""
            UPDATE volunteers
            SET availability = 'available'
            WHERE volunteer_id = %s
        """, (assignment["volunteer_id"],))


def _deliver_to_area_inventory(cursor, resource, destination_area_id, quantity):
    cursor.execute("""
        SELECT resource_id, quantity_available
        FROM resources
        WHERE location_id = %s
          AND LOWER(resource_name) = LOWER(%s)
          AND LOWER(category) = LOWER(%s)
          AND LOWER(unit) = LOWER(%s)
        ORDER BY resource_id
        LIMIT 1
        FOR UPDATE
    """, (
        destination_area_id,
        resource["resource_name"],
        resource["category"],
        resource["unit"],
    ))
    destination_resource = cursor.fetchone()
    if destination_resource:
        cursor.execute("""
            UPDATE resources
            SET quantity_available = quantity_available + %s
            WHERE resource_id = %s
        """, (quantity, destination_resource["resource_id"]))
        return

    cursor.execute("""
        INSERT INTO resources (
            location_id, resource_name, category, quantity_available,
            unit, minimum_stock
        )
        VALUES (%s, %s, %s, %s, %s, 0)
    """, (
        destination_area_id,
        resource["resource_name"],
        resource["category"],
        quantity,
        resource["unit"],
    ))

# The destination must be a shelter, relief camp or distribution point
# inside an affected area of the same disaster. A shelter that sits at the
# affected area itself is chosen through its shelter record.
# Returns an error response or None.

def check_destination(cursor, destination_id, shelter_id, area_ids):

    cursor.execute("""
        SELECT location_id, location_type, parent_location_id
        FROM locations
        WHERE location_id = %s
    """, (destination_id,))

    destination = cursor.fetchone()

    if not destination:
        return jsonify({
            "success": False,
            "message": "Selected destination does not exist."
        }), 404

    location_type = str(
        destination["location_type"] or ""
    ).strip().lower()

    if category_of(location_type) == "operational":

        if location_type not in DESTINATION_TYPES:
            return jsonify({
                "success": False,
                "message": (
                    "The destination must be a shelter, relief camp or "
                    "distribution point."
                )
            }), 400

        destination_area = destination["parent_location_id"]

    else:

        destination_area = destination["location_id"]

        if shelter_id is None:
            return jsonify({
                "success": False,
                "message": (
                    "Select a shelter, relief camp or distribution "
                    "point, not the whole affected area."
                )
            }), 400

    if destination_area not in area_ids:
        return jsonify({
            "success": False,
            "message": (
                "The destination does not belong to an affected area "
                "of the selected disaster."
            )
        }), 400

    if shelter_id is not None:

        cursor.execute("""
            SELECT location_id
            FROM shelters
            WHERE shelter_id = %s
        """, (shelter_id,))

        shelter = cursor.fetchone()

        if not shelter:
            return jsonify({
                "success": False,
                "message": "Selected shelter does not exist."
            }), 404

        if shelter["location_id"] != destination_id:
            return jsonify({
                "success": False,
                "message": "The shelter is not at the selected destination."
            }), 400

    return None


# --------------------------------------------------
# GET ALL ALLOCATIONS
# --------------------------------------------------

@allocation_bp.route("/allocations", methods=["GET"])
def get_allocations():

    access_error = check_allocation_access()

    if access_error:
        return access_error

    connection = None

    role = str(
        session.get("role", "")
    ).strip().lower()

    # Optional filters:
    #   ?disaster_id=4 -> allocations of that disaster
    #   ?area_id=21    -> allocations that supply that affected area
    #   ?location_id=  -> older filter (disaster's own location), kept
    parsed = {}

    for argument in ("location_id", "disaster_id", "area_id"):

        value = request.args.get(argument)

        if not value:
            continue

        try:
            parsed[argument] = int(value)

            if parsed[argument] <= 0:
                raise ValueError

        except (ValueError, TypeError):
            return jsonify({
                "success": False,
                "message": "Invalid selection."
            }), 400

    selected_location_id = parsed.get("location_id")

    # Coordinators must choose what they are monitoring.
    if role == "coordinator" and not parsed:

        return jsonify({
            "success": True,
            "count": 0,
            "data": [],
            "requires_location_selection": True,
            "requires_disaster_selection": True
        }), 200

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            query = """
                SELECT
                    a.allocation_id,

                    a.resource_id,
                    r.resource_name,
                    r.unit,
                    r.quantity_available,

                    r.location_id AS resource_location_id,
                    rl.location_name AS resource_location_name,
                    COALESCE(rl.parent_location_id, rl.location_id) AS source_area_id,

                    a.disaster_id,

                    a.destination_location_id,
                    dst.location_name AS destination_name,
                    dst.location_type AS destination_type,
                    a.destination_shelter_id,
                    sh.shelter_name AS destination_shelter_name,

                    COALESCE(
                        dst.parent_location_id, dst.location_id,
                        rl.parent_location_id, rl.location_id
                    ) AS area_id,
                    ar.location_name AS area_name,

                    d.disaster_type,
                    d.severity,
                    d.status AS disaster_status,

                    d.location_id AS disaster_location_id,
                    dl.location_name,
                    dl.district,
                    dl.state,

                    a.quantity_allocated,
                    a.allocation_status,
                    a.source_stock_moved,

                    a.allocated_by,
                    u.full_name AS allocated_by_name,

                    a.allocated_at,
                    a.dispatched_at,
                    a.notes,

                    transport_assignment.assignment_id
                        AS transport_assignment_id,
                    transport_assignment.assignment_status
                        AS transport_assignment_status,
                    transport_volunteer.full_name AS transport_volunteer_name

                FROM resource_allocations AS a

                INNER JOIN resources AS r
                    ON a.resource_id = r.resource_id

                INNER JOIN disasters AS d
                    ON a.disaster_id = d.disaster_id

                LEFT JOIN locations AS rl
                    ON r.location_id = rl.location_id

                LEFT JOIN locations AS dl
                    ON d.location_id = dl.location_id

                LEFT JOIN users AS u
                    ON a.allocated_by = u.user_id

                LEFT JOIN locations AS dst
                    ON a.destination_location_id = dst.location_id

                LEFT JOIN shelters AS sh
                    ON a.destination_shelter_id = sh.shelter_id

                LEFT JOIN locations AS ar
                    ON ar.location_id = COALESCE(
                        dst.parent_location_id, dst.location_id,
                        rl.parent_location_id, rl.location_id
                    )

                LEFT JOIN volunteer_assignments AS transport_assignment
                    ON transport_assignment.assignment_id = (
                        SELECT MAX(ta.assignment_id)
                        FROM volunteer_assignments AS ta
                        WHERE ta.disaster_id = a.disaster_id
                          AND LOCATE(
                              CONCAT('[ReliefSync allocation:A', a.allocation_id, ']'),
                              COALESCE(ta.notes, '')
                          ) > 0
                    )

                LEFT JOIN volunteers AS transport_volunteer
                    ON transport_volunteer.volunteer_id =
                        transport_assignment.volunteer_id
            """

            parameters = []

            conditions = []

            if selected_location_id is not None:

                conditions.append("d.location_id = %s")

                parameters.append(selected_location_id)

            if "disaster_id" in parsed:

                conditions.append("a.disaster_id = %s")

                parameters.append(parsed["disaster_id"])

            if "area_id" in parsed:

                conditions.append("""
                    COALESCE(
                        dst.parent_location_id, dst.location_id,
                        rl.parent_location_id, rl.location_id
                    ) = %s
                """)

                parameters.append(parsed["area_id"])

            if conditions:

                query += " WHERE " + " AND ".join(conditions)

            query += " ORDER BY a.allocated_at DESC"

            cursor.execute(query, tuple(parameters))

            allocations = cursor.fetchall()

        allocations = scope.restrict(allocations, "disaster_id")
        current_scope = scope.current()
        if current_scope is not None:
            allocations = [
                row for row in allocations
                if (
                    (row.get("disaster_id"), row.get("source_area_id"))
                    in current_scope.pairs
                    and
                    (row.get("disaster_id"), row.get("area_id"))
                    in current_scope.pairs
                )
            ]
        for row in allocations:
            row["is_area_transfer"] = (
                row.get("destination_shelter_id") is None
                and category_of(row.get("destination_type")) == "geographical"
                and row.get("source_area_id") != row.get("area_id")
            )

        return jsonify({
            "success": True,
            "count": len(allocations),
            "data": allocations,
            "selected_location_id": selected_location_id
        }), 200

    except Exception:

        logging.exception("Could not retrieve allocations")

        return jsonify({
            "success": False,
            "message": "Unable to retrieve allocation records."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# CREATE ALLOCATION REQUEST
# --------------------------------------------------

@allocation_bp.route("/allocations/from-recommendation", methods=["POST"])
def create_recommended_transfer():
    access_error = check_allocation_access()
    if access_error:
        return access_error

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "Please provide valid JSON."}), 400

    try:
        resource_id = int(data["resource_id"])
        disaster_id = int(data["disaster_id"])
        source_area_id = int(data["source_area_id"])
        destination_area_id = int(data["destination_area_id"])
        quantity = Decimal(str(data["quantity_allocated"]))
        parameters = {
            "days": int(data.get("days", 7)),
            "household_size": int(data.get("household_size", 5)),
            "coverage_pct": float(data.get("coverage_pct", 100)),
        }
        resource_key = str(data["resource_key"])
        norm = next((item for item in NORMS if item["key"] == resource_key), None)
        if (
            min(resource_id, disaster_id, source_area_id, destination_area_id) <= 0
            or not quantity.is_finite()
            or quantity <= 0
            or quantity != quantity.quantize(Decimal("0.01"))
            or quantity > Decimal("9999999999.99")
            or parameters["days"] < 1
            or parameters["days"] > 90
            or parameters["household_size"] < 1
            or parameters["household_size"] > 20
            or not 1 <= parameters["coverage_pct"] <= 100
            or norm is None
        ):
            raise ValueError
    except (KeyError, ValueError, TypeError, InvalidOperation):
        return jsonify({
            "success": False,
            "message": "Enter valid transfer, resource, and planning values.",
        }), 400

    connection = None
    try:
        connection = get_db_connection()
        use_read_committed_transaction(connection)
        with connection.cursor() as cursor:
            _ensure_disaster_open(cursor, disaster_id)
            _require_disaster_area_pair(
                cursor, disaster_id, source_area_id, destination_area_id
            )
            _lock_area_rows(cursor, (source_area_id, destination_area_id))
            _lock_area_inventory(cursor, (source_area_id, destination_area_id))

            cursor.execute("""
                SELECT r.resource_id, r.location_id, r.resource_name,
                       r.category, r.quantity_available, r.unit, r.minimum_stock
                FROM resources AS r
                WHERE r.resource_id = %s
                FOR UPDATE
            """, (resource_id,))
            resource = cursor.fetchone()
            if not resource:
                return jsonify({"success": False, "message": "Resource not found."}), 404

            if (
                _area_location(cursor, resource["location_id"]) != source_area_id
                or _transfer_norm(resource) is None
                or _transfer_norm(resource)["key"] != resource_key
            ):
                return jsonify({
                    "success": False,
                    "message": "The selected source resource is not compatible with this recommendation.",
                }), 400

            snapshot = _transfer_snapshot(
                cursor,
                disaster_id,
                source_area_id,
                destination_area_id,
                resource_id,
                norm,
                parameters,
            )
            maximum = min(
                snapshot["selected_resource_transferable"],
                snapshot["recipient_shortage"],
            )
            if quantity > maximum:
                return jsonify({
                    "success": False,
                    "message": (
                        f"Requested quantity exceeds the currently safe maximum "
                        f"of {maximum} {resource['unit']}."
                    ),
                    "maximum_quantity": str(maximum),
                }), 409

            notes = (
                f"[ReliefSync transfer key={resource_key} "
                f"days={parameters['days']} "
                f"household={parameters['household_size']} "
                f"coverage={parameters['coverage_pct']:g}] "
                f"Advisory transfer accepted for coordinator review."
            )
            instructions = data.get("delivery_instructions")
            if instructions is not None:
                if not isinstance(instructions, str) or len(instructions) > 1000:
                    return jsonify({
                        "success": False,
                        "message": "Delivery instructions must be text of at most 1000 characters.",
                    }), 400
                if instructions.strip():
                    notes += f" Delivery instructions: {instructions.strip()}"

            cursor.execute("""
                INSERT INTO resource_allocations (
                    resource_id, disaster_id, destination_location_id,
                    destination_shelter_id, quantity_allocated,
                    allocation_status, source_stock_moved, allocated_by, notes
                )
                VALUES (%s, %s, %s, NULL, %s, 'pending', 0, %s, %s)
            """, (
                resource_id,
                disaster_id,
                destination_area_id,
                quantity,
                session.get("user_id"),
                notes,
            ))
            allocation_id = cursor.lastrowid

        connection.commit()
        return jsonify({
            "success": True,
            "message": "Transfer accepted and submitted for coordinator approval.",
            "allocation_id": allocation_id,
            "allocation_status": "pending",
        }), 201
    except TransferValidationError as error:
        return jsonify({"success": False, "message": str(error)}), error.status
    except Exception as error:
        if connection:
            connection.rollback()
        if is_retryable_transaction_error(error):
            logging.warning(
                "Recommended transfer transaction conflicted; request may be retried."
            )
            return jsonify({
                "success": False,
                "message": "A concurrent inventory update rolled back this request. Please retry.",
            }), 409
        logging.exception("Could not create recommended transfer")
        return jsonify({
            "success": False,
            "message": "Unable to submit the recommended transfer.",
        }), 500
    finally:
        if connection:
            connection.close()


@allocation_bp.route("/allocations", methods=["POST"])
def add_allocation():

    access_error = check_allocation_access()

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "message": "Please provide valid JSON."
        }), 400

    required = [
        "resource_id",
        "disaster_id",
        "quantity_allocated"
    ]

    missing = [
        field
        for field in required
        if field not in data or data[field] is None
    ]

    if missing:
        return jsonify({
            "success": False,
            "message": "Missing required fields.",
            "missing_fields": missing
        }), 400

    try:

        resource_id = int(data["resource_id"])

        disaster_id = int(data["disaster_id"])

        quantity = Decimal(
            str(data["quantity_allocated"])
        )

        if (
            resource_id <= 0
            or disaster_id <= 0
            or not quantity.is_finite()
            or quantity <= 0
        ):
            raise ValueError

        # Database column is DECIMAL(12,2).
        if quantity != quantity.quantize(Decimal("0.01")):
            return jsonify({
                "success": False,
                "message": "Allocation quantity can have at most two decimal places."
            }), 400

        if quantity > Decimal("9999999999.99"):
            raise ValueError

    except (ValueError, TypeError, InvalidOperation):

        return jsonify({
            "success": False,
            "message": "Enter valid IDs and a positive allocation quantity."
        }), 400

    # Where the supplies are going (required for new requests).
    try:

        destination_id = int(data.get("destination_location_id"))

        if destination_id <= 0:
            raise ValueError

        shelter_value = data.get("destination_shelter_id")

        shelter_id = (
            None
            if shelter_value in (None, "")
            else int(shelter_value)
        )

        if shelter_id is not None and shelter_id <= 0:
            raise ValueError

    except (ValueError, TypeError):

        return jsonify({
            "success": False,
            "message": (
                "Select where the supplies are going: a shelter, "
                "relief camp or distribution point."
            )
        }), 400

    notes = data.get("notes")

    if notes is not None and not isinstance(notes, str):
        return jsonify({
            "success": False,
            "message": "Notes must be text."
        }), 400

    notes = notes.strip() if notes else None

    connection = None

    try:

        connection = get_db_connection()
        use_read_committed_transaction(connection)

        with connection.cursor() as cursor:

            # Lock resource to prevent simultaneous stock overbooking.
            cursor.execute("""
                SELECT resource_id, location_id, quantity_available,
                       minimum_stock
                FROM resources
                WHERE resource_id = %s
            """, (resource_id,))
            resource = cursor.fetchone()

            if not resource:
                return jsonify({
                    "success": False,
                    "message": "Resource not found."
                }), 404


            # Find disaster and its location.
            cursor.execute("""
                SELECT
                    disaster_id,
                    location_id,
                    disaster_type
                FROM disasters
                WHERE disaster_id = %s
            """, (disaster_id,))

            disaster = cursor.fetchone()

            if not disaster:
                return jsonify({
                    "success": False,
                    "message": "Disaster not found."
                }), 404


            # The stock must be held in an affected area of the disaster.
            area_ids = get_disaster_area_ids(cursor, disaster_id)

            stock_area = _area_location(cursor, resource["location_id"])

            if stock_area not in area_ids:

                return jsonify({
                    "success": False,
                    "message": (
                        "The selected resource is not stored in an "
                        "affected area of this disaster. Choose a "
                        "resource from one of the disaster's areas."
                    )
                }), 400


            destination_error = check_destination(
                cursor, destination_id, shelter_id, area_ids
            )

            if destination_error:
                return destination_error

            destination_area = _area_location(cursor, destination_id)
            if destination_area not in area_ids or stock_area is None:
                return jsonify({
                    "success": False,
                    "message": "Source and destination must belong to affected areas.",
                }), 400
            current_scope = scope.current()
            if current_scope is not None and (
                (disaster_id, stock_area) not in current_scope.pairs
                or (disaster_id, destination_area) not in current_scope.pairs
            ):
                return jsonify({
                    "success": False,
                    "message": "You do not have access to both allocation areas.",
                }), 403

            _lock_area_rows(cursor, (stock_area, destination_area))

            cursor.execute("""
                SELECT resource_id, location_id, quantity_available,
                       minimum_stock
                FROM resources
                WHERE resource_id = %s
                FOR UPDATE
            """, (resource_id,))
            resource = cursor.fetchone()
            if not resource:
                return jsonify({
                    "success": False,
                    "message": "Resource no longer exists.",
                }), 404
            if _area_location(cursor, resource["location_id"]) != stock_area:
                return jsonify({
                    "success": False,
                    "message": "Resource location changed. Refresh and try again.",
                }), 409

            available_stock = Decimal(
                str(resource["quantity_available"])
            )

            cursor.execute("""
                SELECT
                    COALESCE(SUM(quantity_allocated), 0) AS reserved_quantity
                FROM resource_allocations
                WHERE resource_id = %s
                  AND allocation_status IN ('pending', 'approved', 'dispatched')
                  AND source_stock_moved = 0
            """, (resource_id,))

            reservation_result = cursor.fetchone()

            reserved_quantity = Decimal(
                str(reservation_result["reserved_quantity"])
            )


            remaining_stock = (
                available_stock
                - reserved_quantity
                - max(Decimal("0"), _decimal(resource["minimum_stock"]))
            )

            if quantity > remaining_stock:

                return jsonify({
                    "success": False,
                    "message": (
                        f"Only {remaining_stock} units remain available "
                        "after existing pending requests."
                    )
                }), 400


            cursor.execute("""
                INSERT INTO resource_allocations (
                    resource_id,
                    disaster_id,
                    destination_location_id,
                    destination_shelter_id,
                    quantity_allocated,
                    allocation_status,
                    source_stock_moved,
                    allocated_by,
                    notes
                )

                VALUES (%s, %s, %s, %s, %s, 'pending', 0, %s, %s)
            """, (
                resource_id,
                disaster_id,
                destination_id,
                shelter_id,
                quantity,
                session.get("user_id"),
                notes
            ))

            allocation_id = cursor.lastrowid

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Allocation request created successfully.",
            "allocation_id": allocation_id,
            "allocation_status": "pending"
        }), 201

    except Exception as error:

        if connection:
            connection.rollback()
        if is_retryable_transaction_error(error):
            logging.warning(
                "Allocation transaction conflicted; request may be retried."
            )
            return jsonify({
                "success": False,
                "message": "A concurrent inventory update rolled back this request. Please retry.",
            }), 409

        logging.exception("Could not create allocation")

        return jsonify({
            "success": False,
            "message": "Unable to create allocation request."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# UPDATE ALLOCATION STATUS
# --------------------------------------------------

@allocation_bp.route(
    "/allocations/<int:allocation_id>",
    methods=["PUT"]
)
def update_allocation(allocation_id):

    access_error = check_allocation_access()

    if access_error:
        return access_error

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not data:
        return jsonify({
            "success": False,
            "message": "Provide update details."
        }), 400

    unexpected_fields = set(data.keys()) - {
        "allocation_status",
        "notes",
        "delivery_verified",
        "return_confirmed",
    }

    if unexpected_fields:
        return jsonify({
            "success": False,
            "message": "Only allocation status and notes can be updated."
        }), 400

    connection = None

    try:

        connection = get_db_connection()
        use_read_committed_transaction(connection)

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT *
                FROM resource_allocations
                WHERE allocation_id = %s
                FOR UPDATE
            """, (allocation_id,))

            allocation = cursor.fetchone()

            if not allocation:
                return jsonify({
                    "success": False,
                    "message": "Allocation not found."
                }), 404


            current_status = allocation["allocation_status"]

            new_status = data.get(
                "allocation_status",
                current_status
            )

            if new_status not in ALLOCATION_STATUSES:

                return jsonify({
                    "success": False,
                    "message": "Invalid allocation status."
                }), 400


            # Enforce allowed workflow transitions.
            if (
                new_status != current_status
                and new_status not in ALLOWED_TRANSITIONS[current_status]
            ):

                return jsonify({
                    "success": False,
                    "message": (
                        f"Cannot change allocation from "
                        f"{current_status} to {new_status}."
                    )
                }), 400
            if current_status == "delivered":
                return jsonify({
                    "success": False,
                    "message": "Delivered allocations cannot be changed again.",
                }), 409
            if current_status == "cancelled":
                return jsonify({
                    "success": False,
                    "message": "Cancelled allocations cannot be changed again.",
                }), 409
            if "delivery_verified" in data and new_status != "delivered":
                return jsonify({
                    "success": False,
                    "message": "Delivery verification is valid only when marking delivery.",
                }), 400
            if "return_confirmed" in data and not (
                new_status == "cancelled" and current_status == "dispatched"
            ):
                return jsonify({
                    "success": False,
                    "message": "Return confirmation is valid only when cancelling a dispatched allocation.",
                }), 400


            notes = data.get(
                "notes",
                allocation["notes"]
            )

            if notes is not None and not isinstance(notes, str):

                return jsonify({
                    "success": False,
                    "message": "Notes must be text."
                }), 400

            notes = notes.strip() if notes else None

            transfer_metadata = TRANSFER_META.search(allocation.get("notes") or "")
            if transfer_metadata and not TRANSFER_META.search(notes or ""):
                notes = " ".join(
                    part for part in (transfer_metadata.group(), notes) if part
                )


            context = _allocation_context(cursor, allocation)
            source_area_id = context["source_area_id"]
            destination_area_id = context["destination_area_id"]
            transfer = context["is_area_transfer"]
            quantity = _decimal(allocation["quantity_allocated"])
            resource = context["resource"]

            if new_status in {"approved", "dispatched", "delivered"} or (
                new_status == "cancelled" and current_status != "pending"
            ):
                _lock_area_rows(cursor, (source_area_id, destination_area_id))

            if current_status == "pending" and new_status == "approved":
                if allocation.get("source_stock_moved"):
                    return jsonify({
                        "success": False,
                        "message": "This pending allocation has an invalid stock state.",
                    }), 409
                if transfer:
                    _ensure_disaster_open(cursor, allocation["disaster_id"])
                    _lock_area_inventory(
                        cursor, (source_area_id, destination_area_id)
                    )
                cursor.execute("""
                    SELECT resource_id, location_id, resource_name, category,
                           quantity_available, unit, minimum_stock
                    FROM resources
                    WHERE resource_id = %s
                    FOR UPDATE
                """, (allocation["resource_id"],))
                resource = cursor.fetchone()
                if not resource:
                    return jsonify({
                        "success": False,
                        "message": "Resource no longer exists.",
                    }), 404
                if transfer:
                    parameters, norm = _transfer_parameters(allocation["notes"])
                    if norm is None or _transfer_norm(resource) != norm:
                        return jsonify({
                            "success": False,
                            "message": "Transfer metadata no longer matches the source resource.",
                        }), 409
                    snapshot = _transfer_snapshot(
                        cursor,
                        allocation["disaster_id"],
                        source_area_id,
                        destination_area_id,
                        allocation["resource_id"],
                        norm,
                        parameters,
                        exclude_allocation_id=allocation_id,
                    )
                    maximum = min(
                        snapshot["selected_resource_transferable"],
                        snapshot["recipient_shortage"],
                    )
                    if quantity > maximum:
                        return jsonify({
                            "success": False,
                            "message": (
                                f"Current stock and shortage support at most "
                                f"{maximum} {resource['unit']}."
                            ),
                        }), 409
                else:
                    reserved = _active_reservations(
                        cursor, [allocation["resource_id"]], allocation_id
                    ).get(allocation["resource_id"], Decimal("0"))
                    safe_stock = (
                        _decimal(resource["quantity_available"])
                        - reserved
                        - max(Decimal("0"), _decimal(resource["minimum_stock"]))
                    )
                    if quantity > safe_stock:
                        return jsonify({
                            "success": False,
                            "message": "Not enough uncommitted stock above the minimum reserve.",
                        }), 409

            if current_status == "approved" and new_status == "dispatched" and transfer:
                assignment = _transport_assignment(
                    cursor, allocation_id, allocation["disaster_id"], active_only=True
                )
                if not assignment:
                    return jsonify({
                        "success": False,
                        "message": "Assign an available volunteer before dispatching this transfer.",
                    }), 409

            if current_status == "dispatched" and new_status == "delivered":
                if data.get("delivery_verified") is not True:
                    return jsonify({
                        "success": False,
                        "message": "An authorized delivery verification is required.",
                    }), 400
                if transfer:
                    assignment = _transport_assignment(
                        cursor, allocation_id, allocation["disaster_id"]
                    )
                    if not assignment or assignment["assignment_status"] != "completed":
                        return jsonify({
                            "success": False,
                            "message": "The assigned transport task must be completed before delivery verification.",
                        }), 409

                _lock_area_inventory(
                    cursor, (source_area_id, destination_area_id)
                )
                cursor.execute("""
                    SELECT resource_id, location_id, resource_name, category,
                           quantity_available, unit, minimum_stock
                    FROM resources
                    WHERE resource_id = %s
                    FOR UPDATE
                """, (allocation["resource_id"],))
                resource = cursor.fetchone()
                if not resource:
                    return jsonify({
                        "success": False,
                        "message": "Source resource no longer exists.",
                    }), 409

                if not allocation.get("source_stock_moved"):
                    cursor.execute("""
                        UPDATE resources
                        SET quantity_available = quantity_available - %s
                        WHERE resource_id = %s
                          AND quantity_available >= %s
                    """, (quantity, allocation["resource_id"], quantity))
                    if cursor.rowcount != 1:
                        return jsonify({
                            "success": False,
                            "message": "Source stock changed; delivery was not recorded.",
                        }), 409

                if transfer:
                    _deliver_to_area_inventory(
                        cursor, resource, destination_area_id, quantity
                    )

            if new_status == "cancelled":
                if current_status == "dispatched" and data.get("return_confirmed") is not True:
                    return jsonify({
                        "success": False,
                        "message": "Confirm the physical return before cancelling a dispatched transfer.",
                    }), 400
                if allocation.get("source_stock_moved"):
                    cursor.execute("""
                        UPDATE resources
                        SET quantity_available = quantity_available + %s
                        WHERE resource_id = %s
                    """, (quantity, allocation["resource_id"]))
                _cancel_transport_assignment(
                    cursor, allocation_id, allocation["disaster_id"]
                )

            if new_status == "delivered":
                cursor.execute("""
                    UPDATE resource_allocations
                    SET allocation_status = %s,
                        source_stock_moved = 1,
                        notes = %s
                    WHERE allocation_id = %s
                      AND allocation_status = 'dispatched'
                """, (new_status, notes, allocation_id))
            elif new_status == "dispatched":
                cursor.execute("""
                    UPDATE resource_allocations
                    SET allocation_status = %s,
                        dispatched_at = CURRENT_TIMESTAMP,
                        notes = %s
                    WHERE allocation_id = %s
                      AND allocation_status = %s
                """, (new_status, notes, allocation_id, current_status))
            else:
                cursor.execute("""
                    UPDATE resource_allocations
                    SET allocation_status = %s, notes = %s
                    WHERE allocation_id = %s
                      AND allocation_status = %s
                """, (new_status, notes, allocation_id, current_status))
            if cursor.rowcount != 1:
                connection.rollback()
                return jsonify({
                    "success": False,
                    "message": "Allocation status changed concurrently. Refresh and try again.",
                }), 409

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Allocation updated successfully.",
            "allocation_id": allocation_id,
            "allocation_status": new_status
        }), 200

    except TransferValidationError as error:
        if connection:
            connection.rollback()
        return jsonify({"success": False, "message": str(error)}), error.status
    except Exception as error:

        if connection:
            connection.rollback()
        if is_retryable_transaction_error(error):
            logging.warning(
                "Allocation update transaction conflicted; request may be retried."
            )
            return jsonify({
                "success": False,
                "message": "A concurrent inventory update rolled back this request. Please retry.",
            }), 409

        logging.exception("Could not update allocation")

        return jsonify({
            "success": False,
            "message": "Unable to update allocation."
        }), 500

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# DELETE PENDING ALLOCATION
# --------------------------------------------------

@allocation_bp.route(
    "/allocations/<int:allocation_id>",
    methods=["DELETE"]
)
def delete_allocation(allocation_id):

    access_error = check_allocation_access()

    if access_error:
        return access_error

    connection = None

    try:

        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT *
                FROM resource_allocations
                WHERE allocation_id = %s
                FOR UPDATE
            """, (allocation_id,))

            allocation = cursor.fetchone()

            if not allocation:

                return jsonify({
                    "success": False,
                    "message": "Allocation not found."
                }), 404

            _allocation_context(cursor, allocation)

            if allocation["allocation_status"] != "pending":

                return jsonify({
                    "success": False,
                    "message": (
                        "Only pending allocations can be deleted. "
                        "Cancel approved requests instead."
                    )
                }), 409

            cursor.execute("""
                DELETE FROM resource_allocations
                WHERE allocation_id = %s
            """, (allocation_id,))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Pending allocation deleted successfully.",
            "deleted_allocation_id": allocation_id
        }), 200

    except TransferValidationError as error:
        return jsonify({"success": False, "message": str(error)}), error.status
    except Exception:

        if connection:
            connection.rollback()

        logging.exception("Could not delete allocation")

        return jsonify({
            "success": False,
            "message": "Unable to delete allocation."
        }), 500

    finally:

        if connection:
            connection.close()