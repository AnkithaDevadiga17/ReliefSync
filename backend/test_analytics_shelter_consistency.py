import os
import sys
import unittest
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.dirname(__file__))

from routes import analytics_routes
from routes.analytics_routes import (
    load_shelters_by_area,
    parse_shelter_count,
    summarize_shelters,
)


class FixtureCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query, params=()):
        self.query = query
        self.params = params

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FixtureConnection:
    def __init__(self):
        self.cursor_instance = FixtureCursor([])

    def cursor(self):
        return self.cursor_instance

    def close(self):
        pass


def shelter_row(
    shelter_id, shelter_name, location_id, location_name, location_type,
    parent_id, capacity, occupied, status="operational", area_id=31,
    area_name="Gopalpur", area_type="Disaster Affected Area",
):
    return {
        "shelter_id": shelter_id,
        "shelter_name": shelter_name,
        "shelter_location_id": location_id,
        "shelter_location_name": location_name,
        "shelter_location_type": location_type,
        "shelter_parent_location_id": parent_id,
        "capacity": capacity,
        "occupied_count": occupied,
        "status": status,
        "area_id": area_id,
        "area_name": area_name,
        "area_location_type": area_type,
    }


class VerifiedShelterAnalyticsTests(unittest.TestCase):
    def test_geo_endpoint_filters_invalid_area_links_and_returns_success(self):
        pairs = [
            {
                "disaster_id": 5, "disaster_type": "Cyclone",
                "status": "active", "severity": "high", "area_id": 31,
                "area_name": "Gopalpur", "district": "Ganjam", "state": "Odisha",
                "latitude": 19.26, "longitude": 84.91,
                "location_type": "Disaster Affected Area",
            },
            {
                "disaster_id": 5, "disaster_type": "Cyclone",
                "status": "active", "severity": "high", "area_id": 32,
                "area_name": "Volunteer Base", "district": "Ganjam",
                "state": "Odisha", "latitude": 19.27, "longitude": 84.92,
                "location_type": "Volunteer Home Base",
            },
        ]
        connection = FixtureConnection()
        app = Flask(__name__)
        app.register_blueprint(analytics_routes.analytics_bp, url_prefix="/api")
        with (
            patch.object(analytics_routes, "get_db_connection", return_value=connection),
            patch.object(analytics_routes, "load_pairs", return_value=pairs),
            patch.object(analytics_routes, "load_site_map", return_value={}),
            patch.object(
                analytics_routes, "load_shelters_by_area",
                return_value=({31: []}, {}, {}),
            ),
            patch.object(analytics_routes, "summarize_shelters_by_area", return_value={}),
            patch.object(analytics_routes, "load_inventory", return_value=[]),
            patch.object(analytics_routes, "load_latest_impact", return_value={}),
            patch.object(analytics_routes, "load_predictions", return_value=[]),
        ):
            response = app.test_client().get("/api/analytics/geo?disaster_id=5")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual([point["area_name"] for point in payload["data"]], ["Gopalpur"])
        self.assertEqual(len(payload["warnings"]), 1)

    def test_gopalpur_excludes_non_shelter_location_and_matches_verified_totals(self):
        rows = [
            shelter_row(18, "Gopalpur Multipurpose Cyclone Shelter", 31,
                        "Gopalpur", "Disaster Affected Area", None, 400, 128),
            shelter_row(17, "Haripur Multipurpose Cyclone Shelter", 33,
                        "Haripur", "Relief Camp Site", 31, 300, 92),
            shelter_row(16, "Uppulaputi Multipurpose Cyclone Shelter", 32,
                        "Uppulaputi", "Relief Camp Site", 31, 250, 64),
            shelter_row(19, "Boxipalli Multipurpose Cyclone Shelter", 34,
                        "Boxipalli", "Relief Camp Site", 31, 220, 48),
            shelter_row(20, "Ganjam relief shelter", 35, "Berhampur",
                        "Volunteer Home Base", 31, 200, 125),
        ]
        shelters, warnings, quality = load_shelters_by_area(FixtureCursor(rows), {31})
        summary = summarize_shelters(shelters[31], quality[31])

        self.assertEqual(summary["shelters"], 4)
        self.assertEqual(summary["capacity"], 1170)
        self.assertEqual(summary["occupied"], 332)
        self.assertEqual(summary["available"], 838)
        warning = " ".join(warnings[31])
        self.assertIn("Ganjam relief shelter", warning)
        self.assertIn("Berhampur", warning)
        self.assertIn("Gopalpur", warning)
        self.assertIn("Volunteer Home Base", warning)
        self.assertIn("recorded occupancy 125 not included", warning)

    def test_temporarily_closed_sonari_shelters_do_not_add_usable_capacity(self):
        rows = [
            shelter_row(12, "Dhole Bagan Higher Secondary School", 22,
                        "Dhole Bagan", "Relief Camp Site", 21, 300, 0,
                        "temporarily_closed", area_id=21, area_name="Sonari"),
            shelter_row(15, "Phukan Nagar Primary School", 25,
                        "Phukan Nagar", "Relief Camp Site", 21, 220, 0,
                        "temporarily_closed", area_id=21, area_name="Sonari"),
            shelter_row(14, "Santak Tea Estate Relief Camp", 24,
                        "Santak Tea Estate", "Relief Camp Site", 21, 180, 0,
                        "temporarily_closed", area_id=21, area_name="Sonari"),
            shelter_row(13, "Sonari Town Primary School", 23,
                        "Sonari Town", "Relief Camp Site", 21, 350, 0,
                        "temporarily_closed", area_id=21, area_name="Sonari"),
        ]
        shelters, warnings, quality = load_shelters_by_area(FixtureCursor(rows), {21})
        summary = summarize_shelters(shelters[21], quality[21])

        self.assertEqual(summary["shelters"], 4)
        self.assertEqual(summary["closed"], 4)
        self.assertEqual(summary["operational"], 0)
        self.assertEqual(summary["capacity"], 0)
        self.assertEqual(summary["occupied"], 0)
        self.assertEqual(summary["available"], 0)
        self.assertEqual(warnings, {})

    def test_missing_occupancy_is_not_converted_to_zero(self):
        row = shelter_row(
            1, "Missing occupancy shelter", 41, "Camp", "Relief Camp Site",
            31, 100, None,
        )
        shelters, warnings, quality = load_shelters_by_area(FixtureCursor([row]), {31})
        summary = summarize_shelters(shelters[31], quality[31])

        self.assertIsNone(summary["occupied"])
        self.assertIsNone(summary["available"])
        self.assertFalse(summary["population_complete"])
        self.assertIn("Missing occupancy shelter", " ".join(warnings[31]))
        self.assertEqual(shelters[31][0]["occupied_population"], None)

    def test_negative_population_excludes_record_and_marks_totals_incomplete(self):
        row = shelter_row(
            1, "Negative occupancy shelter", 41, "Camp", "Relief Camp Site",
            31, 100, -1,
        )
        shelters, warnings, quality = load_shelters_by_area(FixtureCursor([row]), {31})
        summary = summarize_shelters(shelters[31], quality[31])

        self.assertEqual(shelters[31], [])
        self.assertIsNone(summary["occupied"])
        self.assertFalse(summary["population_complete"])
        self.assertIn("Negative occupancy shelter", " ".join(warnings[31]))
        self.assertIn("negative", " ".join(warnings[31]))

    def test_missing_and_invalid_counts_are_distinguished(self):
        self.assertEqual(parse_shelter_count(None), (None, "missing"))
        self.assertEqual(parse_shelter_count(-1), (None, "negative"))
        self.assertEqual(parse_shelter_count(2.5), (None, "not a whole number"))
        self.assertEqual(parse_shelter_count(0), (0, None))

    def test_closed_shelter_with_invalid_occupancy_keeps_demand_incomplete(self):
        row = shelter_row(
            1, "Closed shelter with invalid occupancy", 41, "Camp",
            "Relief Camp Site", 31, 100, -1, "temporarily_closed",
        )
        shelters, warnings, quality = load_shelters_by_area(
            FixtureCursor([row]), {31}
        )
        summary = summarize_shelters(shelters[31], quality[31])

        self.assertEqual(summary["capacity"], 0)
        self.assertEqual(summary["occupied"], 0)
        self.assertFalse(summary["population_complete"])
        self.assertIn("negative", " ".join(warnings[31]))


if __name__ == "__main__":
    unittest.main()
