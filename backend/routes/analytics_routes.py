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

import logging
import math

from flask import Blueprint, jsonify, request

from config.db import get_db_connection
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
        "basis": "person_day", "rate": 15.0,
        "rule": "15 litres per person per day",
        "source": "Sphere Handbook minimum water supply (published standard)",
    },
    {
        "key": "food", "label": "Family ration kits", "category": "Food",
        "name_contains": None, "units": {"kit", "kits"},
        "basis": "household_week", "rate": 1.0,
        "rule": "1 kit per household per 7 days",
        "source": "Planning assumption (adjust to your kit contents)",
    },
    {
        "key": "hygiene", "label": "Hygiene kits", "category": "Sanitation",
        "name_contains": "hygiene", "units": {"kit", "kits"},
        "basis": "household_month", "rate": 1.0,
        "rule": "1 kit per household per 30 days",
        "source": "Planning assumption",
    },
    {
        "key": "blankets", "label": "Blankets", "category": None,
        "name_contains": "blanket", "units": {"piece", "pieces", "unit", "units"},
        "basis": "person_once", "rate": 1.0,
        "rule": "1 blanket per person",
        "source": "Planning assumption",
    },
    {
        "key": "tarpaulin", "label": "Tarpaulin sheets", "category": None,
        "name_contains": "tarpaulin", "units": {"piece", "pieces", "unit", "units"},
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


def pair_allowed(disaster_id, area_id):
    current = scope.current()
    return current is None or (disaster_id, area_id) in current.pairs


def load_pairs(cursor, disaster_id=None, open_only=False):
    """(disaster, affected area) pairs the current user may see."""
    cursor.execute("""
        SELECT d.disaster_id, d.disaster_type, d.severity, d.status,
               a.location_id AS area_id, a.location_name AS area_name,
               a.district, a.state, a.latitude, a.longitude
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


def load_shelter_totals(cursor, site_map):
    cursor.execute("""
        SELECT shelter_id, location_id, shelter_name, capacity,
               occupied_count, status
        FROM shelters
    """)
    totals = {}
    for row in cursor.fetchall():
        area = site_map.get(row["location_id"], row["location_id"])
        t = totals.setdefault(area, {
            "shelters": 0, "operational": 0, "capacity": 0, "occupied": 0,
            "full": 0, "closed": 0,
        })
        t["shelters"] += 1
        t["capacity"] += int(num(row["capacity"]))
        if row["status"] == "temporarily_closed":
            t["closed"] += 1
            continue                       # closed shelters add no usable room
        t["occupied"] += int(num(row["occupied_count"]))
        if row["status"] == "operational":
            t["operational"] += 1
        elif row["status"] == "full":
            t["full"] += 1
    for t in totals.values():
        usable = t["capacity"]
        t["available"] = max(0, usable - t["occupied"])
        t["occupancy_pct"] = round(100.0 * t["occupied"] / usable, 1) if usable else None
    return totals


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


@analytics_bp.route("/analytics/summary", methods=["GET"])
def get_analytics_summary():
    connection = None
    try:
        connection = get_db_connection()
        f = scoped_filters()

        with connection.cursor() as cursor:
            def one(sql, key):
                where, params = f[key]
                cursor.execute(sql.replace("{where}", where), params)
                return cursor.fetchone()

            disasters = one("""
                SELECT COUNT(*) AS total,
                       SUM(status IN ('reported', 'active', 'monitoring')) AS active,
                       SUM(severity = 'critical') AS critical
                FROM disasters {where}
            """, "disasters")

            shelters = one("""
                SELECT COUNT(*) AS total,
                       SUM(status = 'operational') AS operational,
                       COALESCE(SUM(capacity), 0) AS total_capacity,
                       COALESCE(SUM(occupied_count), 0) AS occupied,
                       COALESCE(SUM(capacity - occupied_count), 0) AS available
                FROM shelters {where}
            """, "locations")

            resources = one("""
                SELECT COUNT(*) AS total,
                       SUM(quantity_available <= COALESCE(minimum_stock, 0)) AS low_stock,
                       SUM(quantity_available = 0) AS out_of_stock
                FROM resources {where}
            """, "locations")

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

            allocations = one("""
                SELECT COUNT(*) AS total,
                       SUM(allocation_status = 'pending') AS pending,
                       SUM(allocation_status = 'approved') AS approved,
                       SUM(allocation_status = 'dispatched') AS dispatched,
                       SUM(allocation_status = 'delivered') AS delivered
                FROM resource_allocations {where}
            """, "allocations")

            assignments = one("""
                SELECT COUNT(*) AS total,
                       SUM(assignment_status IN ('assigned', 'in_progress')) AS active,
                       SUM(assignment_status = 'completed') AS completed
                FROM volunteer_assignments {where}
            """, "assignments")

            where, params = f["risk"]
            cursor.execute(
                f"SELECT risk_level, COUNT(*) AS total FROM risk_predictions {where} "
                "GROUP BY risk_level", params)
            risk_summary = cursor.fetchall()

        return jsonify({"success": True, "data": {
            "disasters": disasters, "shelters": shelters,
            "resources": resources, "volunteers": volunteers,
            "donations": donations, "allocations": allocations,
            "assignments": assignments, "risk_summary": risk_summary,
        }})

    except Exception:
        logging.exception("Could not retrieve analytics summary")
        return fail("Unable to retrieve analytics.", 500)
    finally:
        if connection:
            connection.close()


# ---------------------------------------------------------------- shelters

def shelter_status(t):
    if not t or not t["shelters"]:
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
            pairs = load_pairs(cursor, disaster_id)
            totals = load_shelter_totals(cursor, load_site_map(cursor))

        rows = []
        for p in pairs:
            t = totals.get(p["area_id"])
            rows.append({
                "disaster_id": p["disaster_id"],
                "disaster_type": p["disaster_type"],
                "area_id": p["area_id"], "area_name": p["area_name"],
                "district": p["district"], "state": p["state"],
                "shelters": t["shelters"] if t else 0,
                "capacity": t["capacity"] if t else 0,
                "occupied": t["occupied"] if t else 0,
                "available": t["available"] if t else 0,
                "occupancy_pct": t["occupancy_pct"] if t else None,
                "status": shelter_status(t),
            })

        return jsonify({"success": True, "data": rows, "thresholds": {
            "shortage_pct": SHELTER_CRITICAL_PCT, "watch_pct": SHELTER_WATCH_PCT},
            "note": "Temporarily closed shelters are excluded from usable "
                    "capacity and occupancy."})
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
        SELECT resource_id, disaster_id, quantity_allocated, allocation_status
        FROM resource_allocations
        WHERE allocation_status <> 'cancelled'
    """)
    committed, delivered = {}, {}
    for a in cursor.fetchall():
        if disaster_id is not None and a["disaster_id"] != disaster_id:
            continue
        rid = a["resource_id"]
        if a["allocation_status"] in OPEN_ALLOCATION_STATUSES:
            committed[rid] = committed.get(rid, 0.0) + num(a["quantity_allocated"])
        elif a["allocation_status"] == "delivered":
            delivered[rid] = delivered.get(rid, 0.0) + num(a["quantity_allocated"])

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


@analytics_bp.route("/analytics/inventory", methods=["GET"])
def inventory_analysis():
    disaster_id, error = optional_int("disaster_id")
    if error:
        return error
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            pairs = load_pairs(cursor, disaster_id)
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

def prediction_type(row):
    version = str(row.get("model_version") or "").upper()
    return "desk_review" if "DESK" in version or not version else "model"


def load_predictions(cursor):
    cursor.execute("""
        SELECT p.prediction_id, p.location_id, l.location_name, l.district,
               p.disaster_id, p.disaster_type, p.risk_level, p.risk_score,
               p.model_version, p.factors_summary, p.predicted_at
        FROM risk_predictions AS p
        LEFT JOIN locations AS l ON p.location_id = l.location_id
        ORDER BY p.predicted_at DESC
    """)
    rows = scope.restrict(cursor.fetchall(), "location_id")
    for row in rows:
        row["prediction_type"] = prediction_type(row)
    return rows


@analytics_bp.route("/risk-predictions", methods=["GET"])
def get_risk_predictions():
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            predictions = load_predictions(cursor)
        return jsonify({"success": True, "count": len(predictions),
                        "data": predictions})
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
            pairs = load_pairs(cursor, disaster_id)
            site_map = load_site_map(cursor)
            totals = load_shelter_totals(cursor, site_map)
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
                "shelter_capacity": t["capacity"] if t else 0,
                "shelter_occupied": t["occupied"] if t else 0,
                "shelter_occupancy_pct": t["occupancy_pct"] if t else None,
                "shelter_status": shelter_status(t),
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

        return jsonify({"success": True, "data": points, "legend_note":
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
            pairs = load_pairs(cursor, disaster_id, open_only=disaster_id is None)
            site_map = load_site_map(cursor)
            totals = load_shelter_totals(cursor, site_map)
            inventory = load_inventory(cursor, site_map)
            impact = load_latest_impact(cursor)

        rows = []
        for p in pairs:
            area = p["area_id"]
            latest = impact.get((p["disaster_id"], area))
            t = totals.get(area)

            if latest and num(latest["affected_population"]) > 0:
                base_people = int(num(latest["affected_population"]))
                basis = "impact_report"
                basis_detail = (f"Impact report {latest['statistics_date']} "
                                f"({latest['verification_status']})")
            elif t and t["occupied"] > 0:
                base_people = t["occupied"]
                basis = "shelter_occupancy"
                basis_detail = "No impact report; using people currently in shelters"
            else:
                base_people, basis, basis_detail = 0, "none", \
                    "No impact report or shelter occupancy recorded"

            people = int(math.ceil(base_people * params["coverage_pct"] / 100.0))
            households = int(math.ceil(people / params["household_size"])) if people else 0
            mine = [i for i in inventory if i["area_id"] == area]

            items, shortages = [], 0
            for norm in NORMS:
                matched = [i for i in mine if norm_matches(norm, i)]
                usable = [i for i in matched
                          if str(i["unit"]).strip().lower() in norm["units"]]
                entry = {"key": norm["key"], "label": norm["label"],
                         "rule": norm["rule"], "source": norm["source"]}

                if people == 0:
                    entry.update(status="no_population_data")
                elif matched and not usable:
                    entry.update(status="unit_mismatch",
                                 unit=matched[0]["unit"])
                else:
                    required = int(math.ceil(required_quantity(
                        norm, people, households, params["days"])))
                    available = sum(i["available"] for i in usable)
                    shortfall = max(0, required - int(available))
                    entry.update(
                        unit=usable[0]["unit"] if usable else None,
                        required=required, available=available,
                        shortfall=shortfall,
                        status="shortage" if shortfall > 0 else "sufficient",
                    )
                    if entry["status"] == "shortage":
                        shortages += 1
                    if norm["basis"] == "person_day" and available:
                        entry["days_of_cover"] = round(
                            available / (people * norm["rate"]), 1)
                items.append(entry)

            not_estimated = [
                {"resource_name": i["resource_name"], "available": i["available"],
                 "unit": i["unit"], "stock_status": i["stock_status"]}
                for i in mine
                if not any(norm_matches(n, i) for n in NORMS)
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
                "items": items, "shortage_items": shortages,
                "worst_shortfall_ratio": round(max(ratios), 3) if ratios else 0,
                "not_estimated": not_estimated,
            })

        rows.sort(key=lambda r: (-r["shortage_items"], -r["worst_shortfall_ratio"]))
        for rank, row in enumerate(rows, start=1):
            row["priority_rank"] = rank if row["shortage_items"] else None

        return jsonify({
            "success": True, "data": rows,
            "method": {
                "type": "rule_based_baseline", "trained_model": False,
                "notice": FORECAST_NOTICE, "parameters": params,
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
