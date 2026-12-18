import os
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from werkzeug.security import check_password_hash, generate_password_hash

sys.path.insert(0, os.path.dirname(__file__))

from routes import auth_routes, user_routes


class FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.lastrowid = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        normalized_query = " ".join(query.split())
        self.connection.queries.append((normalized_query, params))

        if normalized_query.startswith("SELECT user_id, full_name, email"):
            self.result = self.connection.user
        elif normalized_query.startswith("SELECT user_id, account_status"):
            self.result = None
        elif normalized_query.startswith("SELECT user_id, role, account_status"):
            self.result = {
                key: self.connection.user[key]
                for key in ("user_id", "role", "account_status")
            }
        elif normalized_query.startswith("INSERT INTO users"):
            self.connection.inserted_users.append(params)
            self.lastrowid = 23
        elif normalized_query.startswith("SELECT proof_file"):
            self.result = {"proof_file": "proof.png"}
        elif normalized_query.startswith("SELECT disaster_id FROM disasters"):
            self.result = {"disaster_id": params[0]}
        elif normalized_query.startswith("SELECT 1 FROM disaster_areas"):
            self.result = {"1": 1}
        elif normalized_query.startswith("UPDATE users"):
            self.connection.user.update({
                "account_status": "active",
                "is_active": 1,
            })
            self.result = None
        else:
            self.result = None

    def fetchone(self):
        return self.result


class FakeConnection:
    def __init__(self, user):
        self.user = user
        self.queries = []
        self.committed = False
        self.inserted_users = []

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        pass


class RegistrationAuthFlowTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.secret_key = "test-secret"
        app.register_blueprint(auth_routes.auth_bp, url_prefix="/api")
        app.register_blueprint(user_routes.user_bp, url_prefix="/api")
        app.testing = True
        self.client = app.test_client()

    def make_user(self, status, active):
        return {
            "user_id": 23,
            "full_name": "Test Applicant",
            "email": "applicant@example.com",
            "password_hash": generate_password_hash("valid-password"),
            "role": "ngo",
            "is_active": active,
            "account_status": status,
        }

    def test_coordinator_registration_creates_one_pending_email_account(self):
        connection = FakeConnection(None)
        with tempfile.TemporaryDirectory() as proof_dir:
            with patch.object(auth_routes, "get_db_connection", return_value=connection), \
                    patch.object(auth_routes, "PROOF_DIR", Path(proof_dir)):
                response = self.client.post("/api/register", data={
                    "full_name": "Test Applicant",
                    "email": " Applicant@Example.com ",
                    "password": "valid-password",
                    "phone": "9876543210",
                    "account_type": "coordinator",
                    "authority_type": "District coordinator",
                    "designation_office": "Relief Cell",
                    "jurisdiction_text": "Test District",
                    "registration_reason": "Coordinate local relief.",
                    "proof": (BytesIO(b"\x89PNG\r\n\x1a\nproof"), "authority.png"),
                }, content_type="multipart/form-data")

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["pending"])
        self.assertFalse(response.get_json()["email_sent"])
        self.assertTrue(connection.committed)
        self.assertEqual(len(connection.inserted_users), 1)
        inserted_user = connection.inserted_users[0]
        self.assertEqual(inserted_user[1], "applicant@example.com")
        self.assertTrue(check_password_hash(inserted_user[2], "valid-password"))
        self.assertEqual(inserted_user[3], "coordinator")
        self.assertFalse(any("notification" in query.lower() for query, _ in connection.queries))

    def test_pending_applicant_cannot_log_in_and_gets_clear_message(self):
        connection = FakeConnection(self.make_user("pending", 0))
        with patch.object(auth_routes, "get_db_connection", return_value=connection):
            response = self.client.post("/api/login", json={
                "email": " APPLICANT@example.com ",
                "password": "valid-password",
            })

        self.assertEqual(response.status_code, 403)
        self.assertIn("awaiting admin approval", response.get_json()["message"])
        self.assertEqual(connection.queries[0][1], ("applicant@example.com",))
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_rejected_applicant_remains_blocked(self):
        connection = FakeConnection(self.make_user("rejected", 0))
        with patch.object(auth_routes, "get_db_connection", return_value=connection):
            response = self.client.post("/api/login", json={
                "email": "applicant@example.com",
                "password": "valid-password",
            })

        self.assertEqual(response.status_code, 403)
        self.assertIn("not approved", response.get_json()["message"])
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_approved_applicant_logs_in_with_existing_email_and_password(self):
        connection = FakeConnection(self.make_user("active", 1))
        with patch.object(auth_routes, "get_db_connection", return_value=connection):
            response = self.client.post("/api/login", json={
                "email": "applicant@example.com",
                "password": "valid-password",
            })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["user"]["email"], "applicant@example.com")
        with self.client.session_transaction() as session:
            self.assertEqual(session["user_id"], 23)

    def test_approval_activates_the_existing_applicant_row(self):
        user = self.make_user("pending", 0)
        connection = FakeConnection(user)
        with patch.object(user_routes, "get_db_connection", return_value=connection), \
                patch.object(user_routes.Path, "is_file", return_value=True):
            with self.client.session_transaction() as session:
                session["user_id"] = 1
                session["role"] = "admin"

            response = self.client.put("/api/users/23/approve", json={
                "proof_verified": True,
                "verification_notes": "Verified submitted authority documents.",
                "disasters": [{"disaster_id": 7, "area_ids": [9]}],
            })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(connection.committed)
        self.assertEqual(user["account_status"], "active")
        self.assertEqual(user["is_active"], 1)
        self.assertTrue(any(query.startswith("UPDATE users") for query, _ in connection.queries))
        self.assertFalse(any(query.startswith("INSERT INTO users") for query, _ in connection.queries))


if __name__ == "__main__":
    unittest.main()
