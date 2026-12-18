"""
Assigned scope for NGO / Coordinator users (Module 10).

Admin: unrestricted.  Coordinator / NGO: only the disasters (and optionally
only the affected areas) assigned to them in user_disaster_scope /
user_area_scope.  Operational locations (shelters, camps, home bases) are in
scope when their parent affected area is.

The check runs in the Flask before_request hook, so every API path is
covered, whatever the route does with the IDs.  List routes additionally
call restrict() to drop out-of-scope rows from their responses.
"""

import re

from flask import g, jsonify

RESTRICTED_ROLES = {"coordinator", "ngo"}


class Scope:
    def __init__(self, disasters, pairs, areas, locations):
        self.disasters = disasters      # {disaster_id}
        self.pairs = pairs              # {(disaster_id, area_id)}
        self.areas = areas              # {area_id}
        self.locations = locations      # areas + their child sites


def _in(ids):
    return ",".join(["%s"] * len(ids))


def load_scope(cursor, user_id):
    cursor.execute(
        "SELECT disaster_id FROM user_disaster_scope WHERE user_id = %s",
        (user_id,),
    )
    disasters = {row["disaster_id"] for row in cursor.fetchall()}

    pairs = set()

    if disasters:
        ids = sorted(disasters)

        cursor.execute(
            "SELECT disaster_id, location_id FROM disaster_areas "
            f"WHERE disaster_id IN ({_in(ids)})",
            tuple(ids),
        )
        all_pairs = {(r["disaster_id"], r["location_id"]) for r in cursor.fetchall()}

        cursor.execute(
            "SELECT disaster_id, location_id FROM user_area_scope WHERE user_id = %s",
            (user_id,),
        )
        narrowed = {}
        for r in cursor.fetchall():
            narrowed.setdefault(r["disaster_id"], set()).add(r["location_id"])

        for disaster_id, location_id in all_pairs:
            limit = narrowed.get(disaster_id)
            if limit is None or location_id in limit:
                pairs.add((disaster_id, location_id))

    areas = {location_id for _, location_id in pairs}
    locations = set(areas)

    if areas:
        ids = sorted(areas)
        cursor.execute(
            f"SELECT location_id FROM locations WHERE parent_location_id IN ({_in(ids)})",
            tuple(ids),
        )
        locations.update(r["location_id"] for r in cursor.fetchall())

    return Scope(disasters, pairs, areas, locations)


# ---------------------------------------------------------------- list filtering

def current():
    return getattr(g, "scope", None)


def restrict(rows, key):
    """Drop rows outside the current user's scope (no-op for admin)."""
    scope = current()
    if scope is None:
        return rows

    allowed = scope.disasters if key == "disaster_id" else (
        scope.areas if key == "area_id" else scope.locations
    )
    return [row for row in rows if row.get(key) in allowed]


# ---------------------------------------------------------------- request check

DENY = "You do not have access to that disaster or area."

ENTITY_PATHS = {
    "disasters": ("disaster", None),
    "locations": ("location", None),
    "shelters": ("location", "SELECT location_id AS v FROM shelters WHERE shelter_id = %s"),
    "resources": ("location", "SELECT location_id AS v FROM resources WHERE resource_id = %s"),
    "allocations": ("location", "SELECT COALESCE(dst.parent_location_id, dst.location_id, rl.parent_location_id, rl.location_id) AS v FROM resource_allocations a LEFT JOIN locations dst ON dst.location_id = a.destination_location_id LEFT JOIN resources r ON r.resource_id = a.resource_id LEFT JOIN locations rl ON rl.location_id = r.location_id WHERE a.allocation_id = %s"),
    "volunteers": ("location", "SELECT location_id AS v FROM volunteers WHERE volunteer_id = %s"),
    "volunteer-assignments": ("location", "SELECT COALESCE(vl.parent_location_id, vl.location_id, d.location_id) AS v FROM volunteer_assignments a LEFT JOIN volunteers v ON v.volunteer_id = a.volunteer_id LEFT JOIN locations vl ON vl.location_id = v.location_id LEFT JOIN disasters d ON d.disaster_id = a.disaster_id WHERE a.assignment_id = %s"),
    "donations": ("location", "SELECT location_id AS v FROM donations WHERE donation_id = %s"),
    "occupancy-reports": ("location", "SELECT area_id AS v FROM shelter_occupancy_reports WHERE report_id = %s"),
}

BODY_LOOKUPS = {
    "resource_id": ("location", "SELECT location_id AS v FROM resources WHERE resource_id = %s"),
    "volunteer_id": ("location", "SELECT location_id AS v FROM volunteers WHERE volunteer_id = %s"),
    "donation_id": ("location", "SELECT location_id AS v FROM donations WHERE donation_id = %s"),
    "destination_shelter_id": ("location", "SELECT location_id AS v FROM shelters WHERE shelter_id = %s"),
    "shelter_id": ("location", "SELECT location_id AS v FROM shelters WHERE shelter_id = %s"),
}

BODY_DIRECT = {
    "disaster_id": "disaster",
    "location_id": "location",
    "area_id": "location",
    "destination_location_id": "location",
    "parent_location_id": "area",
}

BODY_LISTS = {"disaster_ids": "disaster", "area_ids": "location"}


def _to_int(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _allowed(scope, kind, value):
    if kind == "disaster":
        return value in scope.disasters
    if kind == "area":
        return value in scope.areas
    return value in scope.locations


def _lookup(cursor, sql, ident):
    cursor.execute(sql, (ident,))
    row = cursor.fetchone()
    return None if row is None else row["v"]


def check_request(cursor, scope, method, path, args, body):
    """Return an error message when the request reaches outside the scope."""

    parts = [p for p in path.split("/") if p]          # ['api', 'shelters', '4']

    # Structural actions stay with the admin.
    if parts[1:2] == ["disasters"]:
        if method == "DELETE":
            return "Only an administrator can delete disasters."

    if parts[1:2] == ["locations"] and method == "DELETE" and len(parts) >= 3 and parts[2].isdigit():
        if int(parts[2]) in scope.areas:
            return "Only an administrator can delete an affected area."

    if parts[1:2] == ["locations"] and method == "POST":
        if not isinstance(body, dict) or _to_int(body.get("parent_location_id")) is None:
            return "Only an administrator can add affected areas."

    # ids in the path
    if len(parts) >= 3 and parts[1] in ENTITY_PATHS and parts[2].isdigit():
        kind, sql = ENTITY_PATHS[parts[1]]
        ident = int(parts[2])
        value = ident if sql is None else _lookup(cursor, sql, ident)
        if sql is not None and value is None:
            # Missing row (or a row with no location): restricted users get no access.
            cursor.execute(sql, (ident,))
            if cursor.fetchone() is not None:
                return DENY
        elif not _allowed(scope, kind, value):
            return DENY

    # impact statistics: /api/impact-statistics/<disaster_id>... and /areas/<id>
    if parts[1:2] == ["impact-statistics"] and len(parts) >= 3:
        ident = None
        if parts[2].isdigit() and parts[3:4] != ["verify"]:
            ident = int(parts[2])
        elif parts[2] == "areas" and len(parts) >= 4 and parts[3].isdigit():
            ident = int(parts[3])
        if ident is not None and ident not in scope.disasters:
            return DENY
        if len(parts) >= 5 and parts[3] == "area" and parts[4].isdigit():
            if (ident, int(parts[4])) not in scope.pairs:
                return DENY

    # query string
    for name, kind in (("disaster_id", "disaster"), ("location_id", "location"), ("area_id", "location")):
        raw = args.get(name)
        if raw not in (None, ""):
            value = _to_int(raw)
            if value is None or not _allowed(scope, kind, value):
                return DENY

    # JSON body
    if isinstance(body, dict):

        for name, kind in BODY_DIRECT.items():
            raw = body.get(name)
            if raw not in (None, ""):
                value = _to_int(raw)
                if value is None or not _allowed(scope, kind, value):
                    return DENY

        for name, (kind, sql) in BODY_LOOKUPS.items():
            raw = body.get(name)
            if raw not in (None, ""):
                ident = _to_int(raw)
                if ident is None:
                    return DENY
                value = _lookup(cursor, sql, ident)
                if value is not None and not _allowed(scope, kind, value):
                    return DENY

        for name, kind in BODY_LISTS.items():
            raw = body.get(name)
            if isinstance(raw, list):
                for item in raw:
                    value = _to_int(item)
                    if value is None or not _allowed(scope, kind, value):
                        return DENY

        # impact reports: the (disaster, area) pair must be assigned
        if parts[1:2] == ["impact-statistics"] and method == "POST":
            pair = (_to_int(body.get("disaster_id")), _to_int(body.get("location_id")))
            if pair not in scope.pairs:
                return DENY

    return None


def deny_response(message):
    return jsonify({"success": False, "message": message}), 403
