import os
import sys
import unittest
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.dirname(__file__))

from routes import volunteer_dashboard_routes


class FakeCursor:
    def __init__(self, database):
        self.database = database
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        normalized_query = " ".join(query.split())

        if "FROM volunteers AS v" in normalized_query:
            self.result = (
                self.database.volunteer
                if params[0] == self.database.volunteer["user_id"]
                else None
            )
        elif "FROM volunteer_assignments AS a" in normalized_query:
            volunteer_id = params[0]
            self.result = [
                row for row in self.database.assignments
                if row["volunteer_id"] == volunteer_id
            ]
        elif "LEFT JOIN shelters AS s" in normalized_query:
            area_id = params[0]
            self.result = [
                row for row in self.database.sites
                if row["area_id"] == area_id
            ]
        elif "FROM resources AS r" in normalized_query:
            location_id = params[0]
            self.result = [
                row for row in self.database.resources
                if row["location_id"] == location_id
            ]
        else:
            raise AssertionError(f"Unhandled test SQL: {normalized_query}")

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result


class FakeConnection:
    def __init__(self, database):
        self.database = database

    def cursor(self):
        return FakeCursor(self.database)

    def close(self):
        pass


class FakeDatabase:
    volunteer = {
        "volunteer_id": 1,
        "user_id": 7,
        "full_name": "Anu",
        "email": "anu@example.com",
        "phone": None,
        "skills": "Resue",
        "location_id": 41,
        "availability": "available",
        "registered_at": None,
        "location_name": "Itanagar",
        "district": "Papum Pare",
        "state": "Arunachal Pradesh",
        "country": "India",
        "parent_location_id": None,
        "area_id": 41,
        "area_name": "Itanagar",
    }

    assignments = [
        {
            "assignment_id": 101,
            "volunteer_id": 1,
            "disaster_id": 7,
            "assigned_role": "Relief support",
            "assignment_status": "assigned",
            "assigned_at": "2025-01-01 09:00:00",
            "notes": None,
            "disaster_type": "Flood",
            "severity": "high",
            "disaster_status": "active",
            "disaster_description": "Flood response",
            "incident_date": "2025-01-01",
            "location_name": "Itanagar",
            "district": "Papum Pare",
            "state": "Arunachal Pradesh",
            "assigned_by_name": "Coordinator",
        },
        {
            "assignment_id": 202,
            "volunteer_id": 2,
            "disaster_id": 8,
            "assigned_role": "Other volunteer task",
            "assignment_status": "assigned",
            "assigned_at": "2025-01-01 09:00:00",
            "notes": None,
            "disaster_type": "Cyclone",
            "severity": "high",
            "disaster_status": "active",
            "disaster_description": "Other response",
            "incident_date": "2025-01-01",
            "location_name": "Other area",
            "district": "Other district",
            "state": "Other state",
            "assigned_by_name": "Coordinator",
        },
    ]

    sites = [
        {
            "site_id": 41,
            "location_name": "Itanagar Shelter",
            "location_type": "Shelter",
            "area_id": 41,
            "shelter_id": 10,
            "shelter_name": "Itanagar Shelter",
            "status": "open",
            "capacity": 100,
            "occupied_count": 40,
            "available": 60,
        },
        {
            "site_id": 99,
            "location_name": "Other Shelter",
            "location_type": "Shelter",
            "area_id": 99,
            "shelter_id": 11,
            "shelter_name": "Other Shelter",
            "status": "open",
            "capacity": 50,
            "occupied_count": 10,
            "available": 40,
        },
    ]

    resources = [
        {
            "resource_id": 501,
            "location_id": 41,
            "location_name": "Itanagar",
            "resource_name": "Water",
            "category": "Water",
            "quantity_available": 20,
            "unit": "litres",
            "minimum_stock": 5,
            "stock_status": "available",
        },
        {
            "resource_id": 502,
            "location_id": 99,
            "location_name": "Other area",
            "resource_name": "Blankets",
            "category": "Shelter",
            "quantity_available": 10,
            "unit": "pieces",
            "minimum_stock": 2,
            "stock_status": "available",
        },
    ]

    def connect(self):
        return FakeConnection(self)


class VolunteerDashboardTests(unittest.TestCase):
    def setUp(self):
        self.database = FakeDatabase()
        self.app = Flask(__name__)
        self.app.secret_key = "isolated-test-key"
        self.app.register_blueprint(
            volunteer_dashboard_routes.volunteer_dashboard_bp,
            url_prefix="/api",
        )
        self.client = self.app.test_client()
        self.patch = patch.object(
            volunteer_dashboard_routes,
            "get_db_connection",
            self.database.connect,
        )
        self.patch.start()

        with self.client.session_transaction() as state:
            state["user_id"] = 7
            state["role"] = "volunteer"

    def tearDown(self):
        self.patch.stop()

    def test_dashboard_returns_only_own_assignments_and_area_data(self):
        response = self.client.get("/api/volunteer/my-dashboard")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(
            [row["assignment_id"] for row in payload["assignments"]],
            [101],
        )
        self.assertEqual(
            [area["area_id"] for area in payload["areas"]],
            [41],
        )
        self.assertEqual(
            [site["site_id"] for site in payload["sites"]],
            [41],
        )
        self.assertEqual(
            [resource["resource_id"] for resource in payload["resources"]],
            [501],
        )
        self.assertEqual(payload["stats"]["active_assignments"], 1)

    def test_transfer_assignment_exposes_its_recorded_destination(self):
        self.database.assignments[0]["notes"] = (
            "Resource transfer\nDestination area: Gopalpur"
        )

        response = self.client.get("/api/volunteer/my-dashboard")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(
            payload["assignments"][0]["destination_name"],
            "Gopalpur",
        )


if __name__ == "__main__":
    unittest.main()
