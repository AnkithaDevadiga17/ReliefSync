import os
import sys
import unittest
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.dirname(__file__))

import security
from routes import disaster_routes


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
        self.database.queries.append((normalized_query, params))

        if "FROM volunteers AS v" in normalized_query:
            self.result = self.database.volunteer
        elif "FROM disasters d" in normalized_query:
            if "FROM volunteer_assignments AS va" in normalized_query:
                volunteer_id = params[0]
                assigned_ids = {
                    row["disaster_id"]
                    for row in self.database.assignments
                    if row["volunteer_id"] == volunteer_id
                }
                self.result = [
                    row for row in self.database.disasters
                    if row["disaster_id"] in assigned_ids
                ]
            else:
                self.result = self.database.disasters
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
    volunteer = {"volunteer_id": 25}
    assignments = [
        {"volunteer_id": 25, "disaster_id": 7},
        {"volunteer_id": 31, "disaster_id": 8},
    ]
    disasters = [
        {"disaster_id": 7, "disaster_type": "Flood"},
        {"disaster_id": 8, "disaster_type": "Cyclone"},
    ]

    def __init__(self):
        self.queries = []

    def connect(self):
        return FakeConnection(self)


class VolunteerModuleReadAccessTests(unittest.TestCase):
    def test_only_read_endpoints_include_volunteers(self):
        for path in ("/api/disasters", "/api/shelters", "/api/resources"):
            with self.subTest(path=path):
                self.assertIn("volunteer", security.allowed_roles(path, "GET"))

        self.assertNotIn(
            "volunteer",
            security.allowed_roles("/api/locations", "GET"),
        )
        self.assertNotIn(
            "volunteer",
            security.allowed_roles("/api/resources", "POST"),
        )
        self.assertNotIn(
            "volunteer",
            security.allowed_roles("/api/shelters/1", "PUT"),
        )
        self.assertNotIn(
            "volunteer",
            security.allowed_roles("/api/disasters", "POST"),
        )

    def test_disaster_list_is_limited_to_the_volunteers_assignments(self):
        database = FakeDatabase()
        app = Flask(__name__)
        app.secret_key = "isolated-test-key"
        app.register_blueprint(disaster_routes.disaster_bp, url_prefix="/api")
        client = app.test_client()
        patcher = patch.object(
            disaster_routes,
            "get_db_connection",
            database.connect,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        with client.session_transaction() as state:
            state["user_id"] = 12
            state["role"] = "volunteer"

        response = client.get("/api/disasters")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(
            [row["disaster_id"] for row in payload["data"]],
            [7],
        )
        disaster_query = next(
            query
            for query, _params in database.queries
            if "FROM disasters d" in query
        )
        self.assertIn("FROM volunteer_assignments AS va", disaster_query)


if __name__ == "__main__":
    unittest.main()
