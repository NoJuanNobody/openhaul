"""Integration tests for the chauffeur HTTP API and persisted ride lifecycle."""

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from python.chauffeur.api import app, reset_service
from python.chauffeur.db import Database
from python.chauffeur.engine import ChauffeurEngine
from python.chauffeur.service import ChauffeurService


class TestChauffeurApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "chauffeur.db"
        os.environ["OPENHAUL_CHAUFFEUR_DB"] = str(db_path)
        self.service = ChauffeurService(db=Database(db_path), engine=ChauffeurEngine())
        reset_service(self.service)
        self.client = TestClient(app)

    def tearDown(self):
        reset_service(None)
        self.service.db.close()
        self.tmp.cleanup()

    def test_health_and_seeded_fleet(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])
        fleet = self.client.get("/api/fleet").json()["vehicles"]
        self.assertGreaterEqual(len(fleet), 6)
        alerts = [v for v in fleet if v["lease_status"]["alert_level"] != "OK"]
        self.assertTrue(alerts)
        dashboard = self.client.get("/api/ops/dashboard").json()
        self.assertGreater(dashboard["monthly_lease_obligation_usd"], 10000)
        self.assertTrue(dashboard["mileage_alerts"])

    def test_quote_book_dispatch_and_complete(self):
        quote = self.client.post(
            "/api/quotes",
            json={
                "pickup_lat": 29.9511,
                "pickup_lng": -90.0715,
                "dropoff_lat": 29.9280,
                "dropoff_lng": -90.0840,
                "vehicle_class": "EXECUTIVE_SEDAN",
                "priority": "STANDARD",
                "scheduled": False,
                "passenger_count": 2,
            },
        )
        self.assertEqual(quote.status_code, 200)
        self.assertGreater(quote.json()["total_usd"], 50)

        created = self.client.post(
            "/api/rides",
            json={
                "rider_name": "Camille Rousseau",
                "rider_phone": "504-555-2608",
                "pickup_label": "Canal Street CBD",
                "dropoff_label": "Garden District, Prytania Street",
                "pickup_lat": 29.9511,
                "pickup_lng": -90.0715,
                "dropoff_lat": 29.9280,
                "dropoff_lng": -90.0840,
                "vehicle_class": "EXECUTIVE_SEDAN",
                "priority": "STANDARD",
                "passenger_count": 2,
                "scheduled": False,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        ride_id = created.json()["id"]
        self.assertEqual(created.json()["status"], "REQUESTED")

        dispatched = self.client.post(f"/api/rides/{ride_id}/dispatch")
        self.assertEqual(dispatched.status_code, 200, dispatched.text)
        self.assertEqual(dispatched.json()["status"], "DISPATCHED")
        rider_view = self.client.get(f"/api/rides/{ride_id}?audience=rider").json()
        pin = rider_view["handoff_pin"]
        self.assertEqual(len(pin), 6)

        for state in ("CHAUFFEUR_EN_ROUTE", "ARRIVED"):
            step = self.client.post(
                f"/api/rides/{ride_id}/transition", json={"to_state": state}
            )
            self.assertEqual(step.status_code, 200, step.text)

        bad_pin = self.client.post(
            f"/api/rides/{ride_id}/transition",
            json={"to_state": "IN_TRANSIT", "pin": "000000"},
        )
        self.assertEqual(bad_pin.status_code, 400)

        started = self.client.post(
            f"/api/rides/{ride_id}/transition",
            json={"to_state": "IN_TRANSIT", "pin": pin},
        )
        self.assertEqual(started.status_code, 200, started.text)
        done = self.client.post(
            f"/api/rides/{ride_id}/transition", json={"to_state": "COMPLETED"}
        )
        self.assertEqual(done.status_code, 200, done.text)
        body = done.json()
        self.assertEqual(body["status"], "COMPLETED")
        self.assertIsNotNone(body["economics"])
        self.assertIn("gross_margin_usd", body["economics"])
        self.assertGreater(body["actual_miles"], 0)

        reloaded = self.client.get(f"/api/rides/{ride_id}?audience=ops").json()
        self.assertEqual(reloaded["status"], "COMPLETED")

    def test_vip_ops_view_redacts_destination_before_approach(self):
        rides = self.client.get("/api/rides?audience=ops").json()["rides"]
        vip = next(r for r in rides if r["id"] == "ride_vip_hold")
        self.assertEqual(vip["rider_name"], "Sable Quinn")
        self.assertTrue(vip["nav"]["destination_withheld"])
        self.assertTrue(vip["nav"]["rider_pii_withheld"])

        rider = self.client.get("/api/rides/ride_vip_hold?audience=rider").json()
        self.assertEqual(rider["rider_name"], "Sable Quinn")
        self.assertEqual(rider["dropoff_label"], "Ernest N. Morial Convention Center")

    def test_fleet_create_and_update_persists(self):
        created = self.client.post(
            "/api/fleet",
            json={
                "vin": "W1K6G7GB5PA999001",
                "plate": "LA CHAUF 90",
                "make": "Genesis",
                "model": "G90",
                "year": 2024,
                "color": "Vik Black",
                "vehicle_class": "EXECUTIVE_SEDAN",
                "lease_provider": "Crescent Commercial Lease",
                "monthly_lease_usd": 2100,
                "monthly_mileage_cap": 1800,
                "current_lat": 29.9511,
                "current_lng": -90.0715,
                "assigned_chauffeur_id": "ch_voss",
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        vehicle_id = created.json()["id"]
        updated = self.client.put(
            f"/api/fleet/{vehicle_id}",
            json={
                "id": vehicle_id,
                "vin": "W1K6G7GB5PA999001",
                "plate": "LA CHAUF 90",
                "make": "Genesis",
                "model": "G90",
                "year": 2024,
                "color": "Vik Black",
                "vehicle_class": "EXECUTIVE_SEDAN",
                "lease_provider": "Crescent Commercial Lease",
                "monthly_lease_usd": 2100,
                "monthly_mileage_cap": 1800,
                "miles_used_this_month": 1720,
                "odometer_miles": 9000,
                "availability": "AVAILABLE",
                "current_lat": 29.9511,
                "current_lng": -90.0715,
                "assigned_chauffeur_id": "ch_voss",
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["lease_status"]["alert_level"], "CRITICAL")

        listed = self.client.get("/api/fleet").json()["vehicles"]
        saved = next(v for v in listed if v["id"] == vehicle_id)
        self.assertEqual(saved["lease_status"]["alert_level"], "CRITICAL")
        inspection_before = saved["inspection_expires_epoch_s"]
        preserved = self.client.put(
            f"/api/fleet/{vehicle_id}",
            json={
                "id": vehicle_id,
                "vin": "W1K6G7GB5PA999001",
                "plate": "LA CHAUF 90",
                "make": "Genesis",
                "model": "G90",
                "year": 2024,
                "vehicle_class": "EXECUTIVE_SEDAN",
                "lease_provider": "Crescent Commercial Lease",
                "monthly_lease_usd": 2100,
                "monthly_mileage_cap": 1800,
                "miles_used_this_month": 1720.44,
                "odometer_miles": 9000.12,
                "current_lat": 29.951188,
                "current_lng": -90.071512,
                "lease_start": "2026-02-01",
                "lease_end": "2029-06-30",
            },
        )
        self.assertEqual(preserved.status_code, 200, preserved.text)
        self.assertEqual(preserved.json()["inspection_expires_epoch_s"], inspection_before)
        self.assertEqual(preserved.json()["lease_end"], "2029-06-30")

    def test_index_serves_booking_portal(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Rider booking", page.text)
        self.assertIn("Fleet registry", page.text)


if __name__ == "__main__":
    unittest.main()
