"""Periodic chauffeur dispatch loop.

Reuses OpenHaul graph-loop ideas: a matching tick, progressive waypoint
obfuscation, and a sub-2000 ms latency budget. Matching and VIP disclosure are
delegated to `chauffeur_engine`; the Python `WaypointObfuscator` remains the
parcel-protocol implementation and is used here as a corridor sanity check.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from python.graph_loop.matcher import Coordinate
from python.graph_loop.obfuscator import WaypointObfuscator

from .engine import ChauffeurEngine


@dataclass
class ChauffeurLoopMetrics:
    tick_count: int = 0
    last_tick_duration_ms: float = 0.0
    last_match_count: int = 0


class ChauffeurDispatchLoop:
    """One matching pass over available leased vehicles and requested rides."""

    def __init__(
        self,
        engine: Optional[ChauffeurEngine] = None,
        obfuscator: Optional[WaypointObfuscator] = None,
    ):
        self.engine = engine or ChauffeurEngine()
        self.obfuscator = obfuscator or WaypointObfuscator()
        self.metrics = ChauffeurLoopMetrics()

    def tick(
        self,
        vehicles: List[Dict[str, Any]],
        rides: List[Dict[str, Any]],
        now_epoch_s: int,
    ) -> Dict[str, Any]:
        start = time.perf_counter()
        result = self.engine.match(vehicles, rides, now_epoch_s)
        duration_ms = (time.perf_counter() - start) * 1000.0
        self.metrics.tick_count += 1
        self.metrics.last_tick_duration_ms = duration_ms
        self.metrics.last_match_count = len(result.get("matches", []))
        result["tick_duration_ms"] = duration_ms
        return result

    def corridor_preview(
        self,
        ride_id: str,
        chauffeur_id: str,
        pickup: Dict[str, float],
        dropoff: Dict[str, float],
    ) -> Dict[str, Any]:
        """Build the OpenHaul obfuscated corridor used as a safety overlay."""
        route = self.obfuscator.generate_obfuscated_route(
            request_id=ride_id,
            driver_id=chauffeur_id,
            pickup=Coordinate(lat=pickup["lat"], lng=pickup["lng"]),
            destination=Coordinate(lat=dropoff["lat"], lng=dropoff["lng"]),
        )
        nav = self.obfuscator.get_current_nav_instruction(
            route, Coordinate(lat=pickup["lat"], lng=pickup["lng"])
        )
        return {
            "checkpoint_count": len(route.all_checkpoints),
            "terminal_withheld": not nav.is_terminal,
            "first_checkpoint": {"lat": nav.coordinate.lat, "lng": nav.coordinate.lng},
        }
