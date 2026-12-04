"""
OpenHaul Zero-Dependency HTTP + Server-Sent Events (SSE) Dispatch API Server.

Built on Python's stdlib ``http.server.ThreadingHTTPServer`` so it runs in any
Python 3 environment with zero external package installation friction.

Run from the repository root:
    PYTHONPATH=python python3 -m api.server --port 8080
or:
    python3 -m python.api.server --port 8080
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

# Ensure repository root is importable regardless of whether the server is
# launched as `PYTHONPATH=python python3 -m api.server` or `python3 -m python.api.server`.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from python.chaos_sim.generator import SimulationScenario, TelemetryGenerator
from python.graph_loop.loop import DispatchGraphLoop
from python.graph_loop.matcher import (
    BipartiteMatcher,
    Coordinate,
    DeliveryRequest,
    Driver,
    MatchResult,
    PriorityTier,
    resolve_match_binary,
)
from python.graph_loop.obfuscator import ObfuscatedRoute, WaypointObfuscator

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"
SLA_TARGET_MS = 2000.0
DEFAULT_SSE_INTERVAL_S = 2.0

_PRIORITY_TO_NAME = {
    PriorityTier.STANDARD: "Standard",
    PriorityTier.EXPEDITED: "Expedited",
    PriorityTier.MEDICAL_CRITICAL: "MedicalCritical",
    PriorityTier.DISASTER_TRIAGE_FEMA: "DisasterTriageFema",
}

_NAME_TO_PRIORITY = {
    "standard": PriorityTier.STANDARD,
    "expedited": PriorityTier.EXPEDITED,
    "medicalcritical": PriorityTier.MEDICAL_CRITICAL,
    "medical_critical": PriorityTier.MEDICAL_CRITICAL,
    "disastertriagefema": PriorityTier.DISASTER_TRIAGE_FEMA,
    "disaster_triage_fema": PriorityTier.DISASTER_TRIAGE_FEMA,
    "fema": PriorityTier.DISASTER_TRIAGE_FEMA,
}


def parse_priority(value: Any) -> PriorityTier:
    """Parse priority from wire string (e.g. 'DisasterTriageFema') or int."""
    if isinstance(value, PriorityTier):
        return value
    if isinstance(value, int):
        try:
            return PriorityTier(value)
        except ValueError as exc:
            raise ValueError(f"Invalid priority tier integer: {value}") from exc
    if isinstance(value, str):
        key = value.strip().lower().replace("-", "_")
        if key in _NAME_TO_PRIORITY:
            return _NAME_TO_PRIORITY[key]
    raise ValueError(
        f"Invalid priority '{value}'. Expected one of: "
        "Standard, Expedited, MedicalCritical, DisasterTriageFema."
    )


def _coord_dict(c: Coordinate) -> Dict[str, float]:
    return {"lat": round(c.lat, 5), "lng": round(c.lng, 5)}


def _driver_dict(d: Driver) -> Dict[str, Any]:
    return {
        "driver_id": d.driver_id,
        "lat": round(d.current_location.lat, 5),
        "lng": round(d.current_location.lng, 5),
        "max_weight_lbs": round(d.max_weight_lbs, 2),
        "available_weight_lbs": round(d.available_weight_lbs, 2),
        "max_volume_cuft": round(d.max_volume_cuft, 2),
        "available_volume_cuft": round(d.available_volume_cuft, 2),
        "cold_chain_capable": d.cold_chain_capable,
        "is_online": d.is_online,
        "current_h3_cell": d.current_h3_cell,
    }


def _request_dict(r: DeliveryRequest, status: str = "pending") -> Dict[str, Any]:
    return {
        "request_id": r.request_id,
        "status": status,
        "priority": _PRIORITY_TO_NAME[PriorityTier(r.priority)],
        "priority_level": int(PriorityTier(r.priority)),
        "weight_lbs": round(r.weight_lbs, 2),
        "volume_cuft": round(r.volume_cuft, 2),
        "requires_cold_chain": r.requires_cold_chain,
        "payout_usd": round(r.payout_usd, 2),
        "deadline_epoch_s": r.deadline_epoch_s,
        "pickup": _coord_dict(r.pickup_location),
        "dropoff": _coord_dict(r.dropoff_location),
        "pickup_h3_cell": r.pickup_h3_cell,
        "dropoff_h3_cell": r.dropoff_h3_cell,
        "min_temp_celsius": r.min_temp_celsius,
        "max_temp_celsius": r.max_temp_celsius,
    }


class DispatchState:
    """
    Thread-safe wrapper around ``DispatchGraphLoop`` managing scenarios,
    live telemetry, invariant checks, and anti-hijacking waypoint disclosure.
    """

    def __init__(self, seed_initial_scenario: bool = True):
        self._lock = threading.RLock()
        self.scenario_name: str = "custom"
        self.dropped_driver_ids: List[str] = []
        self.request_catalog: Dict[str, DeliveryRequest] = {}
        self.last_tick_matches: List[MatchResult] = []
        self.last_tick_latency_ms: float = 0.0
        self.loop = self._create_loop()

        if seed_initial_scenario:
            try:
                self.load_scenario("normal_metro", fleet_size=45, request_count=32, dropout_ratio=0.0, seed=42)
            except RuntimeError:
                # Allow server boot even if stmp_match is not yet compiled;
                # /api/health will accurately report stmp_match_ready=False.
                pass

    @staticmethod
    def _create_loop() -> DispatchGraphLoop:
        try:
            matcher = BipartiteMatcher()
        except RuntimeError:
            matcher = None
        if matcher is None:
            # Deferred instantiation: keep loop structure valid until binary is built.
            loop = DispatchGraphLoop.__new__(DispatchGraphLoop)
            loop.tick_interval_s = 2.0
            loop.matcher = None  # type: ignore[assignment]
            loop.obfuscator = WaypointObfuscator()
            loop.drivers = {}
            loop.requests = {}
            loop.active_routes = {}
            loop.completed_matches = []
            from python.graph_loop.loop import LoopMetrics

            loop.metrics = LoopMetrics()
            loop._total_duration_ms = 0.0
            return loop
        return DispatchGraphLoop(matcher=matcher, obfuscator=WaypointObfuscator())

    def _ensure_matcher(self) -> None:
        if self.loop.matcher is None:
            self.loop.matcher = BipartiteMatcher()

    def binary_status(self) -> Tuple[bool, str]:
        try:
            bin_path = resolve_match_binary()
            return True, str(bin_path)
        except RuntimeError as exc:
            return False, str(exc)

    def health(self) -> Dict[str, Any]:
        with self._lock:
            ready, detail = self.binary_status()
            active_drivers = sum(1 for d in self.loop.drivers.values() if d.is_online)
            return {
                "status": "ok" if ready else "degraded",
                "stmp_match_ready": ready,
                "stmp_match_path": detail if ready else None,
                "stmp_match_error": None if ready else detail,
                "scenario": self.scenario_name,
                "active_drivers": active_drivers,
                "total_drivers": len(self.loop.drivers),
                "dropped_drivers": len(self.loop.drivers) - active_drivers,
                "pending_requests": len(self.loop.requests),
                "total_matches": len(self.loop.completed_matches),
                "tick_count": self.loop.metrics.tick_count,
            }

    def register_or_update_driver(self, payload: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        if not isinstance(payload, dict):
            raise ValueError("Driver payload must be a JSON object.")

        driver_id = str(payload.get("driver_id") or f"drv_{uuid.uuid4().hex[:6]}")
        with self._lock:
            existing = self.loop.drivers.get(driver_id)
            if existing is not None:
                lat = float(payload.get("lat", existing.current_location.lat))
                lng = float(payload.get("lng", existing.current_location.lng))
                existing.current_location = Coordinate(lat=lat, lng=lng)
                if "max_weight_lbs" in payload:
                    existing.max_weight_lbs = float(payload["max_weight_lbs"])
                if "available_weight_lbs" in payload:
                    existing.available_weight_lbs = float(payload["available_weight_lbs"])
                if "max_volume_cuft" in payload:
                    existing.max_volume_cuft = float(payload["max_volume_cuft"])
                if "available_volume_cuft" in payload:
                    existing.available_volume_cuft = float(payload["available_volume_cuft"])
                if "cold_chain_capable" in payload:
                    existing.cold_chain_capable = bool(payload["cold_chain_capable"])
                if "is_online" in payload:
                    existing.is_online = bool(payload["is_online"])
                if "current_h3_cell" in payload:
                    existing.current_h3_cell = str(payload["current_h3_cell"])
                return _driver_dict(existing), False

            lat = float(payload.get("lat", 29.9511))
            lng = float(payload.get("lng", -90.0715))
            max_weight = float(payload.get("max_weight_lbs", 800.0))
            avail_weight = float(payload.get("available_weight_lbs", max_weight))
            max_vol = float(payload.get("max_volume_cuft", 40.0))
            avail_vol = float(payload.get("available_volume_cuft", max_vol))
            if max_weight <= 0 or max_vol <= 0:
                raise ValueError("Driver max_weight_lbs and max_volume_cuft must be positive.")

            driver = Driver(
                driver_id=driver_id,
                max_weight_lbs=max_weight,
                available_weight_lbs=avail_weight,
                max_volume_cuft=max_vol,
                available_volume_cuft=avail_vol,
                cold_chain_capable=bool(payload.get("cold_chain_capable", False)),
                current_location=Coordinate(lat=lat, lng=lng),
                current_h3_cell=str(payload.get("current_h3_cell", "8844594245fffff")),
                is_online=bool(payload.get("is_online", True)),
            )
            self.loop.register_driver(driver)
            return _driver_dict(driver), True

    def submit_request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Request payload must be a JSON object.")

        priority = parse_priority(payload.get("priority", "Standard"))
        weight = float(payload.get("weight_lbs", 50.0))
        volume = float(payload.get("volume_cuft", 5.0))
        if weight <= 0 or volume <= 0:
            raise ValueError("weight_lbs and volume_cuft must be positive.")

        requires_cold = bool(payload.get("requires_cold_chain", False))
        pickup_lat = float(payload.get("pickup_lat", payload.get("pickup", {}).get("lat", 29.9511)))
        pickup_lng = float(payload.get("pickup_lng", payload.get("pickup", {}).get("lng", -90.0715)))
        dropoff_lat = float(payload.get("dropoff_lat", payload.get("dropoff", {}).get("lat", 29.9850)))
        dropoff_lng = float(payload.get("dropoff_lng", payload.get("dropoff", {}).get("lng", -90.0350)))

        default_payouts = {
            PriorityTier.STANDARD: 45.0,
            PriorityTier.EXPEDITED: 85.0,
            PriorityTier.MEDICAL_CRITICAL: 165.0,
            PriorityTier.DISASTER_TRIAGE_FEMA: 280.0,
        }
        payout = float(payload.get("payout_usd", default_payouts[priority]))
        req_id = str(payload.get("request_id") or f"req_{uuid.uuid4().hex[:8]}")

        req = DeliveryRequest(
            request_id=req_id,
            pickup_location=Coordinate(lat=pickup_lat, lng=pickup_lng),
            pickup_h3_cell=str(payload.get("pickup_h3_cell", "8844594245fffff")),
            dropoff_location=Coordinate(lat=dropoff_lat, lng=dropoff_lng),
            dropoff_h3_cell=str(payload.get("dropoff_h3_cell", "8844594255fffff")),
            weight_lbs=weight,
            volume_cuft=volume,
            requires_cold_chain=requires_cold,
            priority=priority,
            deadline_epoch_s=float(payload.get("deadline_epoch_s", time.time() + 3600.0)),
            payout_usd=payout,
            min_temp_celsius=float(payload["min_temp_celsius"])
            if payload.get("min_temp_celsius") is not None
            else (2.0 if requires_cold else None),
            max_temp_celsius=float(payload["max_temp_celsius"])
            if payload.get("max_temp_celsius") is not None
            else (8.0 if requires_cold else None),
        )

        with self._lock:
            self.loop.submit_request(req)
            self.request_catalog[req.request_id] = req
            return _request_dict(req, status="pending")

    def _serialize_obfuscated_waypoints_locked(self) -> List[Dict[str, Any]]:
        waypoints: List[Dict[str, Any]] = []
        for req_id, route in self.loop.active_routes.items():
            driver = self.loop.drivers.get(route.driver_id)
            driver_loc = driver.current_location if driver else route.all_checkpoints[0]
            # Evaluate against a shallow copy so GET /api/state is idempotent
            route_snapshot = copy.copy(route)
            nav = self.loop.obfuscator.get_current_nav_instruction(route_snapshot, driver_loc)
            dist_m = driver_loc.distance_km(route.terminal_destination) * 1000.0
            waypoints.append(
                {
                    "request_id": req_id,
                    "driver_id": route.driver_id,
                    "checkpoint_index": nav.checkpoint_index,
                    "total_checkpoints": len(route.all_checkpoints),
                    "coordinate": _coord_dict(nav.coordinate),
                    "h3_cell_approx": nav.h3_cell_approx,
                    "is_terminal": nav.is_terminal,
                    "final_dropoff_hidden": not nav.is_terminal,
                    "checkpoint_token": nav.checkpoint_token,
                    "distance_to_destination_m": round(dist_m, 1),
                    "terminal_threshold_m": round(self.loop.obfuscator.terminal_threshold_km * 1000.0, 1),
                }
            )
        return waypoints

    def _serialize_matches_locked(self, matches: List[MatchResult]) -> List[Dict[str, Any]]:
        serialized: List[Dict[str, Any]] = []
        for m in matches:
            req = self.request_catalog.get(m.request_id)
            drv = self.loop.drivers.get(m.driver_id)
            serialized.append(
                {
                    "driver_id": m.driver_id,
                    "request_id": m.request_id,
                    "deadhead_km": round(m.deadhead_km, 3),
                    "delivery_km": round(m.delivery_km, 3),
                    "welfare_score": round(m.welfare_score, 2),
                    "priority": _PRIORITY_TO_NAME[PriorityTier(req.priority)] if req else "Standard",
                    "requires_cold_chain": req.requires_cold_chain if req else False,
                    "pickup": _coord_dict(req.pickup_location) if req else None,
                    "dropoff": _coord_dict(req.dropoff_location) if req else None,
                    "driver_location": _coord_dict(drv.current_location) if drv else None,
                }
            )
        return serialized

    def _compute_invariants_locked(self) -> Dict[str, Any]:
        completed = self.loop.completed_matches
        assigned_requests = [m.request_id for m in completed]
        double_dispatch = len(assigned_requests) - len(set(assigned_requests))

        offline_dispatched = sum(
            1
            for m in completed
            if m.driver_id in self.loop.drivers and not self.loop.drivers[m.driver_id].is_online
        )
        capacity_overruns = offline_dispatched
        for d in self.loop.drivers.values():
            if d.available_weight_lbs < -1e-4 or d.available_volume_cuft < -1e-4:
                capacity_overruns += 1

        total_drivers = len(self.loop.drivers)
        online_drivers = sum(1 for d in self.loop.drivers.values() if d.is_online)
        total_requests = len(self.request_catalog)
        denom = max(1, min(online_drivers, total_requests)) if total_requests > 0 and online_drivers > 0 else 1
        match_rate = min(100.0, (len(completed) / denom) * 100.0) if total_requests > 0 else 0.0

        fema_reqs = [
            r
            for r in self.request_catalog.values()
            if r.priority in (PriorityTier.DISASTER_TRIAGE_FEMA, PriorityTier.MEDICAL_CRITICAL)
        ]
        matched_ids = set(assigned_requests)
        fema_matched = sum(1 for r in fema_reqs if r.request_id in matched_ids)
        fema_match_rate = (fema_matched / len(fema_reqs) * 100.0) if fema_reqs else 100.0

        total_welfare = sum(m.welfare_score for m in completed)
        latency_ms = self.loop.metrics.last_tick_duration_ms
        latency_sla_ok = latency_ms < SLA_TARGET_MS

        passed = capacity_overruns == 0 and double_dispatch == 0 and latency_sla_ok

        return {
            "capacity_overrun_violations": capacity_overruns,
            "double_dispatch_violations": double_dispatch,
            "offline_drivers_dispatched": offline_dispatched,
            "latency_sla_ok": latency_sla_ok,
            "sla_target_ms": SLA_TARGET_MS,
            "total_welfare_score": round(total_welfare, 2),
            "match_rate_percent": round(match_rate, 2),
            "fema_critical_match_rate_percent": round(fema_match_rate, 2),
            "total_drivers": total_drivers,
            "online_drivers": online_drivers,
            "dropped_drivers": total_drivers - online_drivers,
            "total_requests": total_requests,
            "matched_requests": len(completed),
            "pending_requests": len(self.loop.requests),
            "passed_all_invariants": passed,
        }

    def tick(self) -> Dict[str, Any]:
        with self._lock:
            self._ensure_matcher()
            matches = self.loop.tick()
            self.last_tick_matches = matches
            self.last_tick_latency_ms = self.loop.metrics.last_tick_duration_ms
            return {
                "tick_count": self.loop.metrics.tick_count,
                "latency_ms": round(self.loop.metrics.last_tick_duration_ms, 2),
                "average_latency_ms": round(self.loop.metrics.average_tick_duration_ms, 2),
                "sla_target_ms": SLA_TARGET_MS,
                "new_matches_count": len(matches),
                "matches": self._serialize_matches_locked(matches),
                "obfuscated_waypoints": self._serialize_obfuscated_waypoints_locked(),
                "invariants": self._compute_invariants_locked(),
                "pending_requests": len(self.loop.requests),
                "active_drivers": sum(1 for d in self.loop.drivers.values() if d.is_online),
            }

    def load_scenario(
        self,
        scenario: str,
        fleet_size: Optional[int] = None,
        request_count: Optional[int] = None,
        dropout_ratio: Optional[float] = None,
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        normalized = scenario.strip().lower().replace("-", "_")
        if normalized in ("normal_metro", "normal"):
            sim_scenario = SimulationScenario.NORMAL_METRO
            canonical_name = "normal_metro"
            default_fleet = 60
            default_reqs = 45
            default_dropout = 0.0
            cold_ratio = 0.35
            default_seed = 42
        elif normalized in ("katrina_disaster", "fema_disaster_surge", "katrina"):
            sim_scenario = SimulationScenario.FEMA_DISASTER_SURGE
            canonical_name = "katrina_disaster"
            default_fleet = 90
            default_reqs = 75
            default_dropout = 0.40
            cold_ratio = 0.55
            default_seed = 99
        else:
            raise ValueError(
                f"Unknown scenario '{scenario}'. Expected 'normal_metro' or 'katrina_disaster'."
            )

        fleet_n = max(1, int(fleet_size if fleet_size is not None else default_fleet))
        req_n = max(1, int(request_count if request_count is not None else default_reqs))
        dropout = float(dropout_ratio if dropout_ratio is not None else default_dropout)
        if not (0.0 <= dropout < 1.0):
            raise ValueError("dropout_ratio must be in [0.0, 1.0).")
        rng_seed = int(seed if seed is not None else default_seed)

        generator = TelemetryGenerator(seed=rng_seed)
        drivers = generator.generate_fleet(fleet_n, cold_chain_ratio=cold_ratio)
        requests = generator.generate_requests(req_n, sim_scenario)

        with self._lock:
            self.loop = self._create_loop()
            self._ensure_matcher()
            self.scenario_name = canonical_name
            self.request_catalog = {}
            self.dropped_driver_ids = []

            for d in drivers:
                self.loop.register_driver(d)
            for r in requests:
                self.loop.submit_request(r)
                self.request_catalog[r.request_id] = r

            num_dropouts = int(fleet_n * dropout)
            if num_dropouts > 0:
                chaos_rng = random.Random(rng_seed + 1337)
                dropped = chaos_rng.sample(list(self.loop.drivers.keys()), num_dropouts)
                for d_id in dropped:
                    self.loop.drivers[d_id].is_online = False
                self.dropped_driver_ids = dropped

            matches = self.loop.tick()
            self.last_tick_matches = matches
            self.last_tick_latency_ms = self.loop.metrics.last_tick_duration_ms
            invariants = self._compute_invariants_locked()

            return {
                "scenario": canonical_name,
                "fleet_size": fleet_n,
                "request_count": req_n,
                "dropout_ratio": dropout,
                "drivers_dropped_count": len(self.dropped_driver_ids),
                "matches_completed": len(matches),
                "latency_ms": round(self.loop.metrics.last_tick_duration_ms, 2),
                "invariants": invariants,
                "state": self._snapshot_locked(),
            }

    def probe_obfuscator(
        self,
        request_id: Optional[str] = None,
        progress: float = 0.0,
        lat: Optional[float] = None,
        lng: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Simulate a driver advancing toward a matched route's destination to inspect
        Anti-Hijacking Waypoint Obfuscation without leaking the final dropoff
        until within the 800m terminal H3 k-ring.
        """
        with self._lock:
            if not self.loop.active_routes:
                raise ValueError("No active matched routes available to probe.")

            target_id = request_id if request_id and request_id in self.loop.active_routes else next(
                iter(self.loop.active_routes.keys())
            )
            route = self.loop.active_routes[target_id]
            req = self.request_catalog.get(target_id)
            pickup = req.pickup_location if req else route.all_checkpoints[0]
            dest = route.terminal_destination

            if lat is not None and lng is not None:
                sim_loc = Coordinate(lat=float(lat), lng=float(lng))
                total_km = max(1e-6, pickup.distance_km(dest))
                rem_km = sim_loc.distance_km(dest)
                eff_progress = max(0.0, min(1.0, 1.0 - (rem_km / total_km)))
            else:
                eff_progress = max(0.0, min(1.0, float(progress)))
                sim_loc = Coordinate(
                    lat=round(pickup.lat + eff_progress * (dest.lat - pickup.lat), 5),
                    lng=round(pickup.lng + eff_progress * (dest.lng - pickup.lng), 5),
                )

            # Evaluate progressive disclosure from checkpoint 0 up to sim_loc on a fresh copy
            probe_route = ObfuscatedRoute(
                request_id=route.request_id,
                driver_id=route.driver_id,
                all_checkpoints=list(route.all_checkpoints),
                disclosed_index=0,
                terminal_k_ring_entered=False,
                terminal_destination=route.terminal_destination,
            )
            # Advance disclosed_index to the checkpoint matching driver's progress
            if len(probe_route.all_checkpoints) > 1:
                step_idx = min(
                    len(probe_route.all_checkpoints) - 1,
                    int(eff_progress * len(probe_route.all_checkpoints)),
                )
                probe_route.disclosed_index = step_idx

            nav = self.loop.obfuscator.get_current_nav_instruction(probe_route, sim_loc)
            dist_to_dest_m = sim_loc.distance_km(dest) * 1000.0
            threshold_m = self.loop.obfuscator.terminal_threshold_km * 1000.0

            return {
                "request_id": route.request_id,
                "driver_id": route.driver_id,
                "progress": round(eff_progress, 3),
                "simulated_location": _coord_dict(sim_loc),
                "distance_to_destination_m": round(dist_to_dest_m, 1),
                "terminal_threshold_m": round(threshold_m, 1),
                "is_terminal": nav.is_terminal,
                "final_dropoff_hidden": not nav.is_terminal,
                "checkpoint_index": nav.checkpoint_index,
                "total_checkpoints": len(probe_route.all_checkpoints),
                "disclosed_waypoint": _coord_dict(nav.coordinate),
                "h3_cell_approx": nav.h3_cell_approx,
                "checkpoint_token": nav.checkpoint_token,
            }

    def _snapshot_locked(self) -> Dict[str, Any]:
        matched_ids = {m.request_id for m in self.loop.completed_matches}
        pending_reqs = [_request_dict(r, status="pending") for r in self.loop.requests.values()]
        all_reqs = [
            _request_dict(r, status="matched" if r.request_id in matched_ids else "pending")
            for r in self.request_catalog.values()
        ]
        return {
            "timestamp": time.time(),
            "scenario": self.scenario_name,
            "tick_count": self.loop.metrics.tick_count,
            "last_tick_latency_ms": round(self.loop.metrics.last_tick_duration_ms, 2),
            "average_tick_duration_ms": round(self.loop.metrics.average_tick_duration_ms, 2),
            "sla_target_ms": SLA_TARGET_MS,
            "drivers": [_driver_dict(d) for d in self.loop.drivers.values()],
            "requests": pending_reqs,
            "all_requests": all_reqs,
            "matches": self._serialize_matches_locked(self.loop.completed_matches),
            "obfuscated_waypoints": self._serialize_obfuscated_waypoints_locked(),
            "invariants": self._compute_invariants_locked(),
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()


class DispatchHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying shared DispatchState and shutdown event."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        state: DispatchState,
        sse_interval_s: float = DEFAULT_SSE_INTERVAL_S,
    ):
        self.state = state
        self.sse_interval_s = sse_interval_s
        self.shutdown_event = threading.Event()
        super().__init__(server_address, DispatchRequestHandler)

    def shutdown(self) -> None:
        self.shutdown_event.set()
        super().shutdown()


class DispatchRequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 + SSE request handler for OpenHaul Dispatch API & Demo UI."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy per-request stderr logs during tests unless verbose.
        if getattr(self.server, "verbose_logging", False):
            super().log_message(format, *args)

    @property
    def dispatch_state(self) -> DispatchState:
        return self.server.state  # type: ignore[attr-defined]

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: int, html_bytes: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Malformed JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON request body must be an object.")
        return data

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        if path in ("/", "/index.html"):
            if not INDEX_HTML_PATH.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Demo UI index.html not found."})
                return
            self._send_html(HTTPStatus.OK, INDEX_HTML_PATH.read_bytes())
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, self.dispatch_state.health())
            return

        if path == "/api/state":
            self._send_json(HTTPStatus.OK, self.dispatch_state.snapshot())
            return

        if path == "/api/stream":
            self._handle_sse_stream()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        try:
            if path == "/api/requests":
                created = self.dispatch_state.submit_request(body)
                self._send_json(HTTPStatus.CREATED, {"request": created})
                return

            if path == "/api/drivers":
                driver_data, is_new = self.dispatch_state.register_or_update_driver(body)
                status = HTTPStatus.CREATED if is_new else HTTPStatus.OK
                self._send_json(status, {"driver": driver_data, "created": is_new})
                return

            if path == "/api/tick":
                result = self.dispatch_state.tick()
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/api/scenario":
                scenario_name = str(body.get("scenario", "normal_metro"))
                result = self.dispatch_state.load_scenario(
                    scenario=scenario_name,
                    fleet_size=body.get("fleet_size"),
                    request_count=body.get("request_count"),
                    dropout_ratio=body.get("dropout_ratio"),
                    seed=body.get("seed"),
                )
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/api/obfuscator/probe":
                result = self.dispatch_state.probe_obfuscator(
                    request_id=body.get("request_id"),
                    progress=float(body.get("progress", 0.0)),
                    lat=body.get("lat"),
                    lng=body.get("lng"),
                )
                self._send_json(HTTPStatus.OK, result)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except RuntimeError as exc:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})

    def _handle_sse_stream(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        shutdown_event: threading.Event = self.server.shutdown_event  # type: ignore[attr-defined]
        interval: float = self.server.sse_interval_s  # type: ignore[attr-defined]

        try:
            while not shutdown_event.is_set():
                snapshot = self.dispatch_state.snapshot()
                frame = f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n".encode("utf-8")
                self.wfile.write(frame)
                self.wfile.flush()
                if shutdown_event.wait(interval):
                    break
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    seed_initial_scenario: bool = True,
    sse_interval_s: float = DEFAULT_SSE_INTERVAL_S,
    verbose: bool = False,
) -> DispatchHTTPServer:
    """Create and bind a ``DispatchHTTPServer`` ready to call ``serve_forever()``."""
    state = DispatchState(seed_initial_scenario=seed_initial_scenario)
    server = DispatchHTTPServer((host, port), state=state, sse_interval_s=sse_interval_s)
    server.verbose_logging = verbose  # type: ignore[attr-defined]
    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenHaul HTTP + SSE Dispatch API Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on (default: 8080)")
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Start with an empty fleet/request pool instead of seeding normal_metro.",
    )
    parser.add_argument(
        "--sse-interval",
        type=float,
        default=DEFAULT_SSE_INTERVAL_S,
        help="SSE snapshot push interval in seconds (default: 2.0).",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress HTTP request access logs.")
    args = parser.parse_args(argv)

    server = create_server(
        host=args.host,
        port=args.port,
        seed_initial_scenario=not args.no_seed,
        sse_interval_s=args.sse_interval,
        verbose=not args.quiet,
    )
    bound_host, bound_port = server.server_address[:2]
    print(f"OpenHaul Dispatch API & Demo UI listening on http://{bound_host}:{bound_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down OpenHaul Dispatch API server...")
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
