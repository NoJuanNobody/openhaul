"""Tests for the chauffeur engine client, matching loop, and privacy overlay."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from python.chauffeur.engine import ChauffeurEngine, resolve_engine_binary
from python.chauffeur.geo import haversine_km
from python.chauffeur.loop import ChauffeurDispatchLoop
from python.graph_loop.obfuscator import WaypointObfuscator


PICKUP = {"lat": 29.9511, "lng": -90.0715}
DROPOFF = {"lat": 29.9280, "lng": -90.0840}


class TestChauffeurEngine(unittest.TestCase):
    def setUp(self):
        self.engine = ChauffeurEngine()

    def test_missing_binary_fails_loudly(self):
        with self.assertRaises(RuntimeError) as ctx:
            resolve_engine_binary("/nonexistent/chauffeur_engine")
        self.assertIn("cargo build --bin chauffeur_engine", str(ctx.exception))

    def test_quote_and_h3_cell(self):
        trip_km = haversine_km(PICKUP["lat"], PICKUP["lng"], DROPOFF["lat"], DROPOFF["lng"])
        quote = self.engine.quote("EXECUTIVE_SEDAN", "STANDARD", trip_km, False, 2)
        self.assertGreater(quote["total_usd"], 45.0)
        cell = self.engine.cell(PICKUP["lat"], PICKUP["lng"])
        self.assertEqual(cell["resolution"], 8)
        self.assertEqual(len(cell["index_hex"]), 15)

    def test_vip_priority_wins_matching(self):
        cell = self.engine.cell(PICKUP["lat"], PICKUP["lng"])
        drop_cell = self.engine.cell(DROPOFF["lat"], DROPOFF["lng"])
        vehicle = {
            "vehicle_id": "veh_s",
            "chauffeur_id": "ch_s",
            "vehicle_class": "EXECUTIVE_SEDAN",
            "availability": "AVAILABLE",
            "chauffeur_online": True,
            "commercial_auto": "ACTIVE",
            "hnoa_coverage": "ACTIVE",
            "inspection_expires_epoch_s": 2_000_000_000,
            "current_location": PICKUP,
            "current_cell": cell,
            "lease": {
                "lease_provider": "Meridian",
                "monthly_cost_usd": 2400.0,
                "monthly_mileage_cap": 2000.0,
                "overage_per_mile_usd": 0.45,
                "miles_used_this_month": 200.0,
                "odometer_miles": 10000.0,
            },
            "hourly_pay_usd": 34.0,
            "per_mile_pay_usd": 0.58,
        }
        rides = []
        for ride_id, priority in (("ride_std", "STANDARD"), ("ride_vip", "VIP_SECURITY")):
            rides.append(
                {
                    "ride_id": ride_id,
                    "pickup_location": PICKUP,
                    "pickup_cell": cell,
                    "dropoff_location": DROPOFF,
                    "dropoff_cell": drop_cell,
                    "vehicle_class": "EXECUTIVE_SEDAN",
                    "passenger_count": 2,
                    "priority": priority,
                    "scheduled_pickup_epoch_s": None,
                    "payout_usd": 90.0,
                }
            )
        loop = ChauffeurDispatchLoop(engine=self.engine, obfuscator=WaypointObfuscator())
        result = loop.tick([vehicle], rides, 1_800_000_000)
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["matches"][0]["ride_id"], "ride_vip")
        self.assertLess(result["tick_duration_ms"], 2000.0)
        corridor = loop.corridor_preview("ride_vip", "ch_s", PICKUP, DROPOFF)
        self.assertTrue(corridor["terminal_withheld"])

    def test_vip_destination_withheld_until_approach(self):
        far = self.engine.obfuscate(
            PICKUP, DROPOFF, PICKUP, "VIP_SECURITY", False, "Sable Quinn"
        )
        self.assertTrue(far["nav"]["destination_withheld"])
        self.assertEqual(far["rider_label"], "VIP rider")
        near = self.engine.obfuscate(
            PICKUP, DROPOFF, DROPOFF, "VIP_SECURITY", True, "Sable Quinn"
        )
        self.assertTrue(near["nav"]["is_terminal"])
        self.assertFalse(near["nav"]["destination_withheld"])

    def test_handoff_pin_round_trip(self):
        issued = self.engine.issue_handoff("ride_1", "ch_1", "884446420bfffff", "nonce")
        self.assertEqual(len(issued["pin"]), 6)
        self.assertTrue(
            self.engine.verify_handoff(
                "ride_1", "ch_1", issued["pin"], "884446420bfffff", issued["commitment"]
            )
        )
        self.assertFalse(
            self.engine.verify_handoff(
                "ride_1", "ch_1", "000000", "884446420bfffff", issued["commitment"]
            )
        )

    def test_illegal_transition_rejected(self):
        self.assertFalse(self.engine.can_transition("ARRIVED", "COMPLETED"))
        self.assertTrue(self.engine.can_transition("ARRIVED", "IN_TRANSIT"))

    def test_binary_quote_cli(self):
        binary = resolve_engine_binary()
        proc = subprocess.run(
            [str(binary)],
            input=json.dumps(
                {
                    "op": "quote",
                    "quote": {
                        "vehicle_class": "LUXURY_SUV",
                        "priority": "AIRPORT_FLIGHT_TRACKED",
                        "trip_km": 18.0,
                        "scheduled": True,
                        "passenger_count": 3,
                    },
                }
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["kind"], "quote")
        self.assertEqual(payload["quote"]["airport_surcharge_usd"], 18.0)


class TestTempDbPath(unittest.TestCase):
    def test_tempfile_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(Path(tmp).exists())


if __name__ == "__main__":
    unittest.main()
