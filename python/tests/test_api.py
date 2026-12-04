"""End-to-end tests for the OpenHaul HTTP + SSE Dispatch API and Demo UI."""

from __future__ import annotations

import http.client
import json
import threading
import unittest
from typing import Any, Dict, Optional, Tuple

from python.api.server import create_server


class TestDispatchAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = create_server(
            host="127.0.0.1",
            port=0,
            seed_initial_scenario=False,
            sse_interval_s=0.15,
            verbose=False,
        )
        cls.host, cls.port = cls.server.server_address[:2]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3.0)

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            headers: Dict[str, str] = {}
            body = None
            if payload is not None:
                body = json.dumps(payload).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def test_index_serves_demo_ui_html(self) -> None:
        status, headers, raw = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        html = raw.decode("utf-8")
        self.assertIn("OpenHaul Dispatch Console", html)
        self.assertIn("Anti-Hijacking Waypoint Obfuscator", html)
        self.assertIn("/api/stream", html)

    def test_health_reports_stmp_match_ready(self) -> None:
        status, _, raw = self._request("GET", "/api/health")
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["stmp_match_ready"])
        self.assertIsNotNone(body["stmp_match_path"])
        self.assertIn("active_drivers", body)
        self.assertIn("pending_requests", body)

    def test_scenario_normal_metro(self) -> None:
        status, _, raw = self._request(
            "POST",
            "/api/scenario",
            {"scenario": "normal_metro", "fleet_size": 30, "request_count": 20, "dropout_ratio": 0.0},
        )
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertEqual(body["scenario"], "normal_metro")
        self.assertEqual(body["drivers_dropped_count"], 0)
        self.assertGreater(body["matches_completed"], 0)
        self.assertLess(body["latency_ms"], 2000.0)
        self.assertTrue(body["invariants"]["passed_all_invariants"])
        self.assertEqual(body["invariants"]["capacity_overrun_violations"], 0)
        self.assertEqual(body["invariants"]["double_dispatch_violations"], 0)

    def test_scenario_katrina_disaster_with_dropout(self) -> None:
        status, _, raw = self._request(
            "POST",
            "/api/scenario",
            {"scenario": "katrina_disaster", "fleet_size": 50, "request_count": 35, "dropout_ratio": 0.40},
        )
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertEqual(body["scenario"], "katrina_disaster")
        self.assertEqual(body["drivers_dropped_count"], 20)
        self.assertGreater(body["matches_completed"], 0)
        self.assertLess(body["latency_ms"], 2000.0)
        inv = body["invariants"]
        self.assertTrue(inv["passed_all_invariants"])
        self.assertEqual(inv["offline_drivers_dispatched"], 0)
        self.assertEqual(inv["capacity_overrun_violations"], 0)
        self.assertEqual(inv["double_dispatch_violations"], 0)

    def test_register_driver_submit_request_and_tick(self) -> None:
        # Reset to a small clean scenario first, then add dedicated cold-chain driver + FEMA request
        status, _, _ = self._request(
            "POST",
            "/api/scenario",
            {"scenario": "normal_metro", "fleet_size": 5, "request_count": 2, "dropout_ratio": 0.0},
        )
        self.assertEqual(status, 200)

        drv_status, _, drv_raw = self._request(
            "POST",
            "/api/drivers",
            {
                "driver_id": "drv_fema_reefer_01",
                "lat": 29.9511,
                "lng": -90.0715,
                "max_weight_lbs": 900.0,
                "max_volume_cuft": 50.0,
                "cold_chain_capable": True,
                "is_online": True,
            },
        )
        self.assertEqual(drv_status, 201)
        drv_body = json.loads(drv_raw)
        self.assertTrue(drv_body["created"])
        self.assertEqual(drv_body["driver"]["driver_id"], "drv_fema_reefer_01")

        # Update same driver position
        upd_status, _, upd_raw = self._request(
            "POST",
            "/api/drivers",
            {"driver_id": "drv_fema_reefer_01", "lat": 29.9520, "lng": -90.0710},
        )
        self.assertEqual(upd_status, 200)
        self.assertFalse(json.loads(upd_raw)["created"])

        # Submit FEMA cold-chain request
        req_status, _, req_raw = self._request(
            "POST",
            "/api/requests",
            {
                "request_id": "req_fema_insulin_01",
                "priority": "DisasterTriageFema",
                "weight_lbs": 120.0,
                "volume_cuft": 8.0,
                "requires_cold_chain": True,
                "pickup_lat": 29.9525,
                "pickup_lng": -90.0705,
                "dropoff_lat": 29.9950,
                "dropoff_lng": -90.0250,
                "payout_usd": 310.0,
            },
        )
        self.assertEqual(req_status, 201)
        req_body = json.loads(req_raw)
        self.assertEqual(req_body["request"]["priority"], "DisasterTriageFema")
        self.assertTrue(req_body["request"]["requires_cold_chain"])

        # Trigger dispatch tick
        tick_status, _, tick_raw = self._request("POST", "/api/tick", {})
        self.assertEqual(tick_status, 200)
        tick_body = json.loads(tick_raw)
        self.assertLess(tick_body["latency_ms"], 2000.0)
        matched_ids = [m["request_id"] for m in tick_body["matches"]]
        self.assertIn("req_fema_insulin_01", matched_ids)
        self.assertGreater(len(tick_body["obfuscated_waypoints"]), 0)

        # Verify /api/state reflects the match and obfuscated waypoints
        st_status, _, st_raw = self._request("GET", "/api/state")
        self.assertEqual(st_status, 200)
        st_body = json.loads(st_raw)
        self.assertGreaterEqual(len(st_body["drivers"]), 6)
        self.assertGreater(len(st_body["matches"]), 0)
        self.assertGreater(len(st_body["obfuscated_waypoints"]), 0)

        # Verify Anti-Hijacking Waypoint Obfuscator probe hides dropoff until <800m
        far_status, _, far_raw = self._request(
            "POST",
            "/api/obfuscator/probe",
            {"request_id": "req_fema_insulin_01", "progress": 0.1},
        )
        self.assertEqual(far_status, 200)
        far_body = json.loads(far_raw)
        self.assertFalse(far_body["is_terminal"])
        self.assertTrue(far_body["final_dropoff_hidden"])
        self.assertGreater(far_body["distance_to_destination_m"], 800.0)

        near_status, _, near_raw = self._request(
            "POST",
            "/api/obfuscator/probe",
            {"request_id": "req_fema_insulin_01", "progress": 0.99},
        )
        self.assertEqual(near_status, 200)
        near_body = json.loads(near_raw)
        self.assertTrue(near_body["is_terminal"])
        self.assertFalse(near_body["final_dropoff_hidden"])
        self.assertLessEqual(near_body["distance_to_destination_m"], 800.0)

    def test_sse_stream_emits_snapshot_event(self) -> None:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request("GET", "/api/stream")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))

            lines = []
            for _ in range(4):
                line = resp.readline().decode("utf-8")
                lines.append(line)
                if line == "\n":
                    break
            event_block = "".join(lines)
            self.assertIn("event: snapshot", event_block)
            data_line = next(l for l in lines if l.startswith("data: "))
            snapshot = json.loads(data_line[len("data: "):])
            self.assertIn("drivers", snapshot)
            self.assertIn("invariants", snapshot)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
