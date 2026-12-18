"""Targeted tests for the Analytics audit corrections.

These use in-memory fixtures and mocked database helpers.  They check the
calculation and scoping rules.  They do NOT prove behaviour against a real
MySQL server (locking, concurrency, real SQL syntax).
"""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.dirname(__file__))

from routes import analytics_routes as ar
from routes.analytics_routes import (
    aggregate_shelter_totals,
    classify_impact_population,
    load_shelters_by_area,
    prediction_provenance,
    summarize_shelters,
)

FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "src" / "pages" / "Analytics"


# ------------------------------------------------------------------ fixtures

class RowsCursor:
    """Cursor that only serves one fixed result set (for helper functions)."""
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query, params=()):
        pass

    def fetchall(self):
        return self.rows


def shelter_row(shelter_id, name, location_id, location_name, location_type,
                parent_id, capacity, occupied, status="operational",
                area_id=31, area_name="Gopalpur",
                area_type="Disaster Affected Area"):
    return {
        "shelter_id": shelter_id, "shelter_name": name,
        "shelter_location_id": location_id,
        "shelter_location_name": location_name,
        "shelter_location_type": location_type,
        "shelter_parent_location_id": parent_id,
        "capacity": capacity, "occupied_count": occupied, "status": status,
        "area_id": area_id, "area_name": area_name,
        "area_location_type": area_type,
    }


GOPALPUR_ROWS = [
    shelter_row(18, "Gopalpur Shelter", 31, "Gopalpur", "Disaster Affected Area", None, 400, 128),
    shelter_row(17, "Haripur Shelter", 33, "Haripur", "Relief Camp Site", 31, 300, 92),
    shelter_row(16, "Uppulaputi Shelter", 32, "Uppulaputi", "Relief Camp Site", 31, 250, 64),
    shelter_row(19, "Boxipalli Shelter", 34, "Boxipalli", "Relief Camp Site", 31, 220, 48),
    # Volunteer Home Base: must never count as a shelter.
    shelter_row(20, "Ganjam relief shelter", 35, "Berhampur", "Volunteer Home Base", 31, 200, 125),
]
SONARI_ROWS = [
    shelter_row(12, "Dhole Bagan School", 22, "Dhole Bagan", "Relief Camp Site", 21, 300, 0,
                "temporarily_closed", area_id=21, area_name="Sonari"),
    shelter_row(13, "Sonari Town School", 23, "Sonari Town", "Relief Camp Site", 21, 350, 0,
                "temporarily_closed", area_id=21, area_name="Sonari"),
    shelter_row(14, "Santak Camp", 24, "Santak", "Relief Camp Site", 21, 180, 0,
                "temporarily_closed", area_id=21, area_name="Sonari"),
    shelter_row(15, "Phukan Nagar School", 25, "Phukan Nagar", "Relief Camp Site", 21, 220, 0,
                "temporarily_closed", area_id=21, area_name="Sonari"),
]


def pair(area_id, name, disaster_id=5):
    return {
        "disaster_id": disaster_id, "disaster_type": "Cyclone",
        "status": "active", "severity": "high", "area_id": area_id,
        "area_name": name, "district": "D", "state": "S",
        "latitude": 19.0, "longitude": 84.0,
        "location_type": "Disaster Affected Area",
    }


def shelter_dict(shelter_id, occupied, status="operational", capacity=100):
    return {
        "shelter_id": shelter_id, "shelter_name": f"S{shelter_id}",
        "location_name": "L", "location_type": "Relief Camp Site",
        "capacity": capacity, "occupied_population": occupied,
        "occupancy_pct": None, "status": status,
    }


def stock(resource_id, area_id, name, category, unit, available, minimum):
    return {
        "resource_id": resource_id, "location_id": area_id, "area_id": area_id,
        "resource_name": name, "category": category, "unit": unit,
        "available": available, "minimum_stock": minimum,
        "allocated_open": 0.0, "delivered": 0.0, "stock_status": "ok",
    }


def full_stock(start_id, area_id, water=5000, food=500, hygiene=420,
               blankets=650, tarps=380, minimum=10):
    return [
        stock(start_id, area_id, "Packaged Drinking Water", "Water", "litres", water, minimum),
        stock(start_id + 1, area_id, "Family Ration Kits", "Food", "kits", food, minimum),
        stock(start_id + 2, area_id, "Hygiene Kits", "Sanitation", "kits", hygiene, minimum),
        stock(start_id + 3, area_id, "Blankets", "Clothing", "pieces", blankets, minimum),
        stock(start_id + 4, area_id, "Tarpaulin Sheets", "Shelter", "pieces", tarps, minimum),
    ]


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass


class NullCursor:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, *_a, **_k):
        pass

    def fetchall(self):
        return []

    def fetchone(self):
        return None


class RoutingCursor(NullCursor):
    """Answers the summary endpoint's SQL by recognising the table queried."""
    def __init__(self, shelter_rows, resource_rows, disaster_row=None):
        self.shelter_rows = shelter_rows
        self.resource_rows = resource_rows
        self.disaster_row = disaster_row
        self.query = ""

    def execute(self, query, params=()):
        self.query = " ".join(query.split())
        self.params = tuple(params)

    def fetchall(self):
        if "FROM shelters AS s" in self.query:
            # The real SQL filters by the affected-area ids it is given.
            return [r for r in self.shelter_rows if r["area_id"] in self.params]
        if "FROM resources" in self.query:
            return self.resource_rows
        return []

    def fetchone(self):
        q = self.query
        if "FROM disasters WHERE disaster_id" in q:
            return self.disaster_row
        if "FROM disasters" in q:
            return {"total": 2, "active": 2, "critical": 0}
        if "FROM volunteers" in q:
            return {"total": 3, "available": 2, "assigned": 1}
        if "FROM donations" in q:
            return {"total": 4, "pending": 1, "verified": 2, "distributed": 1}
        if "FROM resource_allocations" in q:
            return {"total": 1, "pending": 1, "approved": 0, "dispatched": 0, "delivered": 0}
        if "FROM volunteer_assignments" in q:
            return {"total": 1, "active": 1, "completed": 0}
        return None


def make_app():
    app = Flask(__name__)
    app.register_blueprint(ar.analytics_bp, url_prefix="/api")
    return app


CYCLONE = {"disaster_id": 5, "disaster_type": "Cyclone", "severity": "high", "status": "active"}


def get_summary(disaster_id=None, shelter_rows=None, resource_rows=None,
                predictions=None, pairs=None):
    cursor = RoutingCursor(
        shelter_rows if shelter_rows is not None else GOPALPUR_ROWS + SONARI_ROWS,
        resource_rows or [],
        CYCLONE,
    )
    pairs = pairs if pairs is not None else [pair(31, "Gopalpur"), pair(21, "Sonari")]
    with (
        patch.object(ar, "get_db_connection", return_value=FakeConnection(cursor)),
        patch.object(ar, "load_pairs", return_value=pairs),
        patch.object(ar, "load_site_map", return_value={
            31: 31, 32: 31, 33: 31, 34: 31, 35: 31, 21: 21, 22: 21, 23: 21, 24: 21, 25: 21,
            100: 31,
        }),
        patch.object(ar, "load_predictions", return_value=predictions or []),
    ):
        url = "/api/analytics/summary" + (f"?disaster_id={disaster_id}" if disaster_id else "")
        response = make_app().test_client().get(url)
    return response


# ------------------------------------------------------------------ tests

class ShelterAggregationTests(unittest.TestCase):
    def test_overview_uses_the_same_verified_totals_as_the_shelter_tab(self):
        shelters, _w, quality = load_shelters_by_area(
            RowsCursor(GOPALPUR_ROWS), {31}
        )
        tab = summarize_shelters(shelters[31], quality[31])      # Shelters tab
        overview = aggregate_shelter_totals({31}, shelters, quality)
        self.assertEqual(
            (tab["shelters"], tab["capacity"], tab["occupied"], tab["available"]),
            (4, 1170, 332, 838),
        )
        self.assertEqual(
            (overview["total"], overview["total_capacity"],
             overview["occupied"], overview["available"]),
            (4, 1170, 332, 838),
        )

    def test_summary_endpoint_scopes_to_selected_disaster_and_excludes_invalid_sites(self):
        # Disaster 5 is linked only to Gopalpur here.
        response = get_summary(5, pairs=[pair(31, "Gopalpur")])
        self.assertEqual(response.status_code, 200)
        shelters = response.get_json()["data"]["shelters"]
        self.assertEqual(shelters["total"], 4)
        self.assertEqual(shelters["operational"], 4)
        self.assertEqual(shelters["total_capacity"], 1170)
        self.assertEqual(shelters["occupied"], 332)
        self.assertEqual(shelters["available"], 838)
        joined = " ".join(shelters["warnings"])
        self.assertIn("Volunteer Home Base", joined)       # 125 people not counted
        self.assertEqual(
            response.get_json()["data"]["scope"]["disaster_id"], 5
        )

    def test_closed_shelters_stay_as_records_but_add_no_usable_numbers(self):
        response = get_summary(5)                    # Gopalpur + Sonari (4 closed)
        shelters = response.get_json()["data"]["shelters"]
        self.assertEqual(shelters["total"], 8)       # records
        self.assertEqual(shelters["operational"], 4)
        self.assertEqual(shelters["closed"], 4)
        self.assertEqual(shelters["total_capacity"], 1170)   # closed adds nothing
        self.assertEqual(shelters["occupied"], 332)
        self.assertEqual(shelters["available"], 838)

    def test_missing_capacity_makes_totals_unavailable_not_zero(self):
        rows = [shelter_row(1, "A", 31, "Gopalpur", "Disaster Affected Area",
                            None, None, 10)]
        response = get_summary(5, shelter_rows=rows, pairs=[pair(31, "Gopalpur")])
        shelters = response.get_json()["data"]["shelters"]
        self.assertIsNone(shelters["total_capacity"])
        self.assertFalse(shelters["data_complete"])


class PopulationHandlingTests(unittest.TestCase):
    def run_forecast(self, shelters_by_area, impact=None, inventory=None,
                     area_pairs=None):
        area_pairs = area_pairs or [pair(31, "Gopalpur"), pair(21, "Sonari")]
        quality = {a: {"capacity_complete": True, "occupancy_complete": True,
                       "population_complete": True} for a in shelters_by_area}
        inventory = inventory if inventory is not None else (
            full_stock(100, 31) + full_stock(200, 21)
        )
        with (
            patch.object(ar, "get_db_connection", return_value=FakeConnection(NullCursor())),
            patch.object(ar, "load_pairs", return_value=area_pairs),
            patch.object(ar, "load_site_map", return_value={}),
            patch.object(ar, "load_shelters_by_area",
                         return_value=(shelters_by_area, {}, quality)),
            patch.object(ar, "load_inventory", return_value=inventory),
            patch.object(ar, "load_allocation_reservations", return_value=({}, {})),
            patch.object(ar, "load_incoming_area_transfers", return_value={}),
            patch.object(ar, "load_latest_impact", return_value=impact or {}),
        ):
            response = make_app().test_client().get("/api/analytics/forecast?disaster_id=5")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()

    def by_area(self, payload):
        return {row["area_name"]: row for row in payload["data"]}

    def test_missing_population_source_gives_unavailable_demand_not_zero(self):
        payload = self.run_forecast({
            31: [shelter_dict(1, 332)],
            21: [shelter_dict(2, 0, "temporarily_closed"),
                 shelter_dict(3, 0, "temporarily_closed")],
        })
        sonari = self.by_area(payload)["Sonari"]
        self.assertEqual(sonari["population_state"], "missing")
        self.assertIsNone(sonari["area_demand_population"])
        self.assertIsNone(sonari["people"])
        self.assertEqual(sonari["area_demand_basis"], "missing_population_source")
        for item in sonari["items"]:
            self.assertIsNone(item["required"])
            self.assertEqual(item["status"], "no_population_data")
            self.assertIsNone(item["shortfall"])

    def test_coverage_counts_areas_and_explains_five_comparisons_belong_to_one_area(self):
        payload = self.run_forecast({
            31: [shelter_dict(1, 332)],
            21: [shelter_dict(2, 0, "temporarily_closed")],
        })
        coverage = payload["population_coverage"]
        self.assertEqual(coverage["areas_total"], 2)
        self.assertEqual(coverage["areas_with_population"], 1)        # not 2/2
        self.assertEqual(coverage["comparisons_unavailable"], 5)
        self.assertEqual(
            [(a["area_name"], a["comparisons_unavailable"])
             for a in coverage["areas_without_population"]],
            [("Sonari", 5)],
        )

    def test_open_shelter_reporting_zero_is_a_valid_zero_estimate(self):
        payload = self.run_forecast({
            31: [shelter_dict(1, 332)],
            21: [shelter_dict(2, 0, "operational")],
        })
        sonari = self.by_area(payload)["Sonari"]
        self.assertEqual(sonari["population_state"], "verified_zero")
        self.assertEqual(sonari["area_demand_population"], 0)
        for item in sonari["items"]:
            self.assertEqual(item["required"], 0)
            self.assertNotEqual(item["status"], "no_population_data")
        self.assertEqual(payload["population_coverage"]["areas_with_population"], 2)

    def test_impact_report_zero_needs_verification(self):
        self.assertEqual(
            classify_impact_population({"affected_population": 0, "verification_status": "unverified"}),
            ("unverified_zero", None),
        )
        self.assertEqual(
            classify_impact_population({"affected_population": 0, "verification_status": "verified"}),
            ("verified_zero", 0),
        )
        self.assertEqual(classify_impact_population({"affected_population": None})[0], "invalid")
        self.assertEqual(classify_impact_population({"affected_population": -5})[0], "invalid")
        self.assertEqual(classify_impact_population(None)[0], "none")

        base = {"statistics_date": "2026-11-25", "affected_population": 0}
        unverified = self.run_forecast(
            {31: [shelter_dict(1, 332)], 21: []},
            impact={(5, 21): {**base, "verification_status": "unverified"}},
        )
        sonari = self.by_area(unverified)["Sonari"]
        self.assertEqual(sonari["population_state"], "invalid")
        self.assertIsNone(sonari["area_demand_population"])

        verified = self.run_forecast(
            {31: [shelter_dict(1, 332)], 21: []},
            impact={(5, 21): {**base, "verification_status": "verified"}},
        )
        sonari = self.by_area(verified)["Sonari"]
        self.assertEqual(sonari["population_state"], "verified_zero")
        self.assertEqual(sonari["area_demand_population"], 0)

    def test_incomplete_shelter_data_stays_unavailable(self):
        payload = self.run_forecast({31: [shelter_dict(1, None)], 21: []})
        gopalpur = self.by_area(payload)["Gopalpur"]
        self.assertIsNone(gopalpur["area_demand_population"])
        self.assertEqual(gopalpur["population_state"], "incomplete")


class StockIndicatorTests(unittest.TestCase):
    def test_below_minimum_and_short_of_demand_are_different_checks(self):
        helper = PopulationHandlingTests()
        # Gopalpur: water 5000 L is ABOVE its minimum (600) but far below the
        # 7-day need.  Testville: 50 blankets are BELOW the minimum (60) but
        # still cover the demand of 10 people.
        inventory = (
            [stock(1, 31, "Packaged Drinking Water", "Water", "litres", 5000, 600)]
            + [stock(2, 77, "Blankets", "Clothing", "pieces", 50, 60)]
        )
        payload = helper.run_forecast(
            {31: [shelter_dict(1, 332)], 77: [shelter_dict(2, 10)]},
            inventory=inventory,
            area_pairs=[pair(31, "Gopalpur"), pair(77, "Testville")],
        )
        rows = helper.by_area(payload)
        water = next(i for i in rows["Gopalpur"]["items"] if i["key"] == "water")
        blankets = next(i for i in rows["Testville"]["items"] if i["key"] == "blankets")
        self.assertEqual(water["status"], "shortage")             # short of demand
        self.assertGreater(water["available"], water["minimum_stock"])   # not below minimum
        self.assertNotEqual(blankets["status"], "shortage")       # demand is covered
        self.assertLess(blankets["available"], blankets["minimum_stock"])  # below minimum

        # The summary "below minimum stock" count uses only the threshold rule.
        resources = [
            {"location_id": 31, "quantity_available": 5000, "minimum_stock": 600},
            {"location_id": 31, "quantity_available": 50, "minimum_stock": 60},
        ]
        data = get_summary(5, resource_rows=resources,
                           pairs=[pair(31, "Gopalpur")]).get_json()["data"]
        self.assertEqual(data["resources"]["total"], 2)
        self.assertEqual(data["resources"]["low_stock"], 1)


class RiskScopeAndProvenanceTests(unittest.TestCase):
    ROWS = [
        {"prediction_id": 1, "location_id": 21, "location_name": "Sonari", "district": "C",
         "disaster_id": 4, "disaster_type": "Flood", "risk_level": "high", "risk_score": 82.4,
         "model_version": "RS-DESK-REVIEW-2026", "factors_summary": "desk", "predicted_at": "2026-07-22"},
        {"prediction_id": 2, "location_id": 31, "location_name": "Gopalpur", "district": "G",
         "disaster_id": 5, "disaster_type": "Cyclone", "risk_level": "high", "risk_score": 87.5,
         "model_version": "RS-DESK-REVIEW-2026", "factors_summary": "desk", "predicted_at": "2026-11-20"},
        {"prediction_id": 3, "location_id": 31, "location_name": "Gopalpur", "district": "G",
         "disaster_id": 5, "disaster_type": "Cyclone", "risk_level": "medium", "risk_score": 50.0,
         "model_version": "risk-20261209-gradient_boosting", "factors_summary": "m", "predicted_at": "2026-12-10"},
        {"prediction_id": 4, "location_id": 31, "location_name": "Gopalpur", "district": "G",
         "disaster_id": 5, "disaster_type": "Cyclone", "risk_level": "low", "risk_score": 10.0,
         "model_version": "mystery-model-v9", "factors_summary": "?", "predicted_at": "2026-12-11"},
        {"prediction_id": 5, "location_id": 31, "location_name": "Gopalpur", "district": "G",
         "disaster_id": None, "disaster_type": "Cyclone", "risk_level": "low", "risk_score": 5.0,
         "model_version": None, "factors_summary": None, "predicted_at": "2026-12-12"},
    ]

    def fetch(self, disaster_id=None, identity=("risk-20261209-gradient_boosting", False)):
        app = make_app()
        rows = [dict(row) for row in self.ROWS]
        with app.test_request_context():
            with patch.object(ar, "saved_risk_model_identity", return_value=identity):
                return ar.load_predictions(RowsCursor(rows), disaster_id)

    def test_history_is_limited_to_the_selected_disaster(self):
        self.assertEqual({r["prediction_id"] for r in self.fetch(5)}, {2, 3, 4})
        self.assertEqual({r["prediction_id"] for r in self.fetch(4)}, {1})
        self.assertEqual(len(self.fetch(None)), 5)

    def test_endpoint_scope_label_and_counts_follow_the_selected_disaster(self):
        cursor = RoutingCursor([], [], CYCLONE)
        with (
            patch.object(ar, "get_db_connection", return_value=FakeConnection(cursor)),
            patch.object(ar, "saved_risk_model_identity",
                         return_value=("risk-20261209-gradient_boosting", False)),
            patch.object(ar.scope, "restrict", side_effect=lambda rows, key: rows),
        ):
            cursor.fetchall = lambda: [dict(r) for r in self.ROWS]
            payload = make_app().test_client().get("/api/risk-predictions?disaster_id=5").get_json()
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["scope"]["disaster_id"], 5)
        self.assertIn("disaster #5", payload["scope"]["label"])
        self.assertEqual(payload["by_level"], {"low": 1, "medium": 1, "high": 1, "critical": 0})
        self.assertEqual(payload["by_source"],
                         {"trained_model": 1, "desk_review": 1, "unverified": 1})

    def test_provenance_is_explicit_and_unknown_stays_unverified(self):
        by_id = {r["prediction_id"]: r for r in self.fetch(None)}
        self.assertEqual(by_id[1]["provenance"], "desk_review")
        self.assertEqual(by_id[3]["provenance"], "trained_model")   # matches saved model
        self.assertEqual(by_id[4]["provenance"], "unverified")      # unknown version
        self.assertEqual(by_id[5]["provenance"], "unverified")      # no version at all
        self.assertEqual(by_id[4]["provenance_label"], "Unverified source")

    def test_ml_provenance_is_never_inferred_from_the_version_string_alone(self):
        row = {"model_version": "risk-20261209-gradient_boosting"}
        # Same string, but no saved model on this server -> NOT trained ML.
        self.assertEqual(prediction_provenance(row, None), "unverified")
        # Looks like ML but names a different version -> NOT trained ML.
        self.assertEqual(
            prediction_provenance({"model_version": "risk-20990101-gradient_boosting"},
                                  ("risk-20261209-gradient_boosting", False)),
            "unverified",
        )
        # Synthetic suffix must agree with the saved model's training data.
        synthetic = {"model_version": "risk-1-SYNTHETIC"}
        self.assertEqual(prediction_provenance(synthetic, ("risk-1", True)), "trained_model")
        self.assertEqual(prediction_provenance(synthetic, ("risk-1", False)), "unverified")
        self.assertEqual(prediction_provenance({"model_version": "risk-1"}, ("risk-1", True)),
                         "unverified")

    def test_summary_risk_counts_follow_the_selected_disaster(self):
        app_rows = self.fetch(5)
        data = get_summary(5, predictions=app_rows, pairs=[pair(31, "Gopalpur")]).get_json()["data"]
        counts = {r["risk_level"]: r["total"] for r in data["risk_summary"]}
        self.assertEqual(counts, {"high": 1, "medium": 1, "low": 1})
        self.assertEqual(data["risk_sources"]["unverified"], 1)


class RefreshAndScopeContractTests(unittest.TestCase):
    """Static checks of the React source.  No browser or JS test runner is
    available here, so these confirm the wiring, not the rendered behaviour."""

    @classmethod
    def setUpClass(cls):
        cls.page = (FRONTEND / "Analytics.jsx").read_text(encoding="utf-8")
        cls.insights = (FRONTEND / "AnalyticsInsights.jsx").read_text(encoding="utf-8")

    def test_one_selected_disaster_drives_parent_and_child(self):
        self.assertIn("const [disasterId, setDisasterId] = useState", self.page)
        self.assertIn("disasterId={disasterId}", self.page)
        self.assertIn("onDisasterChange={setDisasterId}", self.page)
        self.assertNotIn("setDisasterId", self.insights)     # child no longer owns it

    def test_changing_the_disaster_reloads_every_disaster_scoped_section(self):
        self.assertRegex(self.page, r"/analytics/summary\$\{query\}")
        self.assertRegex(self.page, r"/risk-predictions\$\{query\}")
        self.assertIn("}, [disasterId]);", self.page)          # parent reload dependency
        self.assertIn("[tab, disasterId, days, household, coverage, refreshToken]", self.insights)
        self.assertIn('query.set("disaster_id", disasterId)', self.insights)

    def test_refresh_data_refreshes_parent_and_child(self):
        self.assertIn("setRefreshToken((token) => token + 1);", self.page)
        self.assertIn("loadAnalytics();", self.page)
        self.assertIn("onClick={refreshAll}", self.page)
        self.assertIn("refreshToken={refreshToken}", self.page)

    def test_old_answers_cannot_overwrite_the_current_disaster(self):
        self.assertIn("seq !== requestSeq.current", self.page)
        self.assertIn("seq !== requestSeq.current", self.insights)
        self.assertIn("summaryMatches", self.page)

    def test_indicators_are_labelled_separately(self):
        self.assertIn("Below minimum stock", self.page)
        self.assertIn("Below minimum stock", self.insights)
        self.assertIn("Areas short of estimated demand", self.insights)
        self.assertIn("different from", self.page)


if __name__ == "__main__":
    unittest.main()
