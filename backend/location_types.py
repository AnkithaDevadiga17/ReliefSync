# Location categories used by the disaster-first workflow.
#
# Geographical locations  = affected areas (village, town, city, taluk ...).
# Operational locations   = sites used to run the response (camp, base ...).
#
# Every operational location belongs to ONE geographical affected area
# (locations.parent_location_id). Every geographical area is linked to the
# disasters that affected it (table disaster_areas).

GEOGRAPHICAL_TYPES = [
    "Disaster Affected Area",
    "Village",
    "Town",
    "City",
    "Taluk",
    "Other",
]

OPERATIONAL_TYPES = [
    "Volunteer Home Base",
    "Relief Camp Site",
    "Shelter",
    "Distribution Point",
    "Other Operational Site",
]

_OPERATIONAL_LOWER = {t.lower() for t in OPERATIONAL_TYPES}
_GEOGRAPHICAL_LOWER = {t.lower() for t in GEOGRAPHICAL_TYPES}


def category_of(location_type):
    """Return 'operational' or 'geographical' for a location_type value."""
    if str(location_type or "").strip().lower() in _OPERATIONAL_LOWER:
        return "operational"
    return "geographical"


def is_known_type(location_type):
    value = str(location_type or "").strip().lower()
    return value in _OPERATIONAL_LOWER or value in _GEOGRAPHICAL_LOWER
