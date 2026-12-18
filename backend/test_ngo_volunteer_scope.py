import os
import sys
import unittest
from unittest.mock import patch

from flask import Flask, g, session

sys.path.insert(0, os.path.dirname(__file__))

import scope
from routes import volunteer_routes


class AssignmentReferenceCursor:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, _query, _params=()):
        pass

    def fetchone(self):
        return self.row


class AssignmentReferenceConnection:
    def __init__(self, row):
        self.row = row

    def cursor(self):
        return AssignmentReferenceCursor(self.row)

    def close(self):
        pass


class NgoVolunteerScopeTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "ngo-volunteer-scope-tests"
        self.app.register_blueprint(
            volunteer_routes.volunteer_bp,
            url_prefix="/api",
        )
        self.app.testing = True
        self.client = self.app.test_client()
        self.assigned_scope = scope.Scope(
            disasters={7, 8},
            pairs={(7, 40), (8, 41)},
            areas={40, 41},
            locations={40, 41},
        )

        @self.app.before_request
        def inject_scope():
            g.scope = self.assigned_scope

        with self.client.session_transaction() as current_session:
            current_session["user_id"] = 122
            current_session["role"] = "ngo"

    def test_ngo_can_access_assigned_disaster_area_pair(self):
        with self.app.test_request_context("/"):
            session["user_id"] = 122
            session["role"] = "ngo"
            g.scope = self.assigned_scope

            self.assertIsNone(
                volunteer_routes.check_ngo_assignment_scope(7, 40)
            )

    def test_ngo_cannot_mix_separately_assigned_disaster_and_area(self):
        with self.app.test_request_context("/"):
            session["user_id"] = 122
            session["role"] = "ngo"
            g.scope = self.assigned_scope

            result = volunteer_routes.check_ngo_assignment_scope(7, 41)

        self.assertEqual(result[1], 403)

    def test_ngo_assignment_creation_denies_unassigned_pair_before_database_access(self):
        payload = {
            "volunteer_id": 25,
            "disaster_id": 7,
            "area_id": 41,
            "assigned_role": "Relief support",
        }

        with patch.object(
            volunteer_routes,
            "get_db_connection",
            side_effect=AssertionError("Out-of-scope request reached the database"),
        ):
            response = self.client.post(
                "/api/volunteer-assignments",
                json=payload,
            )

        self.assertEqual(response.status_code, 403)

    def test_ngo_cannot_update_assignment_from_unassigned_pair(self):
        connection = AssignmentReferenceConnection({
            "disaster_id": 7,
            "notes": "",
            "volunteer_area_id": 41,
        })

        with patch.object(
            volunteer_routes,
            "get_db_connection",
            return_value=connection,
        ):
            response = self.client.put(
                "/api/volunteer-assignments/51",
                json={"assignment_status": "in_progress"},
            )

        self.assertEqual(response.status_code, 403)

    def test_ngo_assignment_list_scope_filters_by_disaster_area_pair(self):
        with self.app.test_request_context("/"):
            current_scope = self.assigned_scope
            allowed = {
                "disaster_id": 7,
                "volunteer_area_id": 40,
                "notes": "Field support",
            }
            cross_pair = {
                "disaster_id": 7,
                "volunteer_area_id": 41,
                "notes": "Out-of-scope assignment",
            }

            self.assertTrue(
                volunteer_routes.ngo_assignment_within_scope(
                    None, allowed, current_scope
                )
            )
            self.assertFalse(
                volunteer_routes.ngo_assignment_within_scope(
                    None, cross_pair, current_scope
                )
            )

    def test_ngo_cannot_view_transfer_assignment_if_either_area_is_unassigned(self):
        class TransferCursor:
            def execute(self, _query, _params):
                pass

            def fetchone(self):
                return {
                    "disaster_id": 7,
                    "source_area_id": 42,
                    "destination_area_id": 40,
                }

        assignment = {
            "disaster_id": 7,
            "volunteer_area_id": 40,
            "notes": "[ReliefSync allocation:A91] transfer",
        }

        with self.app.test_request_context("/"):
            allowed = volunteer_routes.ngo_assignment_within_scope(
                TransferCursor(),
                assignment,
                self.assigned_scope,
            )

        self.assertFalse(allowed)


if __name__ == "__main__":
    unittest.main()
