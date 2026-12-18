"""Phase 2 integration tests: volunteer shelter occupancy reporting.

These run against a REAL MySQL/MariaDB database, never your working data.

One-time setup (a copy of your schema is enough):
    CREATE DATABASE reliefsync_test CHARACTER SET utf8mb4;
    mysql reliefsync_test < reliefsync_db.sql
    DB_NAME=reliefsync_test python migrate.py

Run:
    DB_NAME=reliefsync_test python -m unittest test_occupancy_reporting -v

Each test builds its own disaster, area, shelter, users and volunteers with
unique names and removes them afterwards.
"""

import os
import sys
import unittest
import uuid

# The tests must never touch the working database.
os.environ["DB_NAME"] = os.getenv("TEST_DB_NAME", "reliefsync_test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-0123456789")
sys.path.insert(0, os.path.dirname(__file__))

import pymysql  # noqa: E402

from config.db import get_db_connection  # noqa: E402

try:
    import app as app_module  # noqa: E402
    _import_error = None
except Exception as problem:  # pragma: no cover - environment problem
    app_module = None
    _import_error = problem


def db_ready():
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute("SHOW TABLES LIKE 'shelter_occupancy_reports'")
            ready = cursor.fetchone() is not None
        connection.close()
        return ready
    except Exception:
        return False


@unittest.skipUnless(
    app_module is not None and db_ready(),
    "test database not ready (see the setup steps at the top of this file)",
)
class OccupancyReportingTests(unittest.TestCase):
    def setUp(self):
        self.tag = uuid.uuid4().hex[:8]
        self.connection = get_db_connection()
        self.created = {
            "users": [], "locations": [], "disasters": [], "volunteers": [],
            "shelters": [],
        }
        self.build_fixtures()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def tearDown(self):
        c = self.connection
        with c.cursor() as cursor:
            ids = lambda key: tuple(self.created[key]) or (0,)  # noqa: E731
            marks = lambda key: ",".join(["%s"] * len(ids(key)))  # noqa: E731
            cursor.execute(f"DELETE FROM shelter_occupancy_audit WHERE shelter_id IN ({marks('shelters')})", ids("shelters"))
            cursor.execute(f"DELETE FROM shelter_occupancy_reports WHERE shelter_id IN ({marks('shelters')})", ids("shelters"))
            cursor.execute(f"DELETE FROM volunteer_assignments WHERE volunteer_id IN ({marks('volunteers')})", ids("volunteers"))
            cursor.execute(f"DELETE FROM volunteers WHERE volunteer_id IN ({marks('volunteers')})", ids("volunteers"))
            cursor.execute(f"DELETE FROM shelters WHERE shelter_id IN ({marks('shelters')})", ids("shelters"))
            cursor.execute(f"DELETE FROM user_area_scope WHERE user_id IN ({marks('users')})", ids("users"))
            cursor.execute(f"DELETE FROM user_disaster_scope WHERE user_id IN ({marks('users')})", ids("users"))
            cursor.execute(f"DELETE FROM disaster_areas WHERE disaster_id IN ({marks('disasters')})", ids("disasters"))
            cursor.execute(f"DELETE FROM disasters WHERE disaster_id IN ({marks('disasters')})", ids("disasters"))
            cursor.execute(f"DELETE FROM locations WHERE parent_location_id IN ({marks('locations')})", ids("locations"))
            cursor.execute(f"DELETE FROM locations WHERE location_id IN ({marks('locations')})", ids("locations"))
            cursor.execute(f"DELETE FROM users WHERE user_id IN ({marks('users')})", ids("users"))
        c.commit()
        c.close()

    # ------------------------------------------------------------ fixtures

    def insert(self, key, sql, params):
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            new_id = cursor.lastrowid
        self.connection.commit()
        self.created[key].append(new_id)
        return new_id

    def user(self, role, label):
        return self.insert(
            "users",
            "INSERT INTO users (full_name, email, password_hash, role, is_active, account_status) "
            "VALUES (%s, %s, 'x', %s, 1, 'active')",
            (f"{label} {self.tag}", f"{label}.{self.tag}@example.test", role),
        )

    def location(self, name, kind, parent=None):
        return self.insert(
            "locations",
            "INSERT INTO locations (location_name, location_type, district, state, parent_location_id) "
            "VALUES (%s, %s, 'Test District', 'Test State', %s)",
            (f"{name} {self.tag}", kind, parent),
        )

    def disaster(self, area_id, status="active"):
        disaster_id = self.insert(
            "disasters",
            "INSERT INTO disasters (location_id, disaster_type, severity, status) "
            "VALUES (%s, 'Flood', 'high', %s)",
            (area_id, status),
        )
        with self.connection.cursor() as cursor:
            cursor.execute("INSERT INTO disaster_areas (disaster_id, location_id) VALUES (%s, %s)", (disaster_id, area_id))
        self.connection.commit()
        return disaster_id

    def shelter(self, site_id, name, capacity=100, occupied=20, status="operational"):
        return self.insert(
            "shelters",
            "INSERT INTO shelters (location_id, shelter_name, capacity, occupied_count, status) "
            "VALUES (%s, %s, %s, %s, %s)",
            (site_id, f"{name} {self.tag}", capacity, occupied, status),
        )

    def volunteer(self, user_id, area_id, label, status="Approved"):
        return self.insert(
            "volunteers",
            "INSERT INTO volunteers (user_id, location_id, full_name, email, phone, availability, verification_status) "
            "VALUES (%s, %s, %s, %s, %s, 'available', %s)",
            (user_id, area_id, f"{label} {self.tag}", f"{label}.{self.tag}@example.test",
             "9" + str(abs(hash((label, self.tag))))[:9].ljust(9, "0"), status),
        )

    def build_fixtures(self):
        self.admin_id = 1
        self.coord_a = self.user("coordinator", "coordA")
        self.coord_b = self.user("coordinator", "coordB")
        self.area_a = self.location("AreaA", "Disaster Affected Area")
        self.area_b = self.location("AreaB", "Disaster Affected Area")
        self.site_a = self.location("CampA", "Relief Camp Site", self.area_a)
        self.site_b = self.location("CampB", "Relief Camp Site", self.area_b)
        self.disaster_a = self.disaster(self.area_a)
        self.disaster_b = self.disaster(self.area_b)
        for coord, disaster_id in ((self.coord_a, self.disaster_a), (self.coord_b, self.disaster_b)):
            with self.connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO user_disaster_scope (user_id, disaster_id, assigned_by) VALUES (%s, %s, 1)",
                    (coord, disaster_id),
                )
            self.connection.commit()
        self.shelter_a = self.shelter(self.site_a, "ShelterA")
        # A second area of the SAME disaster, so coordinator A may see it.
        self.area_c = self.location("AreaC", "Disaster Affected Area")
        self.site_c = self.location("CampC", "Relief Camp Site", self.area_c)
        with self.connection.cursor() as cursor:
            cursor.execute("INSERT INTO disaster_areas (disaster_id, location_id) VALUES (%s, %s)",
                           (self.disaster_a, self.area_c))
        self.connection.commit()
        self.shelter_c = self.shelter(self.site_c, "ShelterC")
        self.shelter_b = self.shelter(self.site_b, "ShelterB")

        self.vol1_user = self.user("volunteer", "vol1")
        self.vol2_user = self.user("volunteer", "vol2")
        self.vol3_user = self.user("volunteer", "vol3")
        self.vol1 = self.volunteer(self.vol1_user, self.area_a, "vol1")
        self.vol2 = self.volunteer(self.vol2_user, self.area_a, "vol2")
        self.vol3 = self.volunteer(self.vol3_user, self.area_a, "vol3", status="Pending")

    # ------------------------------------------------------------- helpers

    def as_user(self, user_id, role):
        client = app_module.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
            session["role"] = role
        return client

    def assign(self, client, volunteer_id, shift="morning", shelter_id=None, area_id=None, disaster_id=None):
        return client.post("/api/volunteer-assignments", json={
            "volunteer_id": volunteer_id,
            "disaster_id": disaster_id or self.disaster_a,
            "area_id": area_id or self.area_a,
            "shelter_id": shelter_id or self.shelter_a,
            "reporting_shift": shift,
            "assigned_role": "Shelter occupancy reporting",
        })

    def assign_ok(self, volunteer_id, shift="morning"):
        response = self.assign(self.as_user(self.coord_a, "coordinator"), volunteer_id, shift)
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["assignment_id"]

    def shelter_row(self, shelter_id=None):
        with self.connection.cursor() as cursor:
            self.connection.commit()
            cursor.execute("SELECT * FROM shelters WHERE shelter_id = %s", (shelter_id or self.shelter_a,))
            return cursor.fetchone()

    def submit(self, user_id, assignment_id, occupancy, **extra):
        client = self.as_user(user_id, "volunteer")
        return client.post("/api/volunteer/occupancy-reports", json={
            "assignment_id": assignment_id, "current_occupancy": occupancy, **extra,
        })

    # ------------------------------------------------- assignment validation

    def test_coordinator_can_assign_volunteer_to_shelter_with_shift(self):
        assignment_id = self.assign_ok(self.vol1, "morning")
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT * FROM volunteer_assignments WHERE assignment_id = %s", (assignment_id,))
            row = cursor.fetchone()
        self.assertEqual(row["shelter_id"], self.shelter_a)
        self.assertEqual(row["area_id"], self.area_a)
        self.assertEqual(row["reporting_shift"], "morning")
        self.assertEqual(row["assignment_type"], "shelter_reporting")

    def test_shelter_must_belong_to_selected_area(self):
        # ShelterC is in another area of the same disaster: wrong area -> 400.
        response = self.assign(self.as_user(self.coord_a, "coordinator"), self.vol1,
                               shelter_id=self.shelter_c)
        self.assertEqual(response.status_code, 400)

    def test_coordinator_cannot_reference_a_shelter_outside_their_scope(self):
        # ShelterB belongs to a different disaster entirely: refused by the scope guard.
        response = self.assign(self.as_user(self.coord_a, "coordinator"), self.vol1,
                               shelter_id=self.shelter_b)
        self.assertEqual(response.status_code, 403)

    def test_coordinator_outside_scope_cannot_assign(self):
        response = self.assign(self.as_user(self.coord_b, "coordinator"), self.vol1)
        self.assertEqual(response.status_code, 403)

    def test_unapproved_volunteer_cannot_be_assigned(self):
        response = self.assign(self.as_user(self.coord_a, "coordinator"), self.vol3)
        self.assertEqual(response.status_code, 409)

    def test_same_shelter_and_shift_cannot_have_two_reporters(self):
        self.assign_ok(self.vol1, "morning")
        response = self.assign(self.as_user(self.coord_a, "coordinator"), self.vol2, "morning")
        self.assertEqual(response.status_code, 409)

    def test_cannot_assign_to_temporarily_closed_shelter(self):
        with self.connection.cursor() as cursor:
            cursor.execute("UPDATE shelters SET status = 'temporarily_closed' WHERE shelter_id = %s", (self.shelter_a,))
        self.connection.commit()
        response = self.assign(self.as_user(self.coord_a, "coordinator"), self.vol1)
        self.assertEqual(response.status_code, 409)

    # ------------------------------------------------------- T01 / T02 / T06

    def test_t01_assigned_volunteer_report_is_accepted_but_not_official(self):
        assignment_id = self.assign_ok(self.vol1)
        response = self.submit(self.vol1_user, assignment_id, 60, new_arrivals=5, departures=1, remarks="ok")
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(response.get_json()["status"], "pending")
        # An unverified report must not touch the official occupancy.
        self.assertEqual(self.shelter_row()["occupied_count"], 20)

    def test_t02_volunteer_cannot_report_for_someone_elses_assignment(self):
        assignment_id = self.assign_ok(self.vol1)
        response = self.submit(self.vol2_user, assignment_id, 30)
        self.assertEqual(response.status_code, 403)

    def test_volunteer_without_shelter_assignment_is_denied(self):
        general = self.as_user(self.coord_a, "coordinator").post("/api/volunteer-assignments", json={
            "volunteer_id": self.vol1, "disaster_id": self.disaster_a, "area_id": self.area_a,
            "assigned_role": "First aid",
        })
        self.assertEqual(general.status_code, 201)
        response = self.submit(self.vol1_user, general.get_json()["assignment_id"], 30)
        self.assertEqual(response.status_code, 403)

    def test_t06_occupancy_above_capacity_is_rejected(self):
        assignment_id = self.assign_ok(self.vol1)
        response = self.submit(self.vol1_user, assignment_id, 101)
        self.assertEqual(response.status_code, 400)
        self.assertIn("capacity", response.get_json()["message"])

    def test_invalid_numbers_are_rejected(self):
        assignment_id = self.assign_ok(self.vol1)
        for payload in ({"current_occupancy": -1}, {"current_occupancy": 10, "new_arrivals": -3},
                        {"current_occupancy": 10, "departures": "abc"}, {"current_occupancy": 10.5},
                        {"current_occupancy": ""}):
            client = self.as_user(self.vol1_user, "volunteer")
            response = client.post("/api/volunteer/occupancy-reports",
                                   json={"assignment_id": assignment_id, **payload})
            self.assertEqual(response.status_code, 400, payload)

    def test_closed_disaster_stops_reporting(self):
        assignment_id = self.assign_ok(self.vol1)
        with self.connection.cursor() as cursor:
            cursor.execute("UPDATE disasters SET status = 'resolved' WHERE disaster_id = %s", (self.disaster_a,))
        self.connection.commit()
        self.assertEqual(self.submit(self.vol1_user, assignment_id, 30).status_code, 409)

    # ------------------------------------------------------------------ T03

    def test_t03_same_volunteer_cannot_submit_twice(self):
        assignment_id = self.assign_ok(self.vol1)
        self.assertEqual(self.submit(self.vol1_user, assignment_id, 30).status_code, 201)
        again = self.submit(self.vol1_user, assignment_id, 31)
        self.assertEqual(again.status_code, 409)
        self.assertTrue(again.get_json()["duplicate"])

    def test_t03_second_volunteer_for_same_slot_is_blocked(self):
        first = self.assign_ok(self.vol1, "morning")
        # Inserted directly: the API itself refuses two reporters for one slot.
        with self.connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO volunteer_assignments (volunteer_id, disaster_id, area_id, shelter_id, "
                "assignment_type, reporting_shift, assigned_role, assignment_status, assigned_by) "
                "VALUES (%s, %s, %s, %s, 'shelter_reporting', 'morning', 'x', 'assigned', 1)",
                (self.vol2, self.disaster_a, self.area_a, self.shelter_a),
            )
            second = cursor.lastrowid
        self.connection.commit()
        self.assertEqual(self.submit(self.vol1_user, first, 30).status_code, 201)
        response = self.submit(self.vol2_user, second, 31)
        self.assertEqual(response.status_code, 409)

    def test_database_unique_key_blocks_two_live_reports_but_not_after_rejection(self):
        assignment_id = self.assign_ok(self.vol1)
        self.assertEqual(self.submit(self.vol1_user, assignment_id, 30).status_code, 201)
        sql = (
            "INSERT INTO shelter_occupancy_reports (assignment_id, volunteer_id, shelter_id, disaster_id, "
            "area_id, report_date, reporting_shift, current_occupancy) "
            "SELECT assignment_id, volunteer_id, shelter_id, disaster_id, area_id, report_date, "
            "reporting_shift, 31 FROM shelter_occupancy_reports WHERE shelter_id = %s"
        )
        with self.connection.cursor() as cursor:
            with self.assertRaises(pymysql.err.IntegrityError):
                cursor.execute(sql, (self.shelter_a,))
            self.connection.rollback()
            cursor.execute("UPDATE shelter_occupancy_reports SET status = 'rejected' WHERE shelter_id = %s",
                           (self.shelter_a,))
            cursor.execute(sql, (self.shelter_a,))  # slot is free again
        self.connection.commit()

    # ------------------------------------------------------------- T04 / T05

    def test_t04_approval_replaces_occupancy_with_the_snapshot(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 60, new_arrivals=40).get_json()["report_id"]
        coordinator = self.as_user(self.coord_a, "coordinator")
        response = coordinator.put(f"/api/occupancy-reports/{report_id}/review", json={"decision": "approve"})
        self.assertEqual(response.status_code, 200, response.get_json())
        shelter = self.shelter_row()
        # 20 official before, 60 reported: the result is 60, never 80.
        self.assertEqual(shelter["occupied_count"], 60)
        self.assertEqual(shelter["occupancy_source"], "volunteer_report")
        self.assertIsNotNone(shelter["occupancy_verified_at"])
        detail = coordinator.get(f"/api/occupancy-reports/{report_id}").get_json()
        self.assertEqual(detail["report"]["official_before"], 20)
        self.assertEqual(detail["report"]["official_after"], 60)
        self.assertEqual([h["to_status"] for h in detail["history"]], ["pending", "verified"])

    def test_approval_at_capacity_marks_shelter_full(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 100).get_json()["report_id"]
        self.as_user(self.coord_a, "coordinator").put(
            f"/api/occupancy-reports/{report_id}/review", json={"decision": "approve"})
        self.assertEqual(self.shelter_row()["status"], "full")

    def test_t05_rejection_needs_reason_and_leaves_shelter_unchanged(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 70).get_json()["report_id"]
        coordinator = self.as_user(self.coord_a, "coordinator")
        no_reason = coordinator.put(f"/api/occupancy-reports/{report_id}/review", json={"decision": "reject"})
        self.assertEqual(no_reason.status_code, 400)
        rejected = coordinator.put(f"/api/occupancy-reports/{report_id}/review",
                                   json={"decision": "reject", "remarks": "Count looks wrong"})
        self.assertEqual(rejected.status_code, 200)
        shelter = self.shelter_row()
        self.assertEqual(shelter["occupied_count"], 20)
        self.assertEqual(shelter["occupancy_source"], "manual")
        # The slot is open again, so the volunteer can resubmit a corrected count.
        self.assertEqual(self.submit(self.vol1_user, assignment_id, 65).status_code, 201)

    def test_report_cannot_be_reviewed_twice(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 50).get_json()["report_id"]
        coordinator = self.as_user(self.coord_a, "coordinator")
        self.assertEqual(coordinator.put(f"/api/occupancy-reports/{report_id}/review",
                                         json={"decision": "approve"}).status_code, 200)
        self.assertEqual(coordinator.put(f"/api/occupancy-reports/{report_id}/review",
                                         json={"decision": "approve"}).status_code, 409)

    def test_older_snapshot_cannot_overwrite_a_newer_approved_one(self):
        morning = self.assign_ok(self.vol1, "morning")
        evening = self.assign_ok(self.vol2, "evening")
        morning_report = self.submit(self.vol1_user, morning, 40).get_json()["report_id"]
        evening_report = self.submit(self.vol2_user, evening, 55).get_json()["report_id"]
        coordinator = self.as_user(self.coord_a, "coordinator")
        self.assertEqual(coordinator.put(f"/api/occupancy-reports/{evening_report}/review",
                                         json={"decision": "approve"}).status_code, 200)
        stale = coordinator.put(f"/api/occupancy-reports/{morning_report}/review", json={"decision": "approve"})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.shelter_row()["occupied_count"], 55)

    # -------------------------------------------------- scope and permissions

    def test_t16_unrelated_coordinator_cannot_see_or_review(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 50).get_json()["report_id"]
        other = self.as_user(self.coord_b, "coordinator")
        listing = other.get("/api/occupancy-reports").get_json()
        self.assertNotIn(report_id, [r["report_id"] for r in listing["reports"]])
        self.assertEqual(other.get(f"/api/occupancy-reports/{report_id}").status_code, 403)
        self.assertEqual(other.put(f"/api/occupancy-reports/{report_id}/review",
                                   json={"decision": "approve"}).status_code, 403)
        self.assertEqual(self.shelter_row()["occupied_count"], 20)

    def test_assigned_coordinator_and_admin_see_the_report(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 50).get_json()["report_id"]
        for user_id, role in ((self.coord_a, "coordinator"), (self.admin_id, "admin")):
            rows = self.as_user(user_id, role).get("/api/occupancy-reports?status=pending").get_json()["reports"]
            self.assertIn(report_id, [r["report_id"] for r in rows])

    def test_t17_volunteer_cannot_use_coordinator_endpoints(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 50).get_json()["report_id"]
        volunteer = self.as_user(self.vol1_user, "volunteer")
        self.assertEqual(volunteer.get("/api/occupancy-reports").status_code, 403)
        self.assertEqual(volunteer.put(f"/api/occupancy-reports/{report_id}/review",
                                       json={"decision": "approve"}).status_code, 403)

    def test_coordinator_cannot_submit_volunteer_reports(self):
        assignment_id = self.assign_ok(self.vol1)
        client = self.as_user(self.coord_a, "coordinator")
        response = client.post("/api/volunteer/occupancy-reports",
                               json={"assignment_id": assignment_id, "current_occupancy": 30})
        self.assertEqual(response.status_code, 403)

    # ------------------------------------------------------ volunteer screens

    def test_my_shelters_lists_slots_and_history(self):
        assignment_id = self.assign_ok(self.vol1, "morning")
        self.submit(self.vol1_user, assignment_id, 50)
        volunteer = self.as_user(self.vol1_user, "volunteer")
        shelters = volunteer.get("/api/volunteer/my-shelters").get_json()["shelters"]
        self.assertEqual(len(shelters), 1)
        self.assertEqual(shelters[0]["slots"], [{"shift": "morning", "state": "yours_pending"}])
        reports = volunteer.get("/api/volunteer/occupancy-reports").get_json()["reports"]
        self.assertEqual(reports[0]["status"], "pending")

    def test_volunteer_dashboard_shows_shelter_assignment(self):
        self.assign_ok(self.vol1, "evening")
        data = self.as_user(self.vol1_user, "volunteer").get("/api/volunteer/my-dashboard").get_json()
        item = data["assignments"][0]
        self.assertEqual(item["assignment_type"], "shelter_reporting")
        self.assertEqual(item["reporting_shift"], "evening")
        self.assertIn("ShelterA", item["assigned_shelter_name"])

    # ------------------------------------------------- manual vs reported data

    def test_manual_edit_is_labelled_manual_again(self):
        assignment_id = self.assign_ok(self.vol1)
        report_id = self.submit(self.vol1_user, assignment_id, 50).get_json()["report_id"]
        coordinator = self.as_user(self.coord_a, "coordinator")
        coordinator.put(f"/api/occupancy-reports/{report_id}/review", json={"decision": "approve"})
        self.assertEqual(self.shelter_row()["occupancy_source"], "volunteer_report")
        edit = coordinator.put(f"/api/shelters/{self.shelter_a}", json={"occupied_count": 45})
        self.assertEqual(edit.status_code, 200, edit.get_json())
        shelter = self.shelter_row()
        self.assertEqual(shelter["occupied_count"], 45)
        self.assertEqual(shelter["occupancy_source"], "manual")
        self.assertIsNone(shelter["occupancy_verified_at"])


if __name__ == "__main__":
    unittest.main()
