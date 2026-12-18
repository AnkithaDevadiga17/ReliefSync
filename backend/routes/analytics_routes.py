"""
Analytics (Module 11).

Everything here is calculated from the live database records.  Nothing is
hard-coded and no machine-learning model is used:

  * /analytics/summary    headline counts (existing endpoint, now scoped)
  * /analytics/shelters   capacity / occupied / available, shortage flags
  * /analytics/inventory  available / allocated / low-stock / unavailable
  * /analytics/geo        map data: observed facts and (separately) predictions
  * /analytics/forecast   BASELINE resource-demand estimate (rule based,
                          NOT a trained model - see FORECAST_NOTICE)
  * /risk-predictions     stored risk rows (existing endpoint, now scoped)

Role / assigned-scope rules: admin sees everything; coordinator and NGO users
only see their assigned disasters / affected areas (scope.py).  security.py
already blocks ids outside the scope in the query string; the code below also
filters every result so a missing id can never widen the view.
"""

import json
import logging
import math
from datetime import date
from pathlib import Path

from flask import Blueprint, jsonify, request

from config.db import get_db_connection
from location_types import category_of, is_known_type
import scope


analytics_bp = Blueprint("analytics", __name__)

OPEN_DISASTER_STATUSES = {"reported", "active", "monitoring"}
OPEN_ALLOCATION_STATUSES = ("pending", "approved", "dispatched")

SHELTER_CRITICAL_PCT = 90.0
SHELTER_WATCH_PCT = 75.0

FORECAST_NOTICE = (
    "Baseline planning estimate calculated from fixed per-person norms and "
    "the latest recorded population figures. It is NOT a trained "
    "machine-learning forecast and has not been validated against "
    "historical demand."
)

# Planning norms used by the baseline estimate.  Only the water figure comes
# from a published standard; the rest are adjustable planning assumptions and
# are labelled as such in every response.
NORMS = [
    {
        "key": "water", "label": "Drinking water", "category": "Water",
        "name_contains": None, "units": {"l", "litre", "litres", "liter", "liters"},
        "display_unit": "litres",
        "basis": "person_day", "rate": 15.0,
        "rule": "15 litres per person per day",
        "source": "Sphere Handbook minimum water supply (published standard)",
    },
    {
        "key": "food", "label": "Family ration kits", "category": "Food",
        "name_contains": None, "units": {"kit", "kits"},
        "display_unit": "kits",
        "basis": "household_week", "rate": 1.0,
        "rule": "1 kit per household per 7 days",
        "source": "Planning assumption (adjust to your kit contents)",
    },
    {
        "key": "hygiene", "label": "Hygiene kits", "category": "Sanitation",
        "name_contains": "hygiene", "units": {"kit", "kits"},
        "display_unit": "kits",
        "basis": "household_month", "rate": 1.0,
        "rule": "1 kit per household per 30 days",
        "source": "Planning assumption",
    },
    {
        "key": "blankets", "label": "Blankets", "category": None,
        "name_contains": "blanket", "units": {"piece", "pieces", "unit", "units"},
        "display_unit": "pieces",
        "basis": "person_once", "rate": 1.0,
        "rule": "1 blanket per person",
        "source": "Planning assumption",
    },
    {
        "key": "tarpaulin", "label": "Tarpaulin sheets", "category": None,
        "name_contains": "tarpaulin", "units": {"piece", "pieces", "unit", "units"},
        "display_unit": "pieces",
        "basis": "household_once", "rate": 2.0,
        "rule": "2 sheets per household",
        "source": "Planning assumption",
    },
]


# ---------------------------------------------------------------- helpers

def fail(message, status=400):
    return jsonify({"success": False, "message": message}), status


def num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def area_of(row):
    parent = row.get("parent_location_id")
    return parent if parent is not None else row["location_id"]


def in_clause(column, ids):
    ids = sorted(ids)
    if not ids:
        return "1 = 0", ()
    return f"{column} IN ({','.join(['%s'] * len(ids))})", tuple(ids)


def optional_int(name):
    raw = request.args.get(name)
    if raw in (None, ""):
        return None, None
    try:
        return int(raw), None
    except ValueError:
        return None, fail(f"{name} must be a number.")


def load_disaster_scope_areas(cursor, disaster_id=None):
    """Affected geographical areas for one disaster (or all visible disasters).

    Returns (all_pairs, geographical_pairs, area_ids).  A location is an
    affected area only when it is linked to a disaster AND is a recognised
    geographical type, exactly as the Shelters and Resource demand views do.
    """
    all_pairs = load_pairs(cursor, disaster_id)
    pairs = [
        pair for pair in all_pairs
        if is_known_type(pair["location_type"])
        and category_of(pair["location_type"]) == "geographical"
    ]
    return all_pairs, pairs, {pair["area_id"] for pair in pairs}


def pair_allowed(disaster_id, area_id):
    current = scope.current()
    return current is None or (disaster_id, area_id) in current.pairs


def load_pairs(cursor, disaster_id=None, open_only=False):
    """(disaster, affected area) pairs the current user may see."""
    cursor.execute("""
        SELECT d.disaster_id, d.disaster_type, d.severity, d.status,
               a.location_id AS area_id, a.location_name AS area_name,
               a.district, a.state, a.latitude, a.longitude, a.location_type
        FROM disaster_areas AS da
        INNER JOIN disasters AS d ON d.disaster_id = da.disaster_id
        INNER JOIN locations AS a ON a.location_id = da.location_id
        ORDER BY d.disaster_id DESC, a.location_name
    """)
    pairs = []
    for row in cursor.fetchall():
        if disaster_id is not None and row["disaster_id"] != disaster_id:
            continue
        if open_only and row["status"] not in OPEN_DISASTER_STATUSES:
            continue
        if not pair_allowed(row["disaster_id"], row["area_id"]):
            continue
        pairs.append(row)
    return pairs


def load_site_map(cursor):
    """location_id -> area_id for every location."""
    cursor.execute("SELECT location_id, parent_location_id FROM locations")
    return {r["location_id"]: area_of(r) for r in cursor.fetchall()}


SHELTER_SITE_TYPES = {"shelter", "relief camp site"}


def parse_shelter_count(value):
    """Return a non-negative integer, or a reason the value cannot be used."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "missing"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None, "invalid"
    if not math.isfinite(numeric):
        return None, "invalid"
    if numeric < 0:
        return None, "negative"
    if not numeric.is_integer():
        return None, "not a whole number"
    return int(numeric), None


def add_shelter_warning(warnings, area_id, shelter_name, area_name, reason):
    shelter_label = shelter_name or "Unnamed shelter record"
    area_label = area_name or f"area {area_id}"
    warnings.setdefault(area_id, []).append(
        f"{shelter_label} ({area_label}): {reason}"
    )


def load_shelters_by_area(cursor, area_ids):
    """Load verified shelters for affected areas with explicit data-quality warnings."""
    area_ids = set(area_ids)
    if not area_ids:
        return {}, {}, {}

    clause, params = in_clause("area.location_id", area_ids)
    cursor.execute(f"""
        SELECT s.shelter_id, s.location_id AS shelter_location_id,
               s.shelter_name, s.capacity, s.occupied_count, s.status,
               shelter_location.location_name AS shelter_location_name,
               shelter_location.location_type AS shelter_location_type,
               shelter_location.parent_location_id AS shelter_parent_location_id,
               area.location_id AS area_id,
               area.location_name AS area_name,
               area.location_type AS area_location_type
        FROM shelters AS s
        INNER JOIN locations AS shelter_location
            ON shelter_location.location_id = s.location_id
        INNER JOIN locations AS area
            ON area.location_id = COALESCE(
                shelter_location.parent_location_id,
                shelter_location.location_id
            )
        WHERE {clause}
        ORDER BY area.location_id, shelter_location.location_name,
                 s.shelter_name, s.shelter_id
    """, params)

    shelters = {area_id: [] for area_id in area_ids}
    warnings = {}
    quality = {
        area_id: {
            "capacity_complete": True,
            "occupancy_complete": True,
            "population_complete": True,
        }
        for area_id in area_ids
    }
    for row in cursor.fetchall():
        area_id = row["area_id"]
        if (
            not is_known_type(row["area_location_type"])
            or category_of(row["area_location_type"]) != "geographical"
        ):
            add_shelter_warning(
                warnings, area_id, row["shelter_name"], row["area_name"],
                f"excluded because linked location type "
                f"'{row['area_location_type'] or 'missing'}' is not a recognized "
                "geographical area.",
            )
            continue

        location_id = row["shelter_location_id"]
        parent_id = row["shelter_parent_location_id"]
        location_type = str(row["shelter_location_type"] or "").strip().lower()
        is_area_record = (
            location_id == area_id
            and parent_id is None
            and is_known_type(row["shelter_location_type"])
            and category_of(row["shelter_location_type"]) == "geographical"
        )
        is_shelter_site = (
            parent_id == area_id
            and is_known_type(row["shelter_location_type"])
            and location_type in SHELTER_SITE_TYPES
        )
        if not (is_area_record or is_shelter_site):
            capacity, _ = parse_shelter_count(row["capacity"])
            occupied, _ = parse_shelter_count(row["occupied_count"])
            recorded_values = []
            if capacity is not None:
                recorded_values.append(f"capacity {capacity}")
            if occupied is not None:
                recorded_values.append(f"recorded occupancy {occupied}")
            value_note = (
                f" ({', '.join(recorded_values)} not included in shelter totals)"
                if recorded_values else ""
            )
            if parent_id == area_id:
                reason = (
                    f"excluded because location '{row['shelter_location_name']}' "
                    f"has type '{row['shelter_location_type'] or 'missing'}', "
                    f"not a shelter or relief-camp site{value_note}."
                )
            else:
                reason = (
                    f"excluded because location '{row['shelter_location_name']}' "
                    "is not the affected area or a direct child shelter/"
                    f"relief-camp site{value_note}."
                )
            add_shelter_warning(
                warnings, area_id, row["shelter_name"], row["area_name"], reason
            )
            continue

        capacity, capacity_issue = parse_shelter_count(row["capacity"])
        occupied, occupied_issue = parse_shelter_count(row["occupied_count"])
        status = row["status"]
        is_closed = status == "temporarily_closed"

        if capacity_issue not in (None, "missing") or occupied_issue not in (None, "missing"):
            if not is_closed:
                quality[area_id]["capacity_complete"] = False
                quality[area_id]["occupancy_complete"] = False
                quality[area_id]["population_complete"] = False
            elif occupied_issue is not None or (
                occupied is not None and occupied > 0
            ):
                quality[area_id]["population_complete"] = False
            if capacity_issue not in (None, "missing"):
                add_shelter_warning(
                    warnings, area_id, row["shelter_name"], row["area_name"],
                    f"excluded because capacity is {capacity_issue}.",
                )
            if occupied_issue not in (None, "missing"):
                add_shelter_warning(
                    warnings, area_id, row["shelter_name"], row["area_name"],
                    f"excluded because occupied population is {occupied_issue}.",
                )
            continue

        if capacity_issue == "missing":
            if not is_closed:
                quality[area_id]["capacity_complete"] = False
            add_shelter_warning(
                warnings, area_id, row["shelter_name"], row["area_name"],
                "capacity is missing; it is not included in the capacity total.",
            )
        if occupied_issue == "missing":
            if not is_closed:
                quality[area_id]["occupancy_complete"] = False
                quality[area_id]["population_complete"] = False
            else:
                quality[area_id]["population_complete"] = False
            add_shelter_warning(
                warnings, area_id, row["shelter_name"], row["area_name"],
                "occupied population is missing; a complete occupancy/demand "
                "total cannot be calculated from shelter records.",
            )
        if is_closed and occupied is not None and occupied > 0:
            quality[area_id]["population_complete"] = False
            add_shelter_warning(
                warnings, area_id, row["shelter_name"], row["area_name"],
                f"temporarily closed with {occupied} recorded occupants; excluded "
                "from operational occupancy and demand until their current "
                "location is verified.",
            )

        shelters[area_id].append({
            "shelter_id": row["shelter_id"],
            "shelter_name": row["shelter_name"],
            "location_name": row["shelter_location_name"],
            "location_type": row["shelter_location_type"],
            "capacity": capacity,
            "occupied_population": occupied,
            "occupancy_pct": (
                round(100.0 * occupied / capacity, 1)
                if capacity not in (None, 0) and occupied is not None else None
            ),
            "status": status,
        })

    return shelters, warnings, quality


def summarize_shelters(shelters, quality=None):
    quality = quality or {}
    if not shelters and all(quality.values()):
        return None
    open_shelters = [
        shelter for shelter in shelters
        if shelter["status"] != "temporarily_closed"
    ]
    capacity_complete = quality.get("capacity_complete", True) and all(
        shelter["capacity"] is not None for shelter in open_shelters
    )
    occupancy_complete = quality.get(
        "occupancy_complete", quality.get("population_complete", True)
    ) and all(
        shelter["occupied_population"] is not None for shelter in open_shelters
    )
    population_complete = quality.get("population_complete", True) and all(
        shelter["occupied_population"] is not None for shelter in open_shelters
    )
    capacity = (
        sum(shelter["capacity"] for shelter in open_shelters)
        if capacity_complete else None
    )
    occupied = (
        sum(shelter["occupied_population"] for shelter in open_shelters)
        if occupancy_complete else None
    )
    available = (
        max(0, capacity - occupied)
        if capacity is not None and occupied is not None else None
    )
    return {
        "shelters": len(shelters),
        "operational": sum(
            shelter["status"] == "operational" for shelter in shelters
        ),
        "capacity": capacity,
        "occupied": occupied,
        "available": available,
        "occupancy_pct": (
            round(100.0 * occupied / capacity, 1)
            if capacity is not None and capacity > 0 and occupied is not None
            else None
        ),
        "full": sum(shelter["status"] == "full" for shelter in shelters),
        "closed": sum(
            shelter["status"] == "temporarily_closed" for shelter in shelters
        ),
        "capacity_complete": capacity_complete,
        "occupancy_complete": occupancy_complete,
        "population_complete": population_complete,
    }


def summarize_shelters_by_area(shelters_by_area, quality_by_area):
    totals = {}
    for area_id, shelters in shelters_by_area.items():
        summary = summarize_shelters(
            shelters, quality_by_area.get(area_id)
        )
        if summary is not None:
            totals[area_id] = summary
    return totals


def aggregate_shelter_totals(area_ids, shelters_by_area, quality_by_area):
    """One set of shelter figures for a group of affected areas.

    Uses the same verified shelter records as the Shelters and Resource demand
    tabs.  Temporarily closed shelters stay in the record count but add nothing
    to capacity, occupied people or available spaces.  If any area has missing
    or invalid values the totals are None (unavailable), never a partial sum
    presented as complete.
    """
    records = operational = closed = 0
    capacity = occupied = available = 0
    complete = True
    for area_id in sorted(area_ids):
        shelters = shelters_by_area.get(area_id, [])
        records += len(shelters)
        operational += sum(1 for item in shelters if item["status"] == "operational")
        closed += sum(1 for item in shelters if item["status"] == "temporarily_closed")
        summary = summarize_shelters(shelters, quality_by_area.get(area_id))
        if summary is None:
            continue
        if summary["capacity"] is None or summary["occupied"] is None:
            complete = False
            continue
        capacity += summary["capacity"]
        occupied += summary["occupied"]
        available += summary["available"]
    return {
        "total": records,
        "operational": operational,
        "closed": closed,
        "total_capacity": capacity if complete else None,
        "occupied": occupied if complete else None,
        "available": available if complete else None,
        "data_complete": complete,
        "areas": len(area_ids),
    }


def load_latest_impact(cursor):
    """{(disaster_id, area_id): latest report}.  Empty if the impact table
    has not been created yet (Module 9 migration not applied)."""
    try:
        cursor.execute("""
            SELECT impact_id, disaster_id, location_id, deaths_count,
                   injured_count, missing_count, rescued_count,
                   affected_population, statistics_date, source_name,
                   verification_status
            FROM disaster_impact_statistics
        """)
        rows = cursor.fetchall()
    except Exception:
        logging.warning("disaster_impact_statistics not available")
        return {}
    latest = {}
    for row in sorted(rows, key=lambda r: (str(r["statistics_date"]), int(r["impact_id"]))):
        latest[(row["disaster_id"], row["location_id"])] = row
    return latest


# ---------------------------------------------------------------- summary

def scoped_filters():
    """SQL filter fragments for the headline counts (empty for admin)."""
    current = scope.current()
    if current is None:
        return {k: ("", ()) for k in
                ("disasters", "locations", "allocations", "assignments", "risk")}

    def where(column, ids):
        clause, params = in_clause(column, ids)
        return f"WHERE {clause}", params

    return {
        "disasters": where("disaster_id", current.disasters),
        "locations": where("location_id", current.locations),
        "allocations": where("disaster_id", current.disasters),
        "assignments": where("disaster_id", current.disasters),
        "risk": where("location_id", current.locations),
    }


def load_disaster_row(cursor, disaster_id):
    if disaster_id is None:
        return None
    cursor.execute("""
        SELECT disaster_id, disaster_type, severity, status
        FROM disasters WHERE disaster_id = %s
    """, (disaster_id,))
    return cursor.fetchone()


@analytics_bp.route("/analytics/summary", methods=["GET"])
def get_analytics_summary():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        f = scoped_filters()
        picked = disaster_id is not None

        with connection.cursor() as cursor:
            disaster_row = load_disaster_row(cursor, disaster_id)
            if picked and not disaster_row:
                return fail("Disaster not found.", 404)
            if picked:
                current = scope.current()
                if current is not None and disaster_id not in current.disasters:
                    return fail("You do not have access to this disaster.", 403)

            def one(sql, key, extra_where=None, extra_params=()):
                where, params = f[key]
                if extra_where:
                    where = (f"{where} AND {extra_where}" if where
                             else f"WHERE {extra_where}")
                    params = tuple(params) + tuple(extra_params)
                cursor.execute(sql.replace("{where}", where), params)
                return cursor.fetchone()

            disasters = one("""
                SELECT COUNT(*) AS total,
                       SUM(status IN ('reported', 'active', 'monitoring')) AS active,
                       SUM(severity = 'critical') AS critical
                FROM disasters {where}
            """, "disasters")

            # Shelters always use the verified-shelter rules shared with the
            # Shelters and Resource demand tabs, limited to affected areas.
            all_pairs, pairs, area_ids = load_disaster_scope_areas(
                cursor, disaster_id
            )
            shelters_by_area, shelter_warnings, shelter_quality = (
                load_shelters_by_area(cursor, area_ids)
            )
            shelters = aggregate_shelter_totals(
                area_ids, shelters_by_area, shelter_quality
            )
            shelters["warnings"] = [
                warning for area in sorted(shelter_warnings)
                for warning in shelter_warnings[area]
            ]

            # Stock level vs minimum-stock threshold (existing calculation).
            cursor.execute("""
                SELECT location_id, quantity_available, minimum_stock
                FROM resources
            """)
            resource_rows = scope.restrict(cursor.fetchall(), "location_id")
            if picked:
                site_map = load_site_map(cursor)
                resource_rows = [
                    r for r in resource_rows
                    if site_map.get(r["location_id"]) in area_ids
                ]
            resources = {
                "total": len(resource_rows),
                "low_stock": sum(
                    1 for r in resource_rows
                    if num(r["quantity_available"]) <= num(r["minimum_stock"])
                ),
                "out_of_stock": sum(
                    1 for r in resource_rows if num(r["quantity_available"]) == 0
                ),
            }

            volunteers = one("""
                SELECT COUNT(*) AS total,
                       SUM(availability = 'available') AS available,
                       SUM(availability = 'assigned') AS assigned
                FROM volunteers {where}
            """, "locations")

            donations = one("""
                SELECT COUNT(*) AS total,
                       SUM(donation_status = 'pending') AS pending,
                       SUM(donation_status = 'verified') AS verified,
                       SUM(donation_status IN ('partially_distributed', 'distributed')) AS distributed
                FROM donations {where}
            """, "locations")

            disaster_filter = ("disaster_id = %s", (disaster_id,)) if picked else (None, ())
            allocations = one("""
                SELECT COUNT(*) AS total,
                       SUM(allocation_status = 'pending') AS pending,
                       SUM(allocation_status = 'approved') AS approved,
                       SUM(allocation_status = 'dispatched') AS dispatched,
                       SUM(allocation_status = 'delivered') AS delivered
                FROM resource_allocations {where}
            """, "allocations", *disaster_filter)

            assignments = one("""
                SELECT COUNT(*) AS total,
                       SUM(assignment_status IN ('assigned', 'in_progress')) AS active,
                       SUM(assignment_status = 'completed') AS completed
                FROM volunteer_assignments {where}
            """, "assignments", *disaster_filter)

            predictions = load_predictions(cursor, disaster_id)

        levels, sources = count_risk_rows(predictions)
        risk_summary = [
            {"risk_level": level, "total": total}
            for level, total in levels.items() if total
        ]

        if picked:
            scope_note = f"Selected disaster #{disaster_id}"
            labels = {
                "shelters": "Verified shelters in this disaster's affected areas",
                "resources": "Stock records in this disaster's affected areas",
                "allocations": "Requests linked to this disaster",
                "assignments": "Volunteer tasks linked to this disaster",
                "volunteers": "All volunteers you can access (not limited to this disaster)",
                "donations": "All donations you can access (not limited to this disaster)",
                "risk": risk_scope_label(disaster_id, disaster_row),
            }
        else:
            scope_note = "All disasters you can access"
            labels = {
                "shelters": "Verified shelters in areas linked to any disaster you can access",
                "resources": "All stock records you can access",
                "allocations": "All requests you can access",
                "assignments": "All volunteer tasks you can access",
                "volunteers": "All volunteers you can access",
                "donations": "All donations you can access",
                "risk": risk_scope_label(None, None),
            }

        return jsonify({"success": True, "data": {
            "disasters": disasters, "shelters": shelters,
            "resources": resources, "volunteers": volunteers,
            "donations": donations, "allocations": allocations,
            "assignments": assignments, "risk_summary": risk_summary,
            "risk_sources": sources,
            "selected_disaster": disaster_row,
            "affected_areas": len(area_ids),
            "scope": {"disaster_id": disaster_id, "note": scope_note,
                      "labels": labels},
        }})

    except Exception:
        logging.exception("Could not retrieve analytics summary")
        return fail("Unable to retrieve analytics.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- shelters

def shelter_status(t):
    if not t:
        return "no_shelter"
    if not t["capacity_complete"] or not t["occupancy_complete"]:
        return "incomplete_data"
    if not t["shelters"]:
        return "no_shelter"
    if t["operational"] == 0:
        return "no_operational_shelter"
    pct = t["occupancy_pct"]
    if pct is not None and pct >= SHELTER_CRITICAL_PCT:
        return "shortage"
    if pct is not None and pct >= SHELTER_WATCH_PCT:
        return "watch"
    return "ok"


@analytics_bp.route("/analytics/shelters", methods=["GET"])
def shelter_analysis():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            all_pairs = load_pairs(cursor, disaster_id)
            pairs = [
                pair for pair in all_pairs
                if is_known_type(pair["location_type"])
                and category_of(pair["location_type"]) == "geographical"
            ]
            area_ids = {pair["area_id"] for pair in pairs}
            shelters_by_area, shelter_warnings, shelter_quality = (
                load_shelters_by_area(cursor, area_ids)
            )
            totals = summarize_shelters_by_area(
                shelters_by_area, shelter_quality
            )

        rows = []
        for p in pairs:
            t = totals.get(p["area_id"])
            rows.append({
                "disaster_id": p["disaster_id"],
                "disaster_type": p["disaster_type"],
                "area_id": p["area_id"], "area_name": p["area_name"],
                "district": p["district"], "state": p["state"],
                "shelters": t["shelters"] if t else 0,
                "capacity": t["capacity"] if t else (
                    None if shelter_warnings.get(p["area_id"]) else 0
                ),
                "occupied": t["occupied"] if t else (
                    None if shelter_warnings.get(p["area_id"]) else 0
                ),
                "available": t["available"] if t else (
                    None if shelter_warnings.get(p["area_id"]) else 0
                ),
                "occupancy_pct": t["occupancy_pct"] if t else None,
                "status": (
                    "incomplete_data"
                    if not t and shelter_warnings.get(p["area_id"])
                    else shelter_status(t)
                ),
                "shelter_warnings": shelter_warnings.get(p["area_id"], []),
            })

        warnings = []
        if len(all_pairs) != len(pairs):
            warnings.append(
                f"{len(all_pairs) - len(pairs)} disaster-area link(s) were "
                "excluded because their location type was not a recognized "
                "geographical area."
            )
        return jsonify({"success": True, "data": rows, "thresholds": {
            "shortage_pct": SHELTER_CRITICAL_PCT, "watch_pct": SHELTER_WATCH_PCT},
            "warnings": warnings,
            "note": "Only shelters at an affected area or its direct shelter/"
                    "relief-camp sites are included. Temporarily closed shelters "
                    "are excluded from usable capacity and occupancy. Missing "
                    "values are shown as unavailable rather than treated as zero."})
    except Exception:
        logging.exception("Shelter analysis failed")
        return fail("Unable to retrieve shelter analysis.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- inventory

def load_inventory(cursor, site_map, disaster_id=None):
    """Per-resource rows with area, committed (open allocation) quantities."""
    cursor.execute("""
        SELECT resource_id, location_id, resource_name, category,
               quantity_available, unit, minimum_stock
        FROM resources
    """)
    resources = cursor.fetchall()

    cursor.execute("""
        SELECT resource_id, quantity_allocated, allocation_status,
               source_stock_moved
        FROM resource_allocations
        WHERE allocation_status IN ('pending', 'approved', 'dispatched')
    """)
    committed, delivered = {}, {}
    for a in cursor.fetchall():
        rid = a["resource_id"]
        if not a["source_stock_moved"]:
            committed[rid] = committed.get(rid, 0.0) + num(a["quantity_allocated"])

    cursor.execute("""
        SELECT resource_id, disaster_id, quantity_allocated
        FROM resource_allocations
        WHERE allocation_status = 'delivered'
    """)
    for allocation in cursor.fetchall():
        if (
            disaster_id is not None
            and allocation["disaster_id"] != disaster_id
        ):
            continue
        rid = allocation["resource_id"]
        delivered[rid] = delivered.get(rid, 0.0) + num(
            allocation["quantity_allocated"]
        )

    items = []
    for r in resources:
        available = num(r["quantity_available"])
        minimum = num(r["minimum_stock"])
        if available <= 0:
            stock_status = "unavailable"
        elif available <= minimum:
            stock_status = "low"
        else:
            stock_status = "ok"
        items.append({
            "resource_id": r["resource_id"],
            "location_id": r["location_id"],
            "area_id": site_map.get(r["location_id"], r["location_id"]),
            "resource_name": r["resource_name"],
            "category": r["category"], "unit": r["unit"],
            "available": available, "minimum_stock": minimum,
            "allocated_open": committed.get(r["resource_id"], 0.0),
            "delivered": delivered.get(r["resource_id"], 0.0),
            "stock_status": stock_status,
        })
    return items


def load_allocation_reservations(cursor):
    """Return pending and total active source reservations by resource."""
    cursor.execute("""
        SELECT resource_id, allocation_status, quantity_allocated
        FROM resource_allocations
        WHERE allocation_status IN ('pending', 'approved', 'dispatched')
          AND source_stock_moved = 0
    """)
    active, pending = {}, {}
    for row in cursor.fetchall():
        resource_id = row["resource_id"]
        quantity = max(0.0, num(row["quantity_allocated"]))
        active[resource_id] = active.get(resource_id, 0.0) + quantity
        if row["allocation_status"] == "pending":
            pending[resource_id] = pending.get(resource_id, 0.0) + quantity
    return active, pending


def load_incoming_area_transfers(cursor, disaster_id):
    """Return active area-transfer quantities by destination area and norm."""
    cursor.execute("""
        SELECT a.destination_location_id, destination.location_type,
               r.resource_name, r.category, r.unit, a.quantity_allocated
        FROM resource_allocations AS a
        INNER JOIN resources AS r ON r.resource_id = a.resource_id
        INNER JOIN locations AS destination
            ON destination.location_id = a.destination_location_id
        WHERE a.disaster_id = %s
          AND a.allocation_status IN ('pending', 'approved', 'dispatched')
          AND a.destination_shelter_id IS NULL
          AND destination.parent_location_id IS NULL
    """, (disaster_id,))
    incoming = {}
    for row in cursor.fetchall():
        if (
            not is_known_type(row["location_type"])
            or category_of(row["location_type"]) != "geographical"
        ):
            continue
        for norm in NORMS:
            if (
                norm_matches(norm, row)
                and str(row["unit"] or "").strip().lower() in norm["units"]
            ):
                key = (row["destination_location_id"], norm["key"])
                incoming[key] = incoming.get(key, 0.0) + max(
                    0.0, num(row["quantity_allocated"])
                )
                break
    return incoming


@analytics_bp.route("/analytics/inventory", methods=["GET"])
def inventory_analysis():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            all_pairs = load_pairs(cursor, disaster_id)
            pairs = [
                pair for pair in all_pairs
                if is_known_type(pair["location_type"])
                and category_of(pair["location_type"]) == "geographical"
            ]
            items = load_inventory(cursor, load_site_map(cursor), disaster_id)

        areas = {}
        for p in pairs:
            areas.setdefault(p["area_id"], {
                "area_id": p["area_id"], "area_name": p["area_name"],
                "district": p["district"], "state": p["state"],
                "disasters": [],
            })["disasters"].append(
                {"disaster_id": p["disaster_id"], "disaster_type": p["disaster_type"]})

        out_areas, out_items = [], []
        for area_id, info in areas.items():
            mine = [i for i in items if i["area_id"] == area_id]
            out_items.extend(mine)
            info.update({
                "items": len(mine),
                "available_units": sum(i["available"] for i in mine),
                "allocated_open_units": sum(i["allocated_open"] for i in mine),
                "low_stock": sum(1 for i in mine if i["stock_status"] == "low"),
                "unavailable": sum(1 for i in mine if i["stock_status"] == "unavailable"),
            })
            out_areas.append(info)

        return jsonify({"success": True, "areas": out_areas, "items": out_items,
                        "note": "Available = stock currently held (allocations "
                                "already deducted). Allocated = pending, approved "
                                "or dispatched quantities. Units differ between "
                                "items, so totals are shown per item."})
    except Exception:
        logging.exception("Inventory analysis failed")
        return fail("Unable to retrieve inventory analysis.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- risk rows

# Where a stored risk row came from.  The risk_predictions table has no
# "source" column, so this is worked out without guessing from a version string:
#   * desk review   - only the project's explicit manual-record marker
#   * trained model - only when the row's version matches the model that is
#                     actually saved on this server (model file AND model card)
#   * unverified    - everything else, including an empty or unknown version
DESK_REVIEW_PREFIX = "RS-DESK-REVIEW"
SYNTHETIC_SUFFIX = "-SYNTHETIC"
PROVENANCE_LABELS = {
    "trained_model": "Trained ML model",
    "desk_review": "Desk-reviewed / manual",
    "unverified": "Unverified source",
}


def saved_risk_model_identity():
    """(version, trained_on_synthetic_data) of the saved risk model, or None."""
    card = read_card("risk")
    if not card or not (MODEL_DIR / "risk_model.joblib").is_file():
        return None
    try:
        return str(card["version"]), bool(card["data"]["synthetic"])
    except (KeyError, TypeError):
        return None


def prediction_provenance(row, model_identity=None):
    version = str(row.get("model_version") or "").strip()
    if not version:
        return "unverified"
    if version.upper().startswith(DESK_REVIEW_PREFIX):
        return "desk_review"
    if model_identity:
        saved_version, saved_synthetic = model_identity
        has_suffix = version.upper().endswith(SYNTHETIC_SUFFIX)
        base = version[:-len(SYNTHETIC_SUFFIX)] if has_suffix else version
        if base == saved_version and has_suffix == saved_synthetic:
            return "trained_model"
    return "unverified"


def load_predictions(cursor, disaster_id=None):
    """Stored risk rows the user may see; optionally only one disaster's."""
    cursor.execute("""
        SELECT p.prediction_id, p.location_id, l.location_name, l.district,
               p.disaster_id, p.disaster_type, p.risk_level, p.risk_score,
               p.model_version, p.factors_summary, p.predicted_at
        FROM risk_predictions AS p
        LEFT JOIN locations AS l ON p.location_id = l.location_id
        ORDER BY p.predicted_at DESC, p.prediction_id DESC
    """)
    rows = scope.restrict(cursor.fetchall(), "location_id")
    if disaster_id is not None:
        rows = [row for row in rows if row["disaster_id"] == disaster_id]
    identity = saved_risk_model_identity()
    for row in rows:
        provenance = prediction_provenance(row, identity)
        row["provenance"] = provenance
        row["provenance_label"] = PROVENANCE_LABELS[provenance]
        row["prediction_type"] = provenance      # kept for the map popup
        row["synthetic_data"] = bool(
            provenance == "trained_model"
            and str(row.get("model_version") or "").upper().endswith(SYNTHETIC_SUFFIX)
        )
    return rows


def count_risk_rows(rows):
    levels = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    sources = {key: 0 for key in PROVENANCE_LABELS}
    for row in rows:
        if row["risk_level"] in levels:
            levels[row["risk_level"]] += 1
        sources[row["provenance"]] += 1
    return levels, sources


def risk_scope_label(disaster_id, disaster_row):
    if disaster_id is None:
        return ("All disasters you can access, including predictions that are "
                "not linked to a disaster")
    if disaster_row:
        return (f"Only predictions saved for disaster #{disaster_id} "
                f"({disaster_row['disaster_type']})")
    return f"Only predictions saved for disaster #{disaster_id}"


@analytics_bp.route("/risk-predictions", methods=["GET"])
def get_risk_predictions():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            predictions = load_predictions(cursor, disaster_id)
            disaster_row = load_disaster_row(cursor, disaster_id)
        levels, sources = count_risk_rows(predictions)
        return jsonify({
            "success": True, "count": len(predictions),
            "data": predictions,
            "scope": {
                "disaster_id": disaster_id,
                "label": risk_scope_label(disaster_id, disaster_row),
            },
            "by_level": levels, "by_source": sources,
            "note": "This is the saved prediction history. It is separate from "
                    "the live AI risk model on the AI risk model tab.",
        })
    except Exception:
        logging.exception("Could not retrieve risk predictions")
        return fail("Unable to retrieve risk predictions.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- geographic

@analytics_bp.route("/analytics/geo", methods=["GET"])
def geo_analysis():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            all_pairs = load_pairs(cursor, disaster_id)
            pairs = [
                pair for pair in all_pairs
                if is_known_type(pair["location_type"])
                and category_of(pair["location_type"]) == "geographical"
            ]
            site_map = load_site_map(cursor)
            shelters_by_area, shelter_warnings, shelter_quality = (
                load_shelters_by_area(
                    cursor, {pair["area_id"] for pair in pairs}
                )
            )
            totals = summarize_shelters_by_area(
                shelters_by_area, shelter_quality
            )
            inventory = load_inventory(cursor, site_map, disaster_id)
            impact = load_latest_impact(cursor)
            predictions = load_predictions(cursor)

        points = []
        for p in pairs:
            area = p["area_id"]
            t = totals.get(area)
            low = sum(1 for i in inventory
                      if i["area_id"] == area and i["stock_status"] != "ok")
            latest = impact.get((p["disaster_id"], area))

            observed = {
                "shelter_capacity": t["capacity"] if t else (
                    None if shelter_warnings.get(area) else 0
                ),
                "shelter_occupied": t["occupied"] if t else (
                    None if shelter_warnings.get(area) else 0
                ),
                "shelter_occupancy_pct": t["occupancy_pct"] if t else None,
                "shelter_status": (
                    "incomplete_data"
                    if not t and shelter_warnings.get(area)
                    else shelter_status(t)
                ),
                "shelter_warnings": shelter_warnings.get(area, []),
                "low_or_unavailable_items": low,
                "latest_impact": None if not latest else {
                    "statistics_date": str(latest["statistics_date"]),
                    "deaths": int(num(latest["deaths_count"])),
                    "injured": int(num(latest["injured_count"])),
                    "missing": int(num(latest["missing_count"])),
                    "rescued": int(num(latest["rescued_count"])),
                    "affected_population": int(num(latest["affected_population"])),
                    "source_name": latest["source_name"],
                    "verification_status": latest["verification_status"],
                },
            }

            matching = [x for x in predictions
                        if x["location_id"] == area
                        and (x["disaster_id"] in (None, p["disaster_id"]))]
            predicted = None
            if matching:
                x = matching[0]
                predicted = {
                    "risk_level": x["risk_level"],
                    "risk_score": None if x["risk_score"] is None else num(x["risk_score"]),
                    "prediction_type": x["prediction_type"],
                    "model_version": x["model_version"],
                    "factors": x["factors_summary"],
                    "predicted_at": str(x["predicted_at"]),
                }

            points.append({
                "disaster_id": p["disaster_id"],
                "disaster_type": p["disaster_type"],
                "disaster_status": p["status"], "severity": p["severity"],
                "area_id": area, "area_name": p["area_name"],
                "district": p["district"], "state": p["state"],
                "latitude": None if p["latitude"] is None else num(p["latitude"]),
                "longitude": None if p["longitude"] is None else num(p["longitude"]),
                "observed": observed, "predicted": predicted,
            })

        return jsonify({"success": True, "data": points, "warnings": [
                        f"{len(all_pairs) - len(pairs)} disaster-area link(s) "
                        "were excluded because their location type was not a "
                        "recognized geographical area."
                    ] if len(all_pairs) != len(pairs) else [], "legend_note":
                        "Observed values come from recorded data. Predicted "
                        "values are stored risk rows; a row marked desk_review "
                        "was entered by a person and is not model output."})
    except Exception:
        logging.exception("Geographic analysis failed")
        return fail("Unable to retrieve geographic analysis.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- forecast

def read_forecast_params():
    def pick(name, default, low, high, cast):
        raw = request.args.get(name)
        if raw in (None, ""):
            return default, None
        try:
            value = cast(raw)
        except ValueError:
            return None, fail(f"{name} must be a number.")
        if not low <= value <= high:
            return None, fail(f"{name} must be between {low} and {high}.")
        return value, None

    days, e1 = pick("days", 7, 1, 90, int)
    if e1:
        return None, e1
    household, e2 = pick("household_size", 5, 1, 20, int)
    if e2:
        return None, e2
    coverage, e3 = pick("coverage_pct", 100, 1, 100, float)
    if e3:
        return None, e3
    return {"days": days, "household_size": household, "coverage_pct": coverage}, None


def classify_impact_population(latest):
    """How far a latest impact report can be trusted as a population source.

    affected_population is stored as NOT NULL DEFAULT 0, so a stored 0 may be
    a real count or just the default.  It is accepted as a true zero only when
    the report itself is marked verified.
    """
    if not latest:
        return "none", None
    raw = latest.get("affected_population")
    if raw is None:
        return "invalid", None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return "invalid", None
    if not math.isfinite(value) or value < 0 or not value.is_integer():
        return "invalid", None
    if value > 0:
        return "estimate", int(value)
    if str(latest.get("verification_status") or "").lower() == "verified":
        return "verified_zero", 0
    return "unverified_zero", None


def classify_shelter_population(t):
    """Population state of an area's shelter records."""
    if t is None:
        return "none"
    if not t["population_complete"] or t["occupied"] is None:
        return "incomplete"
    if t["occupied"] > 0:
        return "estimate"
    # 0 occupants is a real figure only if at least one shelter that is not
    # temporarily closed actually reported it.
    if t["shelters"] - t["closed"] > 0:
        return "verified_zero"
    return "none"


POPULATION_STATE_BY_BASIS = {
    "shelter_occupancy": "available",
    "impact_report": "available",
    "verified_zero": "verified_zero",
    "incomplete_shelter_data": "incomplete",
    "invalid_population_data": "invalid",
    "missing_population_source": "missing",
}


def required_quantity(norm, people, households, days):
    basis = norm["basis"]
    if basis == "person_day":
        return people * norm["rate"] * days
    if basis == "household_week":
        return households * norm["rate"] * days / 7.0
    if basis == "household_month":
        return households * norm["rate"] * days / 30.0
    if basis == "person_once":
        return people * norm["rate"]
    return households * norm["rate"]                    # household_once


def norm_matches(norm, item):
    if norm["category"] and str(item["category"]).strip().lower() != norm["category"].lower():
        return False
    if norm["name_contains"] and norm["name_contains"] not in str(item["resource_name"]).lower():
        return False
    return True


def build_redistribution_recommendations(rows, disaster_id):
    if disaster_id is None:
        return {
            "recommendations": [],
            "status": "select_disaster",
            "matching_order": None,
            "message": (
                "Select one disaster to generate recommendations. "
                "Shared inventory is not compared across all open disasters."
            ),
            "reasons": [],
        }

    matching_order = (
        "For each resource norm, donor areas are processed alphabetically by "
        "area name (then area ID), followed by recipient areas in the same "
        "order. Each suggestion uses only the remaining donor surplus and "
        "recipient shortage."
    )
    areas = {}
    for row in rows:
        areas.setdefault(row["area_id"], row)

    incomplete_statuses = {
        "inventory_missing", "unit_mismatch", "ambiguous_inventory",
        "no_population_data",
    }
    gap_counts = {}
    for area in areas.values():
        for item in area["items"]:
            status = item.get("status")
            if status in incomplete_statuses:
                gap_counts[status] = gap_counts.get(status, 0) + 1
    has_incomplete_data = bool(gap_counts)
    reason_labels = {
        "inventory_missing": "area/resource comparisons have no matching inventory record",
        "unit_mismatch": "area/resource comparisons have incompatible inventory units",
        "ambiguous_inventory": "area/resource comparisons have ambiguous inventory mappings",
        "no_population_data": "area/resource comparisons lack a complete population estimate",
    }
    data_reasons = [
        f"{count} {reason_labels[status]}."
        for status, count in sorted(gap_counts.items())
    ]
    recommendations = []
    seen = set()

    def area_order(area):
        return (str(area["area_name"]).casefold(), area["area_id"])

    for norm in NORMS:
        donor_candidates = []
        recipient_candidates = []
        for area in areas.values():
            item = next(
                (entry for entry in area["items"] if entry["key"] == norm["key"]),
                None,
            )
            if not item:
                continue
            unit = str(item.get("unit") or "").strip().lower()
            if unit not in norm["units"]:
                continue
            if (
                item["status"] == "potential_surplus"
                and num(item.get("transferable_surplus")) > 0
            ):
                donor_candidates.append((area, item))
            elif item["status"] == "shortage" and num(item.get("shortfall")) > 0:
                recipient_candidates.append((area, item))

        donor_candidates.sort(key=lambda candidate: area_order(candidate[0]))
        recipient_candidates.sort(key=lambda candidate: area_order(candidate[0]))
        donor_remaining = {
            area["area_id"]: round(max(0.0, num(item["transferable_surplus"])), 2)
            for area, item in donor_candidates
        }
        recipient_remaining = {
            area["area_id"]: round(max(0.0, num(item["shortfall"])), 2)
            for area, item in recipient_candidates
        }

        for source, source_item in donor_candidates:
            source_id = source["area_id"]
            for destination, destination_item in recipient_candidates:
                destination_id = destination["area_id"]
                if source_id == destination_id:
                    continue
                pair_key = (norm["key"], source_id, destination_id)
                if pair_key in seen:
                    continue

                available_surplus = donor_remaining[source_id]
                recipient_shortage = recipient_remaining[destination_id]
                quantity = round(min(available_surplus, recipient_shortage), 2)
                if quantity <= 0:
                    continue

                seen.add(pair_key)
                source_after = round(available_surplus - quantity, 2)
                shortage_after = round(recipient_shortage - quantity, 2)
                donor_remaining[source_id] = max(0.0, source_after)
                recipient_remaining[destination_id] = max(0.0, shortage_after)
                unit = norm["display_unit"]
                source_name = source["area_name"]
                destination_name = destination["area_name"]
                recommendations.append({
                    "recommendation_id": (
                        f"{disaster_id}:{norm['key']}:{source_id}:{destination_id}"
                    ),
                    "disaster_id": disaster_id,
                    "disaster_type": source["disaster_type"],
                    "resource_key": norm["key"],
                    "resource_name": norm["label"],
                    "unit": unit,
                    "source_area_id": source_id,
                    "source_area_name": source_name,
                    "destination_area_id": destination_id,
                    "destination_area_name": destination_name,
                    "source_resource_options": source_item.get(
                        "source_resource_options", []
                    ),
                    "available_transferable_surplus": available_surplus,
                    "recipient_shortage": recipient_shortage,
                    "suggested_quantity": quantity,
                    "source_remaining_surplus": donor_remaining[source_id],
                    "remaining_shortage": recipient_remaining[destination_id],
                    "status": "recommended",
                    "reason": (
                        f"{source_name} has {available_surplus:g} {unit} of "
                        f"transferable {norm['label'].lower()} after protecting "
                        f"local demand, reserve stock, and active reservations. "
                        f"{destination_name} has a shortage of "
                        f"{recipient_shortage:g} {unit}. The suggestion leaves "
                        f"{recipient_remaining[destination_id]:g} {unit} of "
                        "shortage at the destination."
                    ),
                })

    if recommendations:
        message = (
            "These are advisory suggestions only; no allocation or inventory "
            "change has been created."
        )
        if has_incomplete_data:
            message += (
                " Some comparisons were omitted: "
                + " ".join(data_reasons)
            )
        return {
            "recommendations": recommendations,
            "status": "recommended",
            "matching_order": matching_order,
            "message": message,
            "reasons": data_reasons,
        }

    if has_incomplete_data:
        return {
            "recommendations": [],
            "status": "insufficient_data",
            "matching_order": matching_order,
            "message": (
                "No safe donor-recipient match is available because the "
                "following data gaps prevent a complete comparison: "
                + " ".join(data_reasons)
            ),
            "reasons": data_reasons,
        }

    items = [item for area in areas.values() for item in area["items"]]
    shortage_items = [i for i in items if i.get("status") == "shortage"]
    surplus_items = [
        i for i in items
        if i.get("status") == "potential_surplus"
        and num(i.get("transferable_surplus")) > 0
    ]
    if not shortage_items:
        none_message = (
            "No shortages detected: current verified stock meets the estimated "
            "demand in all affected areas, so no redistribution is needed."
        )
    elif not surplus_items:
        none_message = (
            "Shortages exist, but no affected area has transferable surplus "
            "stock to share. Consider requesting new donations or supplies."
        )
    else:
        none_message = (
            "Shortages and surplus exist, but not for the same resource with "
            "compatible units, so no safe transfer could be matched."
        )
    return {
        "recommendations": [],
        "status": "none",
        "matching_order": matching_order,
        "message": none_message,
        "reasons": [none_message],
    }


@analytics_bp.route("/analytics/forecast", methods=["GET"])
def demand_forecast():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    params, error = read_forecast_params()
    if error:
        return error

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            all_pairs = load_pairs(cursor, disaster_id, open_only=disaster_id is None)
            pairs = [
                pair for pair in all_pairs
                if is_known_type(pair["location_type"])
                and category_of(pair["location_type"]) == "geographical"
            ]
            site_map = load_site_map(cursor)
            shelters_by_area, shelter_warnings, shelter_quality = (
                load_shelters_by_area(
                    cursor, {pair["area_id"] for pair in pairs}
                )
            )
            totals = summarize_shelters_by_area(
                shelters_by_area, shelter_quality
            )
            inventory = load_inventory(cursor, site_map)
            reservations, pending_allocations = (
                load_allocation_reservations(cursor)
                if disaster_id is not None else ({}, {})
            )
            incoming_allocations = (
                load_incoming_area_transfers(cursor, disaster_id)
                if disaster_id is not None else {}
            )
            impact = load_latest_impact(cursor)
        rows = []
        for p in pairs:
            area = p["area_id"]
            latest = impact.get((p["disaster_id"], area))
            t = totals.get(area)

            impact_state, impact_people = classify_impact_population(latest)
            shelter_state = classify_shelter_population(t)
            if impact_state == "estimate":
                base_people = impact_people
                basis = "impact_report"
                basis_detail = (f"Impact report {latest['statistics_date']} "
                                f"({latest['verification_status']})")
            elif shelter_state == "estimate":
                base_people = t["occupied"]
                basis = "shelter_occupancy"
                basis_detail = "No impact report; using people currently in shelters"
            elif shelter_state == "incomplete":
                base_people = None
                basis = "incomplete_shelter_data"
                basis_detail = (
                    "Some verified shelter occupancy values are missing or "
                    "invalid; no complete shelter population total is available."
                )
            elif impact_state == "verified_zero":
                base_people, basis = 0, "verified_zero"
                basis_detail = (
                    f"Verified impact report {latest['statistics_date']} records "
                    "0 affected people."
                )
            elif shelter_state == "verified_zero":
                base_people, basis = 0, "verified_zero"
                basis_detail = (
                    "Open shelters reported 0 people staying in them."
                )
            elif impact_state in ("invalid", "unverified_zero"):
                base_people, basis = None, "invalid_population_data"
                basis_detail = (
                    "The impact report has an invalid or unverified zero "
                    "population value, so it is not used."
                )
            else:
                base_people, basis = None, "missing_population_source"
                basis_detail = (
                    "Population information is missing: there is no impact "
                    "report and no open shelter with recorded occupants."
                )

            people = (
                int(math.ceil(base_people * params["coverage_pct"] / 100.0))
                if base_people is not None else None
            )
            households = (
                int(math.ceil(people / params["household_size"]))
                if people else 0 if people == 0 else None
            )
            mine = [i for i in inventory if i["area_id"] == area]
            shelters = shelters_by_area.get(area, [])
            inventory_by_norm = {norm["key"]: [] for norm in NORMS}
            ambiguous_inventory_by_norm = {norm["key"]: [] for norm in NORMS}
            not_estimated_items = []
            for item in mine:
                matching_norms = [
                    norm for norm in NORMS if norm_matches(norm, item)
                ]
                if not matching_norms:
                    not_estimated_items.append(item)
                elif len(matching_norms) == 1:
                    inventory_by_norm[matching_norms[0]["key"]].append(item)
                else:
                    for norm in matching_norms:
                        ambiguous_inventory_by_norm[norm["key"]].append(item)

            shelter_occupied_population = (
                t["occupied"] if t else None
            )
            shelter_population_complete = (
                t["population_complete"] if t else True
            )
            has_shelter_population = (
                shelter_population_complete
                and shelter_occupied_population is not None
                and shelter_occupied_population > 0
            )
            shelter_demand_population = 0
            shelter_demand_households = 0
            shelter_demand_by_key = {norm["key"]: 0 for norm in NORMS}
            shelter_details = []

            for shelter in shelters:
                occupied = shelter["occupied_population"]
                excluded_from_current_demand = (
                    shelter["status"] == "temporarily_closed"
                )
                demand_people = (
                    int(math.ceil(
                        occupied * params["coverage_pct"] / 100.0
                    ))
                    if occupied is not None and occupied > 0
                    and not excluded_from_current_demand
                    else 0 if occupied == 0 or excluded_from_current_demand
                    else None
                )
                demand_households = (
                    int(math.ceil(demand_people / params["household_size"]))
                    if demand_people else 0 if demand_people == 0 else None
                )
                shelter_items = []
                for norm in NORMS:
                    required = (
                        int(math.ceil(required_quantity(
                            norm, demand_people, demand_households, params["days"]
                        )))
                        if demand_people else 0 if demand_people == 0 else None
                    )
                    if required is not None:
                        shelter_demand_by_key[norm["key"]] += required
                    shelter_items.append({
                        "key": norm["key"],
                        "label": norm["label"],
                        "rule": norm["rule"],
                        "source": norm["source"],
                        "required": required,
                        "unit": norm["display_unit"],
                    })
                if demand_people is not None:
                    shelter_demand_population += demand_people
                if demand_households is not None:
                    shelter_demand_households += demand_households
                shelter_details.append({
                    **shelter,
                    "demand_population": demand_people,
                    "demand_households": demand_households,
                    "excluded_from_current_demand": excluded_from_current_demand,
                    "items": shelter_items,
                })

            if has_shelter_population:
                area_demand_population = shelter_demand_population
                area_demand_households = shelter_demand_households
                area_demand_basis = "shelter_occupancy"
                area_demand_basis_detail = (
                    f"Summed from {shelter_occupied_population:,} occupants across "
                    f"{len(shelters)} verified shelters; temporarily closed shelters "
                    "are excluded. Impact-report population is not added to avoid "
                    "double-counting."
                )
            elif impact_state == "estimate":
                report_people = int(math.ceil(
                    impact_people * params["coverage_pct"] / 100.0
                ))
                area_demand_population = report_people
                area_demand_households = (
                    int(math.ceil(report_people / params["household_size"]))
                    if report_people else 0
                )
                area_demand_basis = "impact_report"
                area_demand_basis_detail = (
                    f"No occupied population in verified shelters; using impact "
                    f"report {latest['statistics_date']} ({latest['verification_status']})."
                )
            elif shelter_state == "incomplete":
                area_demand_population = None
                area_demand_households = None
                area_demand_basis = "incomplete_shelter_data"
                area_demand_basis_detail = (
                    "Verified shelter occupancy is incomplete and no usable "
                    "impact report is available; demand is not estimated."
                )
            elif impact_state == "verified_zero" or shelter_state == "verified_zero":
                area_demand_population = 0
                area_demand_households = 0
                area_demand_basis = "verified_zero"
                area_demand_basis_detail = (
                    "A verified source records 0 people needing support, so "
                    "estimated demand is 0."
                )
            elif impact_state in ("invalid", "unverified_zero"):
                area_demand_population = None
                area_demand_households = None
                area_demand_basis = "invalid_population_data"
                area_demand_basis_detail = (
                    "The impact report has an invalid or unverified zero "
                    "population value, so demand is not estimated."
                )
            else:
                area_demand_population = None
                area_demand_households = None
                area_demand_basis = "missing_population_source"
                area_demand_basis_detail = (
                    "Population information is missing (no impact report and "
                    "no open shelter with recorded occupants), so demand is "
                    "not estimated. It is not treated as zero."
                )

            items, shortages = [], 0
            for norm in NORMS:
                matched = inventory_by_norm[norm["key"]]
                ambiguous = ambiguous_inventory_by_norm[norm["key"]]
                entry = {"key": norm["key"], "label": norm["label"],
                         "rule": norm["rule"], "source": norm["source"]}

                required = (
                    (
                        shelter_demand_by_key[norm["key"]]
                        if has_shelter_population
                        else int(math.ceil(required_quantity(
                            norm, area_demand_population, area_demand_households,
                            params["days"]
                        )))
                    )
                    if area_demand_population is not None else None
                )
                entry.update(required=required, unit=norm["display_unit"])

                if disaster_id is None:
                    entry.update(
                        available=None, pending_commitments=None,
                        active_commitments=None, incoming_commitments=None,
                        effective_available=None,
                        minimum_stock=None, net_available=None,
                        shortfall=None, transferable_surplus=None,
                        status="select_disaster",
                    )
                    items.append(entry)
                    continue

                if ambiguous:
                    entry.update(
                        available=None, pending_commitments=None,
                        active_commitments=None, incoming_commitments=None,
                        effective_available=None,
                        minimum_stock=None, net_available=None,
                        shortfall=None, transferable_surplus=None,
                        status="ambiguous_inventory",
                    )
                    items.append(entry)
                    continue

                if not matched:
                    entry.update(
                        available=None, pending_commitments=None,
                        active_commitments=None, incoming_commitments=None,
                        effective_available=None,
                        minimum_stock=None, net_available=None,
                        shortfall=None, transferable_surplus=None,
                        status="inventory_missing",
                    )
                    items.append(entry)
                    continue

                usable = [
                    item for item in matched
                    if str(item["unit"]).strip().lower() in norm["units"]
                ]
                if len(usable) != len(matched):
                    entry.update(
                        available=None, pending_commitments=None,
                        minimum_stock=None, net_available=None,
                        shortfall=None, transferable_surplus=None,
                        inventory_unit=", ".join(sorted({
                            str(item["unit"]) for item in matched
                        })),
                        status="unit_mismatch",
                    )
                    items.append(entry)
                    continue

                available = sum(max(0.0, num(item["available"])) for item in usable)
                pending = sum(
                    pending_allocations.get(item["resource_id"], 0.0)
                    for item in usable
                )
                active = sum(
                    reservations.get(item["resource_id"], 0.0)
                    for item in usable
                )
                minimum_stock = sum(
                    max(0.0, num(item["minimum_stock"])) for item in usable
                )
                incoming = incoming_allocations.get((area, norm["key"]), 0.0)
                net_available = max(0.0, available - active)
                effective_available = net_available + incoming
                entry.update(
                    unit=usable[0]["unit"],
                    available=available,
                    pending_commitments=pending,
                    active_commitments=active,
                    incoming_commitments=incoming,
                    effective_available=effective_available,
                    minimum_stock=minimum_stock,
                    net_available=net_available,
                )

                if required is None:
                    entry.update(
                        shortfall=None, transferable_surplus=None,
                        status="no_population_data",
                    )
                    items.append(entry)
                    continue

                shortfall = max(0.0, required - effective_available)
                transferable_surplus = max(
                    0.0, net_available - required - minimum_stock
                )
                entry.update(
                    shortfall=shortfall,
                    transferable_surplus=transferable_surplus,
                    status=(
                        "shortage" if shortfall > 0
                        else "potential_surplus" if transferable_surplus > 0
                        else "sufficient"
                    ),
                )
                entry["source_resource_options"] = [
                    {
                        "resource_id": item["resource_id"],
                        "resource_name": item["resource_name"],
                        "unit": item["unit"],
                        "max_transferable": round(min(
                            transferable_surplus,
                            max(
                                0.0,
                                num(item["available"])
                                - reservations.get(item["resource_id"], 0.0)
                                - max(0.0, num(item["minimum_stock"]))
                            ),
                        ), 2),
                    }
                    for item in usable
                    if min(
                        transferable_surplus,
                        max(
                            0.0,
                            num(item["available"])
                            - reservations.get(item["resource_id"], 0.0)
                            - max(0.0, num(item["minimum_stock"]))
                        ),
                    ) > 0
                ]
                if entry["status"] == "shortage":
                    shortages += 1
                if norm["basis"] == "person_day" and net_available and area_demand_population:
                    entry["days_of_cover"] = round(
                        net_available / (area_demand_population * norm["rate"]), 1)
                items.append(entry)

            not_estimated = [
                {"resource_name": i["resource_name"], "available": i["available"],
                 "unit": i["unit"], "stock_status": i["stock_status"]}
                for i in not_estimated_items
            ]

            ratios = [e["shortfall"] / e["required"] for e in items
                      if e.get("required") and e.get("status") == "shortage"]
            rows.append({
                "disaster_id": p["disaster_id"],
                "disaster_type": p["disaster_type"],
                "area_id": area, "area_name": p["area_name"],
                "district": p["district"],
                "people": people, "households": households,
                "population_basis": basis, "population_basis_detail": basis_detail,
                "shelter_count": len(shelter_details),
                "shelter_occupied_population": shelter_occupied_population,
                "area_demand_population": area_demand_population,
                "area_demand_households": area_demand_households,
                "area_demand_basis": area_demand_basis,
                "area_demand_basis_detail": area_demand_basis_detail,
                "population_state": POPULATION_STATE_BY_BASIS[area_demand_basis],
                "comparisons_unavailable": sum(
                    1 for entry in items
                    if entry.get("status") == "no_population_data"
                ),
                "shelters": shelter_details,
                "shelter_warnings": shelter_warnings.get(area, []),
                "items": items, "shortage_items": shortages,
                "worst_shortfall_ratio": round(max(ratios), 3) if ratios else 0,
                "not_estimated": not_estimated,
            })

        rows.sort(key=lambda r: (-r["shortage_items"], -r["worst_shortfall_ratio"]))
        for rank, row in enumerate(rows, start=1):
            row["priority_rank"] = rank if row["shortage_items"] else None

        recommendation_result = build_redistribution_recommendations(
            rows, disaster_id
        )
        usable_states = {"available", "verified_zero"}
        missing_areas = [
            {
                "area_id": row["area_id"], "area_name": row["area_name"],
                "population_state": row["population_state"],
                "comparisons_unavailable": row["comparisons_unavailable"],
            }
            for row in rows if row["population_state"] not in usable_states
        ]
        population_coverage = {
            "areas_total": len(rows),
            "areas_with_population": len(rows) - len(missing_areas),
            "areas_without_population": missing_areas,
            "comparisons_unavailable": sum(
                row["comparisons_unavailable"] for row in rows
            ),
        }

        return jsonify({
            "success": True, "data": rows,
            "population_coverage": population_coverage,
            "recommendations": recommendation_result["recommendations"],
            "recommendation_status": recommendation_result["status"],
            "recommendation_message": recommendation_result["message"],
            "recommendation_reasons": recommendation_result["reasons"],
            "recommendation_matching_order": recommendation_result["matching_order"],
            "warnings": [
                f"{len(all_pairs) - len(pairs)} disaster-area link(s) were "
                "excluded because their location type was not a recognized "
                "geographical area."
            ] if len(all_pairs) != len(pairs) else [],
            "method": {
                "type": "rule_based_baseline", "trained_model": False,
                "notice": FORECAST_NOTICE, "parameters": params,
                "inventory_comparison_enabled": disaster_id is not None,
                "inventory_comparison_notice": (
                    None if disaster_id is not None else
                    "Select one disaster to compare area inventory. "
                    "The same stock may serve multiple open disasters."
                ),
                "norms": [{k: n[k] for k in ("label", "rule", "source")} for n in NORMS],
                "not_estimated": "Medicines and first-aid kits have no "
                                 "per-person norm here, so only current stock "
                                 "is shown for them.",
            },
        })
    except Exception:
        logging.exception("Demand forecast failed")
        return fail("Unable to calculate the baseline estimate.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- AI models
#
# Models are trained OFFLINE with  python ml/train_model.py  (see ml/README).
# Nothing here trains anything: it loads the saved model + model card, shows
# its real test metrics, and scores inputs that a user types in.

MODEL_DIR = Path(__file__).resolve().parent.parent / "ml_models"
RISK_BANDS = [(0.25, "low"), (0.5, "medium"), (0.75, "high"), (1.01, "critical")]
RISK_ENUM = {"low", "medium", "high", "critical"}
RISK_TYPE_CODES = {"FL", "TC", "EQ", "ST", "DR", "FF", "LS", "EP", "HT", "CW"}
RISK_NEARBY_RADIUS_KM = 100
_model_cache = {}


def read_card(name):
    path = MODEL_DIR / f"{name}_model.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logging.exception("Unreadable model card %s", path)
        return None


def load_model(name):
    path = MODEL_DIR / f"{name}_model.joblib"
    if not path.is_file():
        return None
    stamp = path.stat().st_mtime
    cached = _model_cache.get(name)
    if cached and cached[0] == stamp:
        return cached[1]
    import joblib                      # imported here so the API runs without it
    model = joblib.load(path)
    _model_cache[name] = (stamp, model)
    return model


def card_summary(card):
    data = card["data"]
    return {
        "version": card["version"], "task": card["task"], "algorithm": card["algorithm"],
        "target": card["target"], "trained_at": card["trained_at"],
        "classes": card.get("classes"), "features": card["features"],
        "feature_stats": card["feature_stats"],
        "feature_importance": card["feature_importance"],
        "test_metrics": card["test_metrics"], "test_baseline": card["test_baseline"],
        "split": card["split"], "limitations": card["limitations"],
        "data": {k: data[k] for k in ("file", "source", "licence", "synthetic", "rows_used",
                                      "train_rows", "test_rows")},
    }


@analytics_bp.route("/analytics/model-status", methods=["GET"])
def model_status():
    out = {}
    for name in ("risk", "demand"):
        card = read_card(name)
        out[name] = {"trained": False} if card is None else {"trained": True, **card_summary(card)}
    return jsonify({
        "success": True, "models": out,
        "note": "A model is shown as trained only if a saved model file and its "
                "model card exist. Metrics are from the held-out test rows of the "
                "dataset it was trained on.",
        "demand_serving": "The Resource demand tab keeps using the baseline estimate. "
                          "The demand model is an early model trained on real ASDMA Assam "
                          "flood-relief records (54 district-days); it is shown as a comparison.",
    })


DEMAND_FEATURES = {"log10_people_affected", "log10_people_in_camps", "log10_relief_centres"}
# Item ratios observed in the same ASDMA reports (per quintal = 100 kg of rice)
DEMAND_RATIOS = {"dal_kg": 0.182 * 100, "salt_kg": 0.054 * 100, "mustard_oil_litres": 5.35}
DEMAND_MEDIAN_KG_PER_AFFECTED = 0.56


@analytics_bp.route("/analytics/demand-estimate", methods=["POST"])
def demand_estimate():
    """Score the demand model (rice issued per district-day, from ASDMA flood reports)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail("Send a JSON object.")
    card = read_card("demand")
    if card is None:
        return fail("No trained demand model is installed. Train one with ml/train_model.py.", 404)
    if set(card["features"]) != DEMAND_FEATURES:
        return fail("The installed demand model uses different input columns than this "
                    "screen supports; the endpoint must be updated for it.", 409)
    try:
        model = load_model("demand")
    except ImportError:
        return fail("scikit-learn and joblib must be installed on the server.", 503)
    except Exception:
        logging.exception("Could not load demand model")
        return fail("The demand model file could not be loaded. If scikit-learn was "
                    "upgraded, retrain it with ml/train_model.py.", 500)

    def number(name, low, high):
        try:
            value = float(data.get(name))
        except (TypeError, ValueError):
            return None, fail(f"{name} must be a number.")
        if not math.isfinite(value) or not low <= value <= high:
            return None, fail(f"{name} must be between {low} and {high}.")
        return value, None

    affected, e = number("affected_population", 1, 100_000_000)
    if e: return e
    in_camps, e = number("people_in_camps", 0, 100_000_000)
    if e: return e
    centres, e = number("relief_centres", 1, 100_000)
    if e: return e
    if in_camps > affected:
        return fail("people_in_camps cannot be larger than affected_population.")

    row = {"log10_people_affected": math.log10(1 + affected),
           "log10_people_in_camps": math.log10(1 + in_camps),
           "log10_relief_centres": math.log10(1 + centres)}
    import pandas as pd
    pred = float(model.predict(pd.DataFrame([row], columns=card["features"]))[0])
    kg = max(0.0, 10 ** pred)
    warnings = []
    st = card["feature_stats"]
    for key, label in (("log10_people_affected", "people affected"),
                       ("log10_people_in_camps", "people in camps"),
                       ("log10_relief_centres", "relief centres")):
        if not st[key]["min"] - 1e-9 <= row[key] <= st[key]["max"] + 1e-9:
            lo, hi = 10 ** st[key]["min"] - 1, 10 ** st[key]["max"] - 1
            warnings.append(f"{label} is outside the range seen in training "
                            f"({lo:,.0f} to {hi:,.0f}); treat the estimate with extra caution.")
    quintal = kg / 100
    return jsonify({"success": True, "data": {
        "model_version": card["version"],
        "rice_kg": int(round(kg)), "rice_quintal": round(quintal, 1),
        "rice_kg_per_affected_person": round(kg / affected, 3),
        "typical_range_factor": 2.9,
        "items": {k: round(v * quintal, 1) for k, v in DEMAND_RATIOS.items()},
        "observed_median_kg_per_affected_person": DEMAND_MEDIAN_KG_PER_AFFECTED,
        "synthetic_data": bool(card["data"]["synthetic"]), "warnings": warnings,
        "notice": "Estimate of the relief ration issued for one district in one day, learned "
                  "from 54 district-days in Assam flood reports (ASDMA, 2023-24). Typically "
                  "off by up to about 3 times either way. Planning aid only, not a confirmed need.",
    }})


def risk_level_for(card, prediction):
    """-> (score 0..1 or None, level or None)"""
    if card["task"] == "classification":
        classes = card["classes"] or []
        if len(classes) != 2:
            label = classes[int(prediction)] if classes else None
            return None, label if label in RISK_ENUM else None
        score = float(prediction)
    else:
        rng = card.get("target_range") or {"min": 0, "max": 1}
        span = (rng["max"] - rng["min"]) or 1.0
        score = min(1.0, max(0.0, (float(prediction) - rng["min"]) / span))
    for limit, level in RISK_BANDS:
        if score < limit:
            return score, level
    return score, "critical"


def risk_type_code(disaster_type):
    value = str(disaster_type or "").strip().lower()
    if "flash flood" in value:
        return "FF"
    if "flood" in value:
        return "FL"
    if any(term in value for term in ("cyclone", "hurricane", "typhoon")):
        return "TC"
    if "earthquake" in value:
        return "EQ"
    if "storm" in value:
        return "ST"
    if "drought" in value:
        return "DR"
    if "landslide" in value:
        return "LS"
    if any(term in value for term in ("epidemic", "pandemic")):
        return "EP"
    if "heat" in value:
        return "HT"
    if "cold" in value:
        return "CW"
    return None


def valid_coordinates(area):
    try:
        latitude = float(area["latitude"])
        longitude = float(area["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not math.isfinite(latitude) or not -90 <= latitude <= 90
        or not math.isfinite(longitude) or not -180 <= longitude <= 180
    ):
        return None
    return latitude, longitude


def distance_km(first, second):
    # Haversine distance between latitude/longitude pairs in degrees.
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    lat_delta = lat2 - lat1
    lon_delta = lon2 - lon1
    haversine = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(lon_delta / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(haversine)))


def risk_model_row(card, area):
    features = card["features"]
    type_features = {
        feature[5:]: feature
        for feature in features
        if feature.startswith("type_")
    }
    supported = {"latitude", "longitude", "month"} | {
        f"type_{code}" for code in RISK_TYPE_CODES
    }
    unsupported = [feature for feature in features if feature not in supported]
    if unsupported:
        return None, "The installed risk model has inputs that cannot be filled from disaster records."

    coordinates = valid_coordinates(area)
    if coordinates is None:
        return None, "coordinates"
    latitude, longitude = coordinates

    incident_date = area.get("incident_date")
    month = incident_date.month if hasattr(incident_date, "month") else date.today().month
    code = risk_type_code(area["disaster_type"])
    if type_features and code is None:
        return None, "disaster_type"

    values = {}
    for feature in features:
        if feature == "latitude":
            values[feature] = latitude
        elif feature == "longitude":
            values[feature] = longitude
        elif feature == "month":
            values[feature] = month
        else:
            values[feature] = int(feature == f"type_{code}")
    return values, None


@analytics_bp.route("/analytics/risk-area-predictions", methods=["GET"])
def risk_area_predictions():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error

    card = read_card("risk")
    if card is None:
        return fail("No trained risk model is installed.", 404)
    try:
        model = load_model("risk")
    except ImportError:
        return fail("scikit-learn and joblib must be installed on the server.", 503)
    except Exception:
        logging.exception("Could not load risk model")
        return fail("The risk model file could not be loaded. Retrain it with ml/train_model.py.", 500)
    if model is None:
        return fail("No trained risk model is installed.", 404)

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            query = """
                SELECT d.disaster_id, d.disaster_type, d.incident_date,
                       d.status, da.location_id AS area_id,
                       a.location_name AS area_name, a.district,
                       a.location_type,
                       COALESCE(a.latitude, d.latitude) AS latitude,
                       COALESCE(a.longitude, d.longitude) AS longitude
                FROM disaster_areas AS da
                INNER JOIN disasters AS d ON d.disaster_id = da.disaster_id
                INNER JOIN locations AS a ON a.location_id = da.location_id
                WHERE d.status IN (%s, %s, %s)
            """
            params = list(OPEN_DISASTER_STATUSES)
            if disaster_id is not None:
                query += " AND d.disaster_id = %s"
                params.append(disaster_id)
            query += " ORDER BY d.disaster_id DESC, a.location_name"
            cursor.execute(query, tuple(params))
            areas = [
                area for area in cursor.fetchall()
                if (
                    pair_allowed(area["disaster_id"], area["area_id"])
                    and category_of(area["location_type"]) == "geographical"
                )
            ]
            cursor.execute("""
                SELECT location_id AS area_id, location_name AS area_name,
                       district, latitude, longitude, location_type
                FROM locations
            """)
            locations = cursor.fetchall()

        current_scope = scope.current()
        nearby_locations = {}
        for location in locations:
            if category_of(location["location_type"]) != "geographical":
                continue
            if current_scope is not None and location["area_id"] not in current_scope.areas:
                continue
            coordinates = valid_coordinates(location)
            if coordinates is None:
                continue
            nearby_locations[location["area_id"]] = {
                **location,
                "latitude": coordinates[0],
                "longitude": coordinates[1],
            }

        if card.get("task") == "classification":
            classes = [str(label) for label in (card.get("classes") or [])]
            positive_label = str(card.get("positive_label") or "")
            if len(classes) != 2 or positive_label not in classes or not hasattr(model, "predict_proba"):
                return fail("The installed risk model cannot produce a severe-event probability.", 409)
            positive_index = classes.index(positive_label)
        elif card.get("task") != "regression":
            return fail("The installed risk model has an unsupported prediction task.", 409)

        try:
            import pandas as pd
        except ImportError:
            return fail("pandas and NumPy must be installed on the server.", 503)

        targets = {}
        excluded = {"coordinates": 0, "disaster_type": 0}
        areas_by_disaster = {}
        for area in areas:
            areas_by_disaster.setdefault(area["disaster_id"], []).append(area)

        for disaster_id, affected_areas in areas_by_disaster.items():
            source_coordinates = {}
            disaster_locations = dict(nearby_locations)
            for area in affected_areas:
                coordinates = valid_coordinates(area)
                if coordinates is None:
                    excluded["coordinates"] += 1
                    continue
                source_coordinates[area["area_id"]] = coordinates
                disaster_locations[area["area_id"]] = {
                    **disaster_locations.get(area["area_id"], {}),
                    **area,
                    "latitude": coordinates[0],
                    "longitude": coordinates[1],
                }

            if not source_coordinates:
                continue

            affected_ids = set(source_coordinates)
            disaster_type = affected_areas[0]["disaster_type"]
            incident_date = affected_areas[0]["incident_date"]
            for location in disaster_locations.values():
                coordinates = valid_coordinates(location)
                if coordinates is None:
                    continue
                is_affected = location["area_id"] in affected_ids
                if is_affected:
                    distance = 0.0
                else:
                    distance = min(
                        distance_km(coordinates, source)
                        for source in source_coordinates.values()
                    )
                if distance > RISK_NEARBY_RADIUS_KM:
                    continue

                target = {
                    "disaster_id": disaster_id,
                    "disaster_type": disaster_type,
                    "incident_date": incident_date,
                    "area_id": location["area_id"],
                    "area_name": location["area_name"],
                    "district": location["district"],
                    "latitude": coordinates[0],
                    "longitude": coordinates[1],
                    "area_relation": "Affected" if is_affected else "Nearby",
                    "distance_km": round(distance, 1),
                }
                key = (disaster_id, location["area_id"])
                previous = targets.get(key)
                if previous is None or target["distance_km"] < previous["distance_km"]:
                    targets[key] = target

        score_rows = []
        for target in targets.values():
            values, reason = risk_model_row(card, target)
            if reason:
                if reason not in excluded:
                    return fail(reason, 409)
                excluded[reason] += 1
                continue
            score_rows.append((target, values))

        predictions = []
        if score_rows:
            frame = pd.DataFrame(
                [values for _, values in score_rows],
                columns=card["features"],
            )
            if card["task"] == "classification":
                probabilities = model.predict_proba(frame)
                if positive_index >= probabilities.shape[1]:
                    return fail("The risk model output does not match its model card.", 500)
                scores = probabilities[:, positive_index]
            else:
                scores = model.predict(frame)

            for (target, _), prediction in zip(score_rows, scores):
                if card["task"] == "classification":
                    score = float(prediction)
                    _, level = risk_level_for(card, score)
                else:
                    score, level = risk_level_for(card, float(prediction))
                if score is None or level not in RISK_ENUM:
                    continue
                predictions.append({
                    "disaster_id": target["disaster_id"],
                    "disaster_type": target["disaster_type"],
                    "area_id": target["area_id"],
                    "area_name": target["area_name"],
                    "district": target["district"],
                    "area_relation": target["area_relation"],
                    "distance_km": target["distance_km"],
                    "risk_level": level,
                    "risk_score": round(score, 4),
                })

        predictions.sort(key=lambda item: (-item["risk_score"], item["area_name"]))
        return jsonify({
            "success": True,
            "data": predictions,
            "excluded": excluded,
            "notice": (
                f"Predictions include affected and nearby geographical areas within "
                f"{RISK_NEARBY_RADIUS_KM} km. They use recorded coordinates, disaster "
                "type, and incident month (or the current month when no date is "
                "recorded). They estimate severity risk, not the number of people affected."
            ),
        })
    except Exception:
        logging.exception("Could not calculate automatic risk predictions")
        return fail("Unable to calculate automatic risk predictions.", 500)
    finally:
        if connection:
            connection.close()


@analytics_bp.route("/analytics/risk-score", methods=["POST"])
def risk_score():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("features"), dict):
        return fail("Send JSON with a 'features' object.")

    card = read_card("risk")
    if card is None:
        return fail("No trained risk model is installed. Train one with ml/train_model.py.", 404)
    try:
        model = load_model("risk")
    except ImportError:
        return fail("scikit-learn and joblib must be installed on the server.", 503)
    except Exception:
        logging.exception("Could not load risk model")
        return fail("The risk model file could not be loaded. If scikit-learn was upgraded, retrain it with ml/train_model.py.", 500)

    values, warnings = [], []
    for name in card["features"]:
        raw = data["features"].get(name)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return fail(f"'{name}' must be a number.")
        if not math.isfinite(value):
            return fail(f"'{name}' must be a finite number.")
        st = card["feature_stats"][name]
        span = (st["max"] - st["min"]) or 1.0
        if value < st["min"] - 0.5 * span or value > st["max"] + 0.5 * span:
            warnings.append(f"{name} is far outside the range the model was trained on "
                            f"({st['min']} to {st['max']}); treat the result with extra caution.")
        values.append(value)

    import pandas as pd                # named columns, as used when training
    row = pd.DataFrame([values], columns=card["features"])
    if card["task"] == "classification" and len(card["classes"] or []) == 2:
        prediction = float(model.predict_proba(row)[0][1])
    else:
        prediction = float(model.predict(row)[0])
        if card["task"] == "classification":
            prediction = int(prediction)
    score, level = risk_level_for(card, prediction)

    factors = []
    for name, value in zip(card["features"], values):
        st = card["feature_stats"][name]
        z = (value - st["mean"]) / (st["std"] or 1.0)
        weight = card["feature_importance"].get(name, 0)
        factors.append({"feature": name, "value": value, "typical": st["mean"],
                        "direction": "above typical" if z > 0 else "below typical",
                        "influence": round(weight * abs(z), 4)})
    factors.sort(key=lambda f: -f["influence"])
    top = factors[:3]

    synthetic = bool(card["data"]["synthetic"])
    result = {
        "score": None if score is None else round(score, 4),
        "level": level, "model_version": card["version"],
        "synthetic_data": synthetic,
        "top_factors": top, "warnings": warnings,
        "notice": "Model estimate from the values you entered. Not a confirmed outcome."
                  + (" Trained on SYNTHETIC data: no real-world accuracy." if synthetic else ""),
    }

    saved_id = None
    if data.get("save"):
        if level not in RISK_ENUM or score is None:
            return fail("This model's output cannot be saved as a risk level.")
        try:
            location_id = int(data.get("location_id"))
        except (TypeError, ValueError):
            return fail("location_id is required to save a prediction.")
        disaster_type = str(data.get("disaster_type") or "").strip()[:60]
        if not disaster_type:
            return fail("disaster_type is required to save a prediction.")
        disaster_id = data.get("disaster_id")
        try:
            disaster_id = None if disaster_id in (None, "") else int(disaster_id)
        except (TypeError, ValueError):
            return fail("disaster_id must be a number.")

        version = card["version"] + ("-SYNTHETIC" if synthetic else "")
        summary = ("Model estimate from entered values. Main factors: "
                   + "; ".join(f"{f['feature']} {f['direction']}" for f in top)
                   + ". Not a confirmed outcome."
                   + (" SYNTHETIC training data." if synthetic else ""))
        connection = None
        try:
            connection = get_db_connection()
            with connection.cursor() as cursor:
                cursor.execute("SELECT location_id FROM locations WHERE location_id = %s",
                               (location_id,))
                if not cursor.fetchone():
                    return fail("Location not found.", 404)
                cursor.execute(
                    "INSERT INTO risk_predictions (location_id, disaster_id, disaster_type, "
                    "risk_level, risk_score, model_version, factors_summary) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (location_id, disaster_id, disaster_type, level,
                     round(score * 100, 2), version, summary))
                saved_id = cursor.lastrowid
            connection.commit()
        except Exception:
            if connection:
                connection.rollback()
            logging.exception("Could not save prediction")
            return fail("Unable to save the prediction.", 500)
        finally:
            if connection:
                connection.close()
        result["saved_prediction_id"] = saved_id

    return jsonify({"success": True, "data": result})
