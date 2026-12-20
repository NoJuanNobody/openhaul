"""Client for the Rust `chauffeur_engine` binary.

Matching, quotes, lease status, ride transitions, handoff commitments, H3 cells,
and VIP waypoint disclosure are computed in `crates/chauffeur-core`. This module
serializes JSON, runs the binary, and returns the parsed response. There is no
Python fallback.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Union

BIN_ENV_VAR = "OPENHAUL_CHAUFFEUR_ENGINE_BIN"
_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BIN_PATH = _REPO_ROOT / "target" / "debug" / "chauffeur_engine"


def resolve_engine_binary(path: Union[str, os.PathLike, None] = None) -> Path:
    """Return the chauffeur_engine path, or raise if it is not executable."""
    if path is None:
        override = os.environ.get(BIN_ENV_VAR)
        path = override if override else DEFAULT_BIN_PATH
    candidate = Path(path)
    if not (candidate.is_file() and os.access(candidate, os.X_OK)):
        raise RuntimeError(
            f"chauffeur_engine binary not found or not executable at {candidate}. "
            "Build it from the repo root with `cargo build --bin chauffeur_engine`, "
            f"or set {BIN_ENV_VAR} to its path."
        )
    return candidate


class ChauffeurEngine:
    """Thin process client for one engine operation per call."""

    def __init__(self, binary_path: Union[str, os.PathLike, None] = None):
        self.binary_path = resolve_engine_binary(binary_path)

    def call(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        proc = subprocess.run(
            [str(self.binary_path)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"chauffeur_engine exited with status {proc.returncode}: "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )
        try:
            output = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"chauffeur_engine produced invalid JSON: {exc}") from exc
        if output.get("kind") == "error":
            raise RuntimeError(output.get("message", "chauffeur_engine error"))
        return output

    def match(
        self,
        vehicles: list,
        rides: list,
        now_epoch_s: int,
    ) -> Dict[str, Any]:
        return self.call(
            {
                "op": "match",
                "vehicles": vehicles,
                "rides": rides,
                "now_epoch_s": now_epoch_s,
            }
        )

    def quote(
        self,
        vehicle_class: str,
        priority: str,
        trip_km: float,
        scheduled: bool,
        passenger_count: int,
    ) -> Dict[str, Any]:
        return self.call(
            {
                "op": "quote",
                "quote": {
                    "vehicle_class": vehicle_class,
                    "priority": priority,
                    "trip_km": trip_km,
                    "scheduled": scheduled,
                    "passenger_count": passenger_count,
                },
            }
        )["quote"]

    def economics(self, **kwargs: Any) -> Dict[str, Any]:
        payload = {"op": "economics", **kwargs}
        return self.call(payload)["economics"]

    def cell(self, lat: float, lng: float, resolution: int = 8) -> Dict[str, Any]:
        return self.call(
            {"op": "cell", "lat": lat, "lng": lng, "resolution": resolution}
        )["cell"]

    def lease_status(self, lease: Dict[str, Any], trip_km: float = 0.0) -> Dict[str, Any]:
        return self.call({"op": "lease_status", "lease": lease, "trip_km": trip_km})[
            "status"
        ]

    def can_transition(self, from_state: str, to_state: str) -> bool:
        return bool(
            self.call(
                {"op": "can_transition", "from": from_state, "to": to_state}
            )["allowed"]
        )

    def issue_handoff(
        self, ride_id: str, chauffeur_id: str, pickup_h3: str, nonce: str
    ) -> Dict[str, str]:
        result = self.call(
            {
                "op": "handoff_issue",
                "ride_id": ride_id,
                "chauffeur_id": chauffeur_id,
                "pickup_h3": pickup_h3,
                "nonce": nonce,
            }
        )
        return {"pin": result["pin"], "commitment": result["commitment"]}

    def verify_handoff(
        self,
        ride_id: str,
        chauffeur_id: str,
        pin: str,
        pickup_h3: str,
        commitment: str,
    ) -> bool:
        return bool(
            self.call(
                {
                    "op": "handoff_verify",
                    "ride_id": ride_id,
                    "chauffeur_id": chauffeur_id,
                    "pin": pin,
                    "pickup_h3": pickup_h3,
                    "commitment": commitment,
                }
            )["valid"]
        )

    def obfuscate(
        self,
        pickup: Dict[str, float],
        dropoff: Dict[str, float],
        current: Dict[str, float],
        priority: str,
        ride_in_transit: bool,
        rider_name: str,
    ) -> Dict[str, Any]:
        return self.call(
            {
                "op": "obfuscate",
                "pickup": pickup,
                "dropoff": dropoff,
                "current": current,
                "priority": priority,
                "ride_in_transit": ride_in_transit,
                "rider_name": rider_name,
            }
        )
