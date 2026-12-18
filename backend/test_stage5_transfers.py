import copy
import os
import sys
import unittest
from decimal import Decimal
from unittest.mock import patch

from flask import Flask, g, session
import pymysql

sys.path.insert(0, os.path.dirname(__file__))

import scope as scope_module
from routes import (
    allocation_routes,
    resource_routes,
    volunteer_dashboard_routes,
    volunteer_routes,
)


class MemoryDatabase:
    def __init__(self):
        self.tables = {
            "locations": {
                1: {
                    "location_id": 1, "location_type": "City",
                    "parent_location_id": None, "location_name": "Source",
                },
                2: {
                    "location_id": 2, "location_type": "City",
                    "parent_location_id": None, "location_name": "Destination",
                },
            },
            "disaster_areas": {(1, 1), (1, 2)},
            "disasters": {
                1: {
                    "disaster_id": 1, "location_id": 1,
                    "disaster_type": "Flood", "status": "active",
                },
            },
            "impacts": [
                {
                    "impact_id": 1, "disaster_id": 1, "location_id": 1,
                    "affected_population": 100, "statistics_date": "2026-01-01",
                    "verification_status": "verified",
                },
                {
                    "impact_id": 2, "disaster_id": 1, "location_id": 2,
                    "affected_population": 200, "statistics_date": "2026-01-01",
                    "verification_status": "verified",
                },
            ],
            "resources": {
                101: {
                    "resource_id": 101, "location_id": 1,
                    "resource_name": "Blankets", "category": "Shelter",
                    "quantity_available": Decimal("1000.00"),
                    "unit": "pieces", "minimum_stock": Decimal("100.00"),
                },
                102: {
                    "resource_id": 102, "location_id": 2,
                    "resource_name": "Blankets", "category": "Shelter",
                    "quantity_available": Decimal("0.00"),
                    "unit": "pieces", "minimum_stock": Decimal("0.00"),
                },
            },
            "allocations": {},
            "volunteers": {
                201: {
                    "volunteer_id": 201, "user_id": 301,
                    "location_id": 2, "availability": "available",
                    "verification_status": "Approved",
                    "full_name": "Available Volunteer",
                },
            },
            "assignments": {},
        }
        self.next_allocation_id = 1
        self.next_assignment_id = 1
        self.fail_source_update = False
        self.fail_destination_update = False
        self.fail_reservation_query_once = False

    def connect(self):
        return MemoryConnection(self)


class MemoryConnection:
    def __init__(self, database):
        self.database = database
        self.snapshot = copy.deepcopy(database.tables)
        self.committed = False
        self.db = self

    def cursor(self):
        return MemoryCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.database.tables = copy.deepcopy(self.snapshot)
        self.committed = True

    def close(self):
        if not self.committed:
            self.rollback()


class MemoryCursor:
    def __init__(self, connection):
        self.connection = connection
        self.database = connection.database
        self.rows = []
        self.rowcount = 0
        self.lastrowid = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def execute(self, query, parameters=()):
        sql = " ".join(query.split()).lower()
        p = tuple(parameters or ())
        db = self.database.tables
        self.rows = []
        self.rowcount = 0
        self.lastrowid = None

        if sql == "set session transaction isolation level read committed":
            return

        if sql.startswith("select location_id from disaster_areas"):
            if " in (" in sql:
                disaster_id, *area_ids = p
                self.rows = [
                    {"location_id": area_id}
                    for area_id in area_ids
                    if (disaster_id, area_id) in db["disaster_areas"]
                ]
            else:
                self.rows = [
                    {"location_id": area_id}
                    for disaster_id, area_id in db["disaster_areas"]
                    if disaster_id == p[0]
                ]
        elif sql.startswith("select 1 from disaster_areas"):
            if (p[0], p[1]) in db["disaster_areas"]:
                self.rows = [{"1": 1}]
        elif sql.startswith("select location_id, location_type, parent_location_id from locations"):
            row = db["locations"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select location_id, location_type from locations"):
            row = db["locations"].get(p[0])
            self.rows = [{
                "location_id": row["location_id"],
                "location_type": row["location_type"],
            }] if row else []
        elif sql.startswith("select location_id from locations where location_id = %s"):
            row = db["locations"].get(p[0])
            self.rows = [{"location_id": p[0]}] if row else []
        elif sql.startswith("select location_name from locations where location_id in"):
            self.rows = [
                {"location_name": db["locations"][ident]["location_name"]}
                for ident in p if ident in db["locations"]
            ]
        elif sql.startswith("select r.resource_id from resources as r inner join locations as l"):
            area_ids = set(p)
            self.rows = [
                {"resource_id": row["resource_id"]}
                for row in db["resources"].values()
                if self._area(row["location_id"]) in area_ids
            ]
        elif sql.startswith("select r.resource_id, r.location_id, r.resource_name") and "where r.resource_id" in sql:
            row = db["resources"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select r.resource_id, r.location_id, r.resource_name"):
            area_ids = set(p)
            self.rows = [
                {**copy.deepcopy(row),
                 "parent_location_id": db["locations"][row["location_id"]]["parent_location_id"]}
                for row in sorted(
                    db["resources"].values(),
                    key=lambda item: item["resource_id"],
                )
                if self._area(row["location_id"]) in area_ids
            ]
        elif sql.startswith("select resource_id, location_id, resource_name"):
            row = db["resources"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select resource_id, location_id, quantity_available"):
            row = db["resources"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select resource_id from resources where resource_id = %s for update"):
            row = db["resources"].get(p[0])
            self.rows = [{"resource_id": p[0]}] if row else []
        elif sql.startswith("select count(*) as active_count from resource_allocations"):
            resource_id = p[0]
            self.rows = [{
                "active_count": sum(
                    row["resource_id"] == resource_id
                    and row["allocation_status"] in {"pending", "approved", "dispatched"}
                    for row in db["allocations"].values()
                ),
            }]
        elif sql.startswith("select resource_id, quantity_allocated from resource_allocations"):
            if self.database.fail_reservation_query_once:
                self.database.fail_reservation_query_once = False
                raise pymysql.err.OperationalError(1213, "Injected deadlock")
            resource_ids = set(p[:-1] if "allocation_id <>" in sql else p)
            exclude_id = p[-1] if "allocation_id <>" in sql else None
            self.rows = [
                {
                    "resource_id": row["resource_id"],
                    "quantity_allocated": row["quantity_allocated"],
                }
                for ident, row in db["allocations"].items()
                if row["resource_id"] in resource_ids
                and ident != exclude_id
                and row["allocation_status"] in {"pending", "approved", "dispatched"}
                and not row["source_stock_moved"]
            ]
        elif sql.startswith("select s.shelter_id, s.location_id as shelter_location_id"):
            self.rows = []
        elif sql.startswith("select impact_id, disaster_id, location_id"):
            self.rows = copy.deepcopy(db["impacts"])
        elif sql.startswith("select a.allocation_id, a.quantity_allocated, r.resource_name"):
            disaster_id, area_id = p[:2]
            exclude_id = p[2] if len(p) > 2 else None
            self.rows = [
                {
                    "allocation_id": ident,
                    "quantity_allocated": row["quantity_allocated"],
                    "resource_name": db["resources"][row["resource_id"]]["resource_name"],
                    "category": db["resources"][row["resource_id"]]["category"],
                    "unit": db["resources"][row["resource_id"]]["unit"],
                }
                for ident, row in db["allocations"].items()
                if ident != exclude_id
                and row["disaster_id"] == disaster_id
                and row["destination_location_id"] == area_id
                and row["destination_shelter_id"] is None
                and row["allocation_status"] in {"pending", "approved", "dispatched"}
            ]
        elif sql.startswith("select a.allocation_id, a.disaster_id, a.resource_id"):
            ident = p[0]
            allocation = db["allocations"].get(ident)
            if allocation:
                resource = db["resources"][allocation["resource_id"]]
                source = db["locations"][resource["location_id"]]
                destination = db["locations"][allocation["destination_location_id"]]
                source_area_id = source["parent_location_id"] or source["location_id"]
                destination_area_id = (
                    destination["parent_location_id"] or destination["location_id"]
                )
                self.rows = [{
                    **copy.deepcopy(allocation),
                    "resource_name": resource["resource_name"],
                    "unit": resource["unit"],
                    "source_location_id": resource["location_id"],
                    "source_parent_id": source["parent_location_id"],
                    "destination_type": destination["location_type"],
                    "destination_parent_id": destination["parent_location_id"],
                    "destination_name": destination["location_name"],
                    "source_area_name": db["locations"][source_area_id]["location_name"],
                    "destination_area_name": db["locations"][destination_area_id]["location_name"],
                }]
        elif sql.startswith("select * from resource_allocations where allocation_id"):
            row = db["allocations"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select allocation_status from resource_allocations where allocation_id"):
            row = db["allocations"].get(p[0])
            self.rows = [{
                "allocation_status": row["allocation_status"],
            }] if row and row["disaster_id"] == p[1] else []
        elif sql.startswith("select a.allocation_status, a.disaster_id"):
            allocation_id, disaster_id = p
            allocation = db["allocations"].get(allocation_id)
            if allocation and allocation["disaster_id"] == disaster_id:
                resource = db["resources"][allocation["resource_id"]]
                source = db["locations"][resource["location_id"]]
                destination = db["locations"][allocation["destination_location_id"]]
                self.rows = [{
                    "allocation_status": allocation["allocation_status"],
                    "disaster_id": disaster_id,
                    "destination_shelter_id": allocation["destination_shelter_id"],
                    "source_area_id": source["parent_location_id"] or source["location_id"],
                    "destination_area_id": (
                        destination["parent_location_id"]
                        or destination["location_id"]
                    ),
                    "destination_type": destination["location_type"],
                }]
        elif sql.startswith("select r.resource_id, r.location_id, r.resource_name") and "from resources as r where r.resource_id" in sql:
            row = db["resources"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select resource_id, location_id, resource_name, category, quantity_available, unit, minimum_stock from resources"):
            row = db["resources"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select resource_id, quantity_available from resources where location_id"):
            location_id, name, category, unit = p
            self.rows = [
                {
                    "resource_id": row["resource_id"],
                    "quantity_available": row["quantity_available"],
                }
                for row in db["resources"].values()
                if row["location_id"] == location_id
                and row["resource_name"].lower() == name.lower()
                and row["category"].lower() == category.lower()
                and row["unit"].lower() == unit.lower()
            ][:1]
        elif sql.startswith("select allocation_id, volunteer_id, assignment_status from volunteer_assignments where disaster_id"):
            disaster_id, marker = p
            active_only = "assignment_status in ('assigned', 'in_progress')" in sql
            self.rows = [
                {
                    "assignment_id": ident,
                    "volunteer_id": row["volunteer_id"],
                    "assignment_status": row["assignment_status"],
                }
                for ident, row in sorted(db["assignments"].items(), reverse=True)
                if row["disaster_id"] == disaster_id
                and marker in row["notes"]
                and (not active_only or row["assignment_status"] in {"assigned", "in_progress"})
            ][:1]
        elif sql.startswith("select assignment_id, volunteer_id from volunteer_assignments where disaster_id"):
            disaster_id, marker = p
            self.rows = [
                {"assignment_id": ident, "volunteer_id": row["volunteer_id"]}
                for ident, row in sorted(db["assignments"].items(), reverse=True)
                if row["disaster_id"] == disaster_id and marker in row["notes"]
                and row["assignment_status"] in {"assigned", "in_progress"}
            ][:1]
        elif sql.startswith("select volunteer_id, location_id, availability, verification_status from volunteers"):
            row = db["volunteers"].get(p[0])
            self.rows = [{
                "volunteer_id": row["volunteer_id"],
                "location_id": row["location_id"],
                "availability": row["availability"],
                "verification_status": row.get("verification_status", "Approved"),
            }] if row else []
        elif sql.startswith("select disaster_id, location_id, disaster_type, status from disasters"):
            row = db["disasters"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select status from disasters where disaster_id"):
            row = db["disasters"].get(p[0])
            self.rows = [{"status": row["status"]}] if row else []
        elif sql.startswith("select 1 from locations as volunteer_location"):
            volunteer_location_id, area_id = p
            if self._area(volunteer_location_id) == area_id:
                self.rows = [{"1": 1}]
        elif sql.startswith("select assignment_id from volunteer_assignments where volunteer_id"):
            volunteer_id = p[0]
            self.rows = [
                {"assignment_id": ident}
                for ident, row in db["assignments"].items()
                if row["volunteer_id"] == volunteer_id
                and row["assignment_status"] in {"assigned", "in_progress"}
            ][:1]
        elif sql.startswith("select assignment_id from volunteer_assignments where disaster_id"):
            disaster_id, marker = p
            self.rows = [
                {"assignment_id": ident}
                for ident, row in db["assignments"].items()
                if row["disaster_id"] == disaster_id and marker in row["notes"]
                and row["assignment_status"] in {"assigned", "in_progress"}
            ][:1]
        elif sql.startswith("select v.volunteer_id") and "from volunteers as v inner join users as u" in sql:
            user_id = p[0]
            row = next(
                (item for item in db["volunteers"].values()
                 if item["user_id"] == user_id),
                None,
            )
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select disaster_id, notes from volunteer_assignments"):
            row = db["assignments"].get(p[0])
            self.rows = [{
                "disaster_id": row["disaster_id"], "notes": row["notes"],
            }] if row else []
        elif sql.startswith("select assignment_id, volunteer_id, assignment_status, disaster_id, notes from volunteer_assignments"):
            row = db["assignments"].get(p[0])
            self.rows = [copy.deepcopy(row)] if row else []
        elif sql.startswith("select assignment_id, volunteer_id, assignment_status from volunteer_assignments"):
            row = db["assignments"].get(p[0])
            self.rows = [{
                "assignment_id": row["assignment_id"],
                "volunteer_id": row["volunteer_id"],
                "assignment_status": row["assignment_status"],
            }] if row else []
        elif sql.startswith("select count(*) as active_count from volunteer_assignments"):
            volunteer_id = p[0]
            self.rows = [{
                "active_count": sum(
                    item["volunteer_id"] == volunteer_id
                    and item["assignment_status"] in {"assigned", "in_progress"}
                    for item in db["assignments"].values()
                ),
            }]
        elif sql.startswith("insert into resource_allocations"):
            ident = self.database.next_allocation_id
            self.database.next_allocation_id += 1
            resource_id, disaster_id, destination_id, quantity, allocated_by, notes = p
            db["allocations"][ident] = {
                "allocation_id": ident,
                "resource_id": resource_id,
                "disaster_id": disaster_id,
                "destination_location_id": destination_id,
                "destination_shelter_id": None,
                "quantity_allocated": Decimal(str(quantity)),
                "allocation_status": "pending",
                "source_stock_moved": 0,
                "allocated_by": allocated_by,
                "notes": notes,
            }
            self.lastrowid = ident
            self.rowcount = 1
        elif sql.startswith("insert into volunteer_assignments"):
            ident = self.database.next_assignment_id
            self.database.next_assignment_id += 1
            (volunteer_id, disaster_id, _area_id, _shelter_id, _type,
             _shift, role, assigned_by, notes) = p
            db["assignments"][ident] = {
                "assignment_id": ident,
                "volunteer_id": volunteer_id,
                "disaster_id": disaster_id,
                "assigned_role": role,
                "assignment_status": "assigned",
                "assigned_by": assigned_by,
                "notes": notes,
            }
            self.lastrowid = ident
            self.rowcount = 1
        elif sql.startswith("update resources set quantity_available = quantity_available -"):
            quantity, resource_id, minimum = p
            if self.database.fail_source_update:
                raise RuntimeError("Injected source update failure")
            row = db["resources"][resource_id]
            if row["quantity_available"] < Decimal(str(minimum)):
                self.rowcount = 0
            else:
                row["quantity_available"] -= Decimal(str(quantity))
                self.rowcount = 1
        elif sql.startswith("update resources set quantity_available = quantity_available +"):
            quantity, resource_id = p
            row = db["resources"][resource_id]
            if resource_id == 102 and self.database.fail_destination_update:
                raise RuntimeError("Injected destination update failure")
            row["quantity_available"] += Decimal(str(quantity))
            self.rowcount = 1
        elif sql.startswith("delete from resources where resource_id"):
            del db["resources"][p[0]]
            self.rowcount = 1
        elif sql.startswith("update volunteers set availability = 'assigned'"):
            db["volunteers"][p[0]]["availability"] = "assigned"
            self.rowcount = 1
        elif sql.startswith("update volunteers set availability = 'available'"):
            volunteer_id = p[0]
            if volunteer_id in db["volunteers"]:
                db["volunteers"][volunteer_id]["availability"] = "available"
                self.rowcount = 1
        elif sql.startswith("update volunteer_assignments set assignment_status = 'completed'"):
            row = db["assignments"][p[0]]
            row["assignment_status"] = "completed"
            self.rowcount = 1
        elif sql.startswith("update volunteer_assignments set assignment_status = 'cancelled'"):
            row = db["assignments"][p[0]]
            row["assignment_status"] = "cancelled"
            self.rowcount = 1
        elif sql.startswith("update resource_allocations set allocation_status = %s"):
            status = p[0]
            if "source_stock_moved = 1" in sql:
                _, notes, ident = p
                row = db["allocations"][ident]
                row["allocation_status"] = status
                row["source_stock_moved"] = 1
                row["notes"] = notes
            elif "dispatched_at = current_timestamp" in sql:
                _, notes, ident, expected = p
                row = db["allocations"].get(ident)
                if row and row["allocation_status"] == expected:
                    row["allocation_status"] = status
                    row["notes"] = notes
                    self.rowcount = 1
                    return
                self.rowcount = 0
                return
            else:
                _, notes, ident, expected = p
                row = db["allocations"].get(ident)
                if row and row["allocation_status"] == expected:
                    row["allocation_status"] = status
                    row["notes"] = notes
                else:
                    self.rowcount = 0
                    return
            self.rowcount = 1
        else:
            raise AssertionError(f"Unhandled test SQL: {sql}")

        if self.rows:
            self.rowcount = len(self.rows)

    def _area(self, location_id):
        location = self.database.tables["locations"].get(location_id)
        if not location:
            return None
        return location["parent_location_id"] or location_id


class TransferWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.database = MemoryDatabase()
        self.app = Flask(__name__)
        self.app.secret_key = "isolated-test-key"
        self.app.register_blueprint(allocation_routes.allocation_bp, url_prefix="/api")
        self.app.register_blueprint(volunteer_routes.volunteer_bp, url_prefix="/api")
        self.app.register_blueprint(
            volunteer_dashboard_routes.volunteer_dashboard_bp, url_prefix="/api"
        )
        self.app.register_blueprint(resource_routes.resource_bp, url_prefix="/api")
        self.app.config["test_scope"] = None

        @self.app.before_request
        def set_test_scope():
            g.scope = self.app.config["test_scope"]

        self.client = self.app.test_client()
        self.patches = [
            patch.object(module, "get_db_connection", self.database.connect)
            for module in (
                allocation_routes,
                resource_routes,
                volunteer_routes,
                volunteer_dashboard_routes,
            )
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def set_user(self, role="admin", user_id=1):
        with self.client.session_transaction() as state:
            state["user_id"] = user_id
            state["role"] = role

    def create_transfer(self, quantity="150"):
        self.set_user()
        response = self.client.post("/api/allocations/from-recommendation", json={
            "resource_id": 101,
            "disaster_id": 1,
            "source_area_id": 1,
            "destination_area_id": 2,
            "area_id": 1,
            "destination_location_id": 2,
            "resource_key": "blankets",
            "quantity_allocated": quantity,
            "days": 7,
            "household_size": 5,
            "coverage_pct": 100,
        })
        return response

    def approve(self, allocation_id, role="admin"):
        self.set_user(role)
        return self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "approved"},
        )

    def test_valid_recommendation_is_pending_and_approval_reserves_not_deducts(self):
        created = self.create_transfer()
        self.assertEqual(created.status_code, 201)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )
        allocation_id = created.json["allocation_id"]
        approved = self.approve(allocation_id)
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )
        self.assertEqual(
            self.database.tables["allocations"][allocation_id]["source_stock_moved"],
            0,
        )

    def test_request_above_transferable_stock_or_shortage_is_rejected(self):
        response = self.create_transfer("250")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.database.tables["allocations"], {})

    def test_resource_with_active_allocation_cannot_be_deleted(self):
        created = self.create_transfer()
        self.assertEqual(created.status_code, 201)
        self.set_user()
        result = self.client.delete("/api/resources/101")
        self.assertEqual(result.status_code, 409)
        self.assertIn(101, self.database.tables["resources"])
        self.assertIn(created.json["allocation_id"], self.database.tables["allocations"])

    def test_resolved_disaster_rejects_new_transfer(self):
        self.database.tables["disasters"][1]["status"] = "resolved"
        response = self.create_transfer()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.database.tables["allocations"], {})
        self.database.tables["disasters"][1]["status"] = "active"
        created = self.create_transfer()
        self.assertEqual(created.status_code, 201)
        self.database.tables["disasters"][1]["status"] = "closed"
        approved = self.approve(created.json["allocation_id"])
        self.assertEqual(approved.status_code, 409)
        self.assertEqual(
            self.database.tables["allocations"][created.json["allocation_id"]][
                "allocation_status"
            ],
            "pending",
        )

    def test_two_pending_allocations_cannot_reserve_the_same_surplus(self):
        first = self.create_transfer("200")
        self.assertEqual(first.status_code, 201)
        second_id = 2
        self.database.tables["allocations"][second_id] = {
            **self.database.tables["allocations"][first.json["allocation_id"]],
            "allocation_id": second_id,
            "quantity_allocated": Decimal("200"),
        }
        self.database.next_allocation_id = 3
        result = self.approve(first.json["allocation_id"])
        self.assertEqual(result.status_code, 409)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )

    def test_deadlock_rolls_back_and_returns_retryable_conflict(self):
        self.database.fail_reservation_query_once = True
        conflicted = self.create_transfer()
        self.assertEqual(conflicted.status_code, 409)
        self.assertIn("Please retry", conflicted.json["message"])
        self.assertEqual(self.database.tables["allocations"], {})

        retried = self.create_transfer()
        self.assertEqual(retried.status_code, 201)
        self.assertEqual(len(self.database.tables["allocations"]), 1)

    def test_approval_rechecks_current_stock_and_shortage(self):
        created = self.create_transfer()
        self.assertEqual(created.status_code, 201)
        self.database.tables["resources"][101]["quantity_available"] = Decimal("200")
        result = self.approve(created.json["allocation_id"])
        self.assertEqual(result.status_code, 409)

    def test_dispatch_requires_manual_available_volunteer_assignment(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.assertEqual(self.approve(allocation_id).status_code, 200)
        dispatch = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        self.assertEqual(dispatch.status_code, 409)

    def test_available_volunteer_is_assigned_with_transfer_details(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        result = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201,
            "disaster_id": 1,
            "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
            "delivery_instructions": "Use the eastern access road.",
        })
        self.assertEqual(result.status_code, 201)
        task = self.database.tables["assignments"][result.json["assignment_id"]]
        self.assertIn(f"[ReliefSync allocation:A{allocation_id}]", task["notes"])
        self.assertIn("Disaster ID: 1", task["notes"])
        self.assertIn("Blankets", task["notes"])
        self.assertIn("Source area: Source", task["notes"])
        self.assertIn("Destination area: Destination", task["notes"])
        self.assertIn("eastern access road", task["notes"])
        self.set_user("volunteer", 301)
        premature_completion = self.client.put(
            f"/api/volunteer/my-assignments/{result.json['assignment_id']}",
            json={"assignment_status": "completed"},
        )
        self.assertEqual(premature_completion.status_code, 409)

    def test_unapproved_volunteer_cannot_be_assigned(self):
        self.set_user()
        self.database.tables["volunteers"][201]["verification_status"] = "Pending"
        result = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201,
            "disaster_id": 1,
            "area_id": 2,
            "assigned_role": "Relief support",
        })
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.database.tables["assignments"], {})

    def test_coordinator_cannot_update_transport_task_outside_source_scope(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        assigned = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.assertEqual(assigned.status_code, 201)
        self.app.config["test_scope"] = scope_module.Scope(
            disasters={1},
            pairs={(1, 2)},
            areas={2},
            locations={2},
        )
        self.set_user("coordinator", 8)
        result = self.client.put(
            f"/api/volunteer-assignments/{assigned.json['assignment_id']}",
            json={"assignment_status": "in_progress"},
        )
        self.assertEqual(result.status_code, 403)

    def test_volunteer_with_active_assignment_is_rejected_even_if_availability_is_stale(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        first = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.assertEqual(first.status_code, 201)
        self.database.tables["volunteers"][201]["availability"] = "available"
        second = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Relief support",
        })
        self.assertEqual(second.status_code, 409)

    def test_dispatch_does_not_move_stock_and_verified_delivery_moves_it_once(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        assigned = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.assertEqual(assigned.status_code, 201)
        dispatched = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        self.assertEqual(dispatched.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )

        self.set_user("volunteer", 301)
        completed = self.client.put(
            f"/api/volunteer/my-assignments/{assigned.json['assignment_id']}",
            json={"assignment_status": "completed"},
        )
        self.assertEqual(completed.status_code, 200)

        self.set_user()
        delivered = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "delivered", "delivery_verified": True},
        )
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("850.00"),
        )
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("150.00"),
        )
        self.assertEqual(
            self.database.tables["allocations"][allocation_id]["source_stock_moved"],
            1,
        )
        duplicate = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "delivered", "delivery_verified": True},
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("150.00"),
        )

    def test_legacy_dispatched_delivery_does_not_deduct_source_twice(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.assertEqual(self.approve(allocation_id).status_code, 200)
        self.set_user()
        assigned = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.assertEqual(assigned.status_code, 201)
        self.assertEqual(self.database.tables["allocations"][allocation_id]["source_stock_moved"], 0)
        dispatched = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        self.assertEqual(dispatched.status_code, 200)
        self.set_user("volunteer", 301)
        completed = self.client.put(
            f"/api/volunteer/my-assignments/{assigned.json['assignment_id']}",
            json={"assignment_status": "completed"},
        )
        self.assertEqual(completed.status_code, 200)

        self.database.tables["resources"][101]["quantity_available"] = Decimal("850")
        self.database.tables["allocations"][allocation_id]["source_stock_moved"] = 1
        self.set_user()
        delivered = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "delivered", "delivery_verified": True},
        )
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("850"),
        )
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("150"),
        )

        repeated = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "delivered", "delivery_verified": True},
        )
        self.assertEqual(repeated.status_code, 409)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("850"),
        )
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("150"),
        )

    def test_delivery_failure_rolls_back_both_inventory_changes(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        assigned = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        self.set_user("volunteer", 301)
        self.client.put(
            f"/api/volunteer/my-assignments/{assigned.json['assignment_id']}",
            json={"assignment_status": "completed"},
        )
        self.set_user()
        self.database.fail_destination_update = True
        with self.assertLogs(level="ERROR"):
            result = self.client.put(
                f"/api/allocations/{allocation_id}",
                json={"allocation_status": "delivered", "delivery_verified": True},
            )
        self.assertEqual(result.status_code, 500)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("0.00"),
        )
        self.assertEqual(
            self.database.tables["allocations"][allocation_id]["allocation_status"],
            "dispatched",
        )

    def test_source_update_failure_does_not_add_destination_inventory(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        assigned = self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        self.set_user("volunteer", 301)
        self.client.put(
            f"/api/volunteer/my-assignments/{assigned.json['assignment_id']}",
            json={"assignment_status": "completed"},
        )
        self.set_user()
        self.database.fail_source_update = True
        with self.assertLogs(level="ERROR"):
            result = self.client.put(
                f"/api/allocations/{allocation_id}",
                json={"allocation_status": "delivered", "delivery_verified": True},
            )
        self.assertEqual(result.status_code, 500)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )
        self.assertEqual(
            self.database.tables["resources"][102]["quantity_available"],
            Decimal("0.00"),
        )

    def test_cancel_before_delivery_releases_reservation_without_stock_change(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        result = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "cancelled"},
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )
        self.assertEqual(
            self.database.tables["allocations"][allocation_id]["source_stock_moved"],
            0,
        )

    def test_legacy_approved_allocation_restores_once_on_cancellation(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.database.tables["allocations"][allocation_id]["allocation_status"] = "approved"
        self.database.tables["allocations"][allocation_id]["source_stock_moved"] = 1
        self.database.tables["resources"][101]["quantity_available"] = Decimal("850")
        cancelled = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "cancelled"},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000"),
        )
        repeated = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "cancelled"},
        )
        self.assertEqual(repeated.status_code, 409)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000"),
        )

    def test_dispatched_cancellation_requires_confirmed_return(self):
        created = self.create_transfer()
        allocation_id = created.json["allocation_id"]
        self.approve(allocation_id)
        self.set_user()
        self.client.post("/api/volunteer-assignments", json={
            "volunteer_id": 201, "disaster_id": 1, "area_id": 2,
            "assigned_role": "Resource transfer driver",
            "allocation_id": allocation_id,
        })
        self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "dispatched"},
        )
        failed = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "cancelled"},
        )
        self.assertEqual(failed.status_code, 400)
        returned = self.client.put(
            f"/api/allocations/{allocation_id}",
            json={"allocation_status": "cancelled", "return_confirmed": True},
        )
        self.assertEqual(returned.status_code, 200)
        self.assertEqual(
            self.database.tables["resources"][101]["quantity_available"],
            Decimal("1000.00"),
        )

    def test_volunteer_cannot_approve_allocation(self):
        created = self.create_transfer()
        result = self.approve(created.json["allocation_id"], role="volunteer")
        self.assertEqual(result.status_code, 403)

    def test_coordinator_cannot_manage_transfer_outside_area_scope(self):
        self.app.config["test_scope"] = scope_module.Scope(
            disasters={1},
            pairs={(1, 2)},
            areas={2},
            locations={2},
        )
        self.set_user("coordinator", 8)
        result = self.client.post("/api/allocations/from-recommendation", json={
            "resource_id": 101, "disaster_id": 1, "source_area_id": 1,
            "destination_area_id": 2, "area_id": 1,
            "destination_location_id": 2, "resource_key": "blankets",
            "quantity_allocated": 100, "days": 7,
            "household_size": 5, "coverage_pct": 100,
        })
        self.assertEqual(result.status_code, 403)
        self.assertEqual(self.database.tables["allocations"], {})

    def test_existing_non_transfer_volunteer_task_completion_still_works(self):
        self.database.tables["assignments"][1] = {
            "assignment_id": 1, "volunteer_id": 201, "disaster_id": 1,
            "assignment_status": "assigned", "notes": "Ordinary relief task",
        }
        self.database.next_assignment_id = 2
        self.set_user("volunteer", 301)
        result = self.client.put(
            "/api/volunteer/my-assignments/1",
            json={"assignment_status": "completed"},
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            self.database.tables["assignments"][1]["assignment_status"],
            "completed",
        )


if __name__ == "__main__":
    unittest.main()
