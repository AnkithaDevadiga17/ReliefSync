import os
import sys
import unittest
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.dirname(__file__))

import security
from routes import location_routes


class LocationScopeDatabase:
    def __init__(self):
        self.queries = []
        self.locations = {
            9: {
                "location_id": 9,
                "location_name": "Assigned Village",
                "location_type": "Village",
                "parent_location_id": None,
            },
            12: {
                "location_id": 12,
                "location_name": "Assigned Camp",
                "location_type": "Relief Camp Site",
                "parent_location_id": 9,
            },
            99: {
                "location_id": 99,
                "location_name": "Unassigned Camp",
                "location_type": "Relief Camp Site",
                "parent_location_id": 98,
            },
        }
        self.next_location_id = 20
        self.committed = False

    def connect(self):
        return LocationScopeConnection(self)


class LocationScopeConnection:
    def __init__(self, database):
        self.database = database

    def cursor(self):
        return LocationScopeCursor(self.database)

    def commit(self):
        self.database.committed = True

    def rollback(self):
        pass

    def close(self):
        pass


class LocationScopeCursor:
    def __init__(self, database):
        self.database = database
        self.row = None
        self.rows = []
        self.lastrowid = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        query = " ".join(query.split())
        self.database.queries.append((query, params))
        self.row = None
        self.rows = []

        if query.startswith("SELECT user_id, full_name, email, role, is_active"):
            self.row = {
                "user_id": 5,
                "full_name": "Scoped NGO",
                "email": "ngo@example.com",
                "role": "ngo",
                "is_active": 1,
            }
        elif query.startswith("SELECT disaster_id FROM user_disaster_scope"):
            self.rows = [{"disaster_id": 7}]
        elif query.startswith("SELECT disaster_id, location_id FROM disaster_areas WHERE"):
            self.rows = [{"disaster_id": 7, "location_id": 9}]
        elif query.startswith("SELECT l.location_id,"):
            self.rows = [
                self.location_row(9),
                self.location_row(12),
                self.location_row(99),
            ]
        elif query.startswith("SELECT disaster_id, location_id FROM disaster_areas"):
            self.rows = [{"disaster_id": 7, "location_id": 9}]
        elif query.startswith("SELECT disaster_id, location_id FROM user_area_scope"):
            self.rows = [{"disaster_id": 7, "location_id": 9}]
        elif query.startswith("SELECT location_id FROM locations WHERE parent_location_id"):
            self.rows = [{"location_id": 12}]
        elif query.startswith("SELECT location_type FROM locations WHERE location_id"):
            location = self.database.locations.get(params[0])
            self.row = {"location_type": location["location_type"]} if location else None
        elif query.startswith("SELECT location_id, location_type FROM locations") or query.startswith(
            "SELECT location_id, location_name, location_type FROM locations"
        ):
            self.row = self.database.locations.get(params[0])
        elif query.startswith("SELECT location_id FROM locations WHERE LOWER(location_name)"):
            self.row = None
        elif query.startswith("SELECT COUNT(*) AS total"):
            self.row = {"total": 0}
        elif query.startswith("INSERT INTO locations"):
            self.lastrowid = self.database.next_location_id
            self.database.locations[self.lastrowid] = {
                "location_id": self.lastrowid,
                "location_name": params[0],
                "location_type": params[1],
                "parent_location_id": params[8],
            }
        elif query.startswith("UPDATE locations"):
            location_id = params[-1]
            self.database.locations[location_id]["location_name"] = params[0]
            self.database.locations[location_id]["location_type"] = params[1]
            self.database.locations[location_id]["parent_location_id"] = params[8]
        elif query.startswith("DELETE FROM locations"):
            self.database.locations.pop(params[0], None)

    def location_row(self, location_id):
        location = self.database.locations[location_id]
        return {
            **location,
            "district": "Assigned District",
            "state": "Odisha",
            "country": "India",
            "latitude": None,
            "longitude": None,
            "pincode": None,
            "created_at": None,
            "parent_location_name": None,
            "operational_count": 0,
            "shelter_count": 0,
            "shelter_capacity": 0,
            "shelter_occupied": 0,
            "volunteer_count": 0,
            "resource_count": 0,
        }

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class NgoLocationScopeTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.secret_key = "test-location-scope-secret"
        security.register_security(app)
        app.register_blueprint(location_routes.location_bp, url_prefix="/api")
        app.testing = True
        self.client = app.test_client()
        self.database = LocationScopeDatabase()
        self.client_context = patch.object(
            security, "get_db_connection", side_effect=self.database.connect
        )
        self.route_context = patch.object(
            location_routes, "get_db_connection", side_effect=self.database.connect
        )
        self.client_context.start()
        self.route_context.start()
        self.addCleanup(self.client_context.stop)
        self.addCleanup(self.route_context.stop)

        with self.client.session_transaction() as session:
            session["user_id"] = 5

    def operational_location(self, name="NGO Relief Camp", area_id=9):
        return {
            "location_name": name,
            "location_type": "Relief Camp Site",
            "district": "Assigned District",
            "state": "Odisha",
            "country": "India",
            "parent_location_id": area_id,
        }

    def test_ngo_can_view_only_locations_in_assigned_scope(self):
        response = self.client.get("/api/locations")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row["location_id"] for row in response.get_json()["data"]},
            {9, 12},
        )

    def test_ngo_can_create_operational_location_in_assigned_area(self):
        response = self.client.post(
            "/api/locations", json=self.operational_location()
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(self.database.committed)
        self.assertIn(20, self.database.locations)

    def test_ngo_cannot_create_location_in_unassigned_area(self):
        response = self.client.post(
            "/api/locations",
            json=self.operational_location(area_id=10),
        )

        self.assertEqual(response.status_code, 403)
        self.assertNotIn(20, self.database.locations)

    def test_ngo_can_edit_operational_location_in_assigned_area(self):
        response = self.client.put(
            "/api/locations/12",
            json=self.operational_location(name="Updated NGO Camp"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.database.committed)

    def test_ngo_cannot_edit_location_outside_assigned_scope(self):
        self.database.locations[99] = {
            "location_id": 99,
            "location_type": "Relief Camp Site",
        }
        response = self.client.put(
            "/api/locations/99",
            json=self.operational_location(name="Out of scope edit"),
        )

        self.assertEqual(response.status_code, 403)

    def test_ngo_cannot_edit_an_affected_area_as_an_operational_site(self):
        response = self.client.put(
            "/api/locations/9",
            json=self.operational_location(name="Attempted area conversion"),
        )

        self.assertEqual(response.status_code, 403)

    def test_ngo_can_delete_operational_location_in_assigned_scope(self):
        response = self.client.delete("/api/locations/12")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(12, self.database.locations)


if __name__ == "__main__":
    unittest.main()
