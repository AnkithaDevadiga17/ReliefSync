import os
import sys
import tempfile
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from flask import Flask, g
from PIL import Image
from werkzeug.datastructures import FileStorage

sys.path.insert(0, os.path.dirname(__file__))

from routes import auth_routes
from routes.volunteer_verification_routes import _reviewer_can_access_area
from scope import Scope
from volunteer_verification import (
    compare_person_names,
    create_area_notifications,
    document_fingerprint,
    evaluate_document,
    extract_person_name,
    read_identity_upload,
    run_document_ocr,
    valid_indian_mobile,
)


class RegistrationCursor:
    def __init__(self, email_exists=False, phone_exists=False):
        self.email_exists = email_exists
        self.phone_exists = phone_exists
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, _params=()):
        normalized = " ".join(query.lower().split())
        if "get_lock" in normalized:
            self.result = {"acquired": 1}
        elif normalized.startswith("select user_id, account_status from users"):
            self.result = {"user_id": 1} if self.email_exists else None
        elif normalized.startswith("select user_id from users where phone"):
            self.result = {"user_id": 1} if self.phone_exists else None
        elif normalized.startswith("select volunteer_id from volunteers where"):
            self.result = None
        elif "release_lock" in normalized:
            self.result = {"released": 1}
        else:
            raise AssertionError(f"Unexpected registration SQL: {normalized}")

    def fetchone(self):
        return self.result


class RegistrationConnection:
    def __init__(self, email_exists=False, phone_exists=False):
        self.cursor_instance = RegistrationCursor(email_exists, phone_exists)

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        raise AssertionError("A duplicate registration must not be committed.")

    def rollback(self):
        pass

    def close(self):
        pass


class NotificationCursor:
    def __init__(self, coordinators):
        self.coordinators = coordinators
        self.insertions = []
        self.queries = []
        self.query = ""
        self.params = ()
        self.result = None
        self.notifications = set()

    def execute(self, query, params=()):
        self.query = " ".join(query.lower().split())
        self.params = params
        self.queries.append((self.query, params))
        if self.query.startswith("select u.user_id, group_concat"):
            area_id = params[0]
            self.result = [
                coordinator
                for coordinator in self.coordinators
                if self._can_review_area(coordinator, area_id)
            ]
        elif self.query.startswith("select notification_id from notifications"):
            key = tuple(params[:3])
            self.result = (
                {"notification_id": len(self.notifications) + 1}
                if key in self.notifications
                else None
            )
        elif self.query.startswith("insert into notifications"):
            self.insertions.append(params)
            self.notifications.add((params[0], params[1], params[5]))
        else:
            raise AssertionError(f"Unexpected notification SQL: {self.query}")

    @staticmethod
    def _can_review_area(coordinator, area_id):
        if (
            coordinator["role"].lower() not in {"coordinator", "ngo"}
            or not coordinator["is_active"]
            or coordinator["account_status"] != "active"
        ):
            return False
        return any(
            disaster["status"].lower() in {"reported", "active", "monitoring"}
            and area_id in disaster["affected_areas"]
            and (
                disaster["scoped_areas"] is None
                or area_id in disaster["scoped_areas"]
            )
            for disaster in coordinator["disasters"]
        )

    def fetchall(self):
        return self.result

    def fetchone(self):
        return self.result


class SuccessfulRegistrationCursor:
    def __init__(self):
        self.result = None
        self.lastrowid = None
        self.inserted_tables = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, _params=()):
        normalized = " ".join(query.lower().split())
        if "get_lock" in normalized:
            self.result = {"acquired": 1}
        elif normalized.startswith("select user_id, account_status from users"):
            self.result = None
        elif normalized.startswith("select user_id from users where phone"):
            self.result = None
        elif normalized.startswith("select volunteer_id from volunteers where"):
            self.result = None
        elif normalized.startswith("select 1 from disaster_areas"):
            self.result = {"found": 1}
        elif normalized.startswith("select document_id from volunteer_identity_documents"):
            self.result = None
        elif normalized.startswith("insert into users"):
            self.lastrowid = 101
            self.inserted_tables.append("users")
        elif normalized.startswith("insert into volunteers"):
            self.lastrowid = 201
            self.inserted_tables.append("volunteers")
        elif normalized.startswith("insert into volunteer_identity_documents"):
            self.lastrowid = 301
            self.inserted_tables.append("volunteer_identity_documents")
        elif normalized.startswith("select registered_at from volunteers"):
            self.result = {"registered_at": datetime(2026, 12, 18, 12, 0)}
        elif normalized.startswith("select location_name from locations"):
            self.result = {"location_name": "North Area"}
        elif "release_lock" in normalized:
            self.result = {"released": 1}
        elif normalized.startswith("update "):
            self.result = None
        else:
            raise AssertionError(f"Unexpected registration SQL: {normalized}")

    def fetchone(self):
        return self.result


class SuccessfulRegistrationConnection:
    def __init__(self):
        self.cursor_instance = SuccessfulRegistrationCursor()
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class VolunteerVerificationTests(unittest.TestCase):
    def test_mobile_validation_accepts_ten_digit_indian_numbers_only(self):
        self.assertTrue(valid_indian_mobile("9876543210"))
        self.assertTrue(valid_indian_mobile("6123456789"))
        self.assertFalse(valid_indian_mobile("+91 9876543210"))
        self.assertFalse(valid_indian_mobile("5876543210"))
        self.assertFalse(valid_indian_mobile("987654321"))

    def test_upload_rejects_disallowed_extensions_and_mismatched_signatures(self):
        unsupported = FileStorage(
            stream=BytesIO(b"content"),
            filename="identity.docx",
        )
        with self.assertRaisesRegex(ValueError, "PDF, JPG, JPEG or PNG"):
            read_identity_upload(unsupported)

        mismatch = FileStorage(
            stream=BytesIO(b"%PDF-1.7 not an image"),
            filename="identity.png",
        )
        with self.assertRaisesRegex(ValueError, "does not match"):
            read_identity_upload(mismatch)

    def test_ocr_name_extraction_and_comparison_are_conservative(self):
        self.assertEqual(
            extract_person_name("Government of India\nName: Ankitha Devadiga\nDOB: 2003"),
            "Ankitha Devadiga",
        )
        self.assertEqual(compare_person_names("Ankitha Devadiga", "Ankitha Devadiga"), "matched")
        self.assertEqual(compare_person_names("Ankitha Devadiga", None), "unavailable")
        self.assertEqual(compare_person_names("Ankitha Devadiga", "Ravi Kumar"), "mismatch")

    def test_ocr_checks_never_approve_and_flag_unreadable_or_duplicate_documents(self):
        result = evaluate_document(
            "Ankitha Devadiga",
            {"readability": "readable", "extracted_name": "Ankitha Devadiga"},
            duplicate=False,
        )
        self.assertEqual(result["verification_status"], "Checks Passed")

        unreadable = evaluate_document(
            "Ankitha Devadiga",
            {"readability": "unreadable", "extracted_name": None},
            duplicate=False,
        )
        self.assertEqual(unreadable["verification_status"], "Flagged for Review")
        self.assertIn("document_unreadable", unreadable["flags"])

        duplicate = evaluate_document(
            "Ankitha Devadiga",
            {"readability": "readable", "extracted_name": "Ankitha Devadiga"},
            duplicate=True,
        )
        self.assertEqual(duplicate["verification_status"], "Flagged for Review")
        self.assertIn("possible_duplicate_document", duplicate["flags"])

    def test_ocr_pipeline_reads_image_and_pdf_pages_without_storing_full_text(self):
        image_bytes = BytesIO()
        Image.new("RGB", (20, 20), "white").save(image_bytes, format="PNG")
        recognized_text = "Name: Ankitha Devadiga\nGovernment of India"
        with patch("pytesseract.image_to_string", return_value=recognized_text):
            image_result = run_document_ocr(image_bytes.getvalue(), "image/png")
        self.assertEqual(image_result["readability"], "readable")
        self.assertEqual(image_result["extracted_name"], "Ankitha Devadiga")

        import pymupdf

        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), "Identity document")
        pdf_bytes = pdf.tobytes()
        pdf.close()
        with patch("pytesseract.image_to_string", return_value=recognized_text):
            pdf_result = run_document_ocr(pdf_bytes, "application/pdf")
        self.assertEqual(pdf_result["readability"], "readable")
        self.assertEqual(pdf_result["extracted_name"], "Ankitha Devadiga")

    def test_document_fingerprint_is_keyed_and_repeatable(self):
        first = document_fingerprint(b"identity document", "x" * 32)
        self.assertEqual(first, document_fingerprint(b"identity document", "x" * 32))
        self.assertNotEqual(first, document_fingerprint(b"identity document", "y" * 32))
        self.assertEqual(len(first), 64)

    def test_registration_rejects_duplicate_email_and_phone_before_insert(self):
        image_bytes = BytesIO()
        Image.new("RGB", (4, 4), "white").save(image_bytes, format="PNG")
        image_data = image_bytes.getvalue()
        app = Flask(__name__)
        app.secret_key = "test-volunteer-verification-secret-key"
        app.register_blueprint(auth_routes.auth_bp, url_prefix="/api")
        client = app.test_client()
        fields = {
            "full_name": "Volunteer Example",
            "email": "volunteer@example.com",
            "password": "valid-password",
            "phone": "9876543210",
            "address": "Example address",
            "location_id": "1",
            "availability": "available",
        }

        for connection, expected in (
            (RegistrationConnection(email_exists=True), "email already exists"),
            (RegistrationConnection(phone_exists=True), "phone number already exists"),
        ):
            with patch.object(auth_routes, "get_db_connection", return_value=connection):
                response = client.post(
                    "/api/register",
                    data={
                        **fields,
                        "identity_document": (
                            BytesIO(image_data),
                            "identity.png",
                        ),
                    },
                    content_type="multipart/form-data",
                )
            self.assertEqual(response.status_code, 409)
            self.assertIn(expected, response.get_json()["message"])

    def test_reviewer_area_access_requires_an_exact_assigned_pair(self):
        app = Flask(__name__)
        with app.test_request_context():
            g.scope = Scope(
                disasters={4},
                pairs={(4, 21)},
                areas={21},
                locations={21, 22},
            )
            self.assertTrue(_reviewer_can_access_area(None, 21))
            self.assertFalse(_reviewer_can_access_area(None, 22))

    @staticmethod
    def reviewer(
        user_id,
        *,
        role="coordinator",
        active=True,
        account_status="active",
        disasters=None,
    ):
        return {
            "user_id": user_id,
            "role": role,
            "is_active": active,
            "account_status": account_status,
            "disasters": disasters or [],
        }

    @staticmethod
    def active_assignment(affected_areas, scoped_areas=None):
        return {
            "status": "active",
            "affected_areas": set(affected_areas),
            "scoped_areas": (
                None if scoped_areas is None else set(scoped_areas)
            ),
        }

    def test_new_volunteer_notification_goes_to_active_reviewer_for_exact_area(self):
        cursor = NotificationCursor([
            self.reviewer(
                42,
                disasters=[self.active_assignment({21, 22}, {21})],
            ),
            self.reviewer(
                43,
                disasters=[self.active_assignment({21, 22}, {22})],
            ),
            self.reviewer(
                44,
                active=False,
                disasters=[self.active_assignment({21})],
            ),
            self.reviewer(45),
        ])
        delivered = create_area_notifications(
            cursor,
            volunteer_id=17,
            full_name="Volunteer Example",
            area_id=21,
            area_name="North Area",
            submitted_at=datetime(2026, 12, 14, 12, 30),
            verification_status="Flagged for Review",
            flags=["possible_duplicate_document"],
        )
        self.assertEqual(delivered, 1)
        recipient_query, recipient_params = cursor.queries[0]
        self.assertIn("da.location_id = %s", recipient_query)
        self.assertIn("lower(u.role) in ('coordinator', 'ngo')", recipient_query)
        self.assertIn("u.is_active = 1", recipient_query)
        self.assertIn("u.account_status = 'active'", recipient_query)
        self.assertIn("from user_disaster_scope as uds", recipient_query)
        self.assertIn("inner join disasters as d", recipient_query)
        self.assertIn("user_area_scope as limited_area", recipient_query)
        self.assertEqual(recipient_params, (21,))
        self.assertEqual(len(cursor.insertions), 3)
        self.assertEqual({row[0] for row in cursor.insertions}, {42})
        self.assertEqual(
            {row[1] for row in cursor.insertions},
            {"new_volunteer", "verification_flag", "duplicate_document"},
        )
        self.assertTrue(all("North Area" in row[3] for row in cursor.insertions))
        self.assertTrue(all("14 Dec 2026, 12:30" in row[3] for row in cursor.insertions))

    def test_new_volunteer_notification_excludes_other_area_reviewer(self):
        cursor = NotificationCursor([
            self.reviewer(
                43,
                disasters=[self.active_assignment({21, 22}, {22})],
            ),
        ])

        delivered = create_area_notifications(
            cursor,
            volunteer_id=17,
            full_name="Volunteer Example",
            area_id=21,
            area_name="North Area",
            submitted_at=datetime(2026, 12, 18, 12, 0),
            verification_status="Checks Passed",
            flags=[],
        )

        self.assertEqual(delivered, 0)
        self.assertEqual(cursor.insertions, [])
        self.assertEqual(cursor.queries[0][1], (21,))

    def test_new_volunteer_notification_excludes_inactive_or_unassigned_reviewer(self):
        cursor = NotificationCursor([
            self.reviewer(
                44,
                active=False,
                disasters=[self.active_assignment({21})],
            ),
            self.reviewer(45),
        ])

        delivered = create_area_notifications(
            cursor,
            volunteer_id=17,
            full_name="Volunteer Example",
            area_id=21,
            area_name="North Area",
            submitted_at=datetime(2026, 12, 18, 12, 0),
            verification_status="Checks Passed",
            flags=[],
        )

        self.assertEqual(delivered, 0)
        self.assertEqual(cursor.insertions, [])

    def test_repeated_registration_notification_call_does_not_duplicate_notice(self):
        cursor = NotificationCursor([
            self.reviewer(
                42,
                disasters=[self.active_assignment({21}, {21})],
            ),
        ])
        args = (
            17,
            "Volunteer Example",
            21,
            "North Area",
            datetime(2026, 12, 18, 12, 0),
            "Checks Passed",
            [],
        )

        create_area_notifications(cursor, *args)
        create_area_notifications(cursor, *args)

        new_volunteer_notices = [
            row for row in cursor.insertions if row[1] == "new_volunteer"
        ]
        self.assertEqual(len(new_volunteer_notices), 1)
        self.assertEqual(new_volunteer_notices[0][0], 42)

    def test_notification_creation_failure_does_not_undo_volunteer_registration(self):
        image_bytes = BytesIO()
        Image.new("RGB", (4, 4), "white").save(image_bytes, format="PNG")
        connection = SuccessfulRegistrationConnection()
        app = Flask(__name__)
        app.secret_key = "test-volunteer-verification-secret-key"
        app.register_blueprint(auth_routes.auth_bp, url_prefix="/api")
        client = app.test_client()

        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    auth_routes,
                    "get_db_connection",
                    return_value=connection,
                ),
                patch.object(
                    auth_routes,
                    "IDENTITY_DIRECTORY",
                    Path(temp_dir),
                ),
                patch.object(
                    auth_routes,
                    "run_document_ocr",
                    return_value={
                        "readability": "readable",
                        "extracted_name": "Volunteer Example",
                    },
                ),
                patch.object(
                    auth_routes,
                    "create_area_notifications",
                    side_effect=RuntimeError("notification insert failed"),
                ),
            ):
                response = client.post(
                    "/api/register",
                    data={
                        "full_name": "Volunteer Example",
                        "email": "volunteer@example.com",
                        "password": "valid-password",
                        "phone": "9876543210",
                        "address": "Example address",
                        "location_id": "21",
                        "availability": "available",
                        "identity_document": (
                            BytesIO(image_bytes.getvalue()),
                            "identity.png",
                        ),
                    },
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertTrue(payload["success"])
        self.assertTrue(payload["verification_pending"])
        self.assertEqual(
            connection.cursor_instance.inserted_tables,
            ["users", "volunteers", "volunteer_identity_documents"],
        )
        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.rollbacks, 1)
        self.assertTrue(connection.closed)


if __name__ == "__main__":
    unittest.main()
