"""
Zero-Knowledge custody and H3 geospatial bridge for the Python dispatch loop & chaos simulator.

Cryptographic verification (Ed25519 RFID handover signatures, Groth16 BN254 cold-chain
range-and-commitment proofs) lives in `crates/zk-custody` (`zk_custody_cli`), and
coordinate-to-H3 cell derivation lives in `crates/stmp-core` (`h3_cell`).
This module serializes payloads to JSON, runs the compiled Rust binaries, and maps
responses back to Python dataclasses. There is no Python crypto/H3 fallback.

Binary lookup:
  - `zk_custody_cli`: `OPENHAUL_ZK_CUSTODY_BIN` env var or `<repo>/target/debug/zk_custody_cli`
  - `h3_cell`:        `OPENHAUL_H3_CELL_BIN` env var or `<repo>/target/debug/h3_cell`
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .matcher import Coordinate, H3_RESOLUTION

ZK_BIN_ENV_VAR = "OPENHAUL_ZK_CUSTODY_BIN"
H3_BIN_ENV_VAR = "OPENHAUL_H3_CELL_BIN"
_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ZK_BIN_PATH = _REPO_ROOT / "target" / "debug" / "zk_custody_cli"
DEFAULT_H3_BIN_PATH = _REPO_ROOT / "target" / "debug" / "h3_cell"


def _resolve_binary(
    path: Union[str, os.PathLike, None],
    env_var: str,
    default_path: Path,
    bin_name: str,
) -> Path:
    if path is None:
        override = os.environ.get(env_var)
        path = override if override else default_path
    candidate = Path(path)
    if not (candidate.is_file() and os.access(candidate, os.X_OK)):
        raise RuntimeError(
            f"{bin_name} binary not found or not executable at {candidate}. "
            f"Build it from the repo root with `cargo build --bin {bin_name}`, "
            f"or set {env_var} to its path."
        )
    return candidate


def resolve_zk_custody_binary(path: Union[str, os.PathLike, None] = None) -> Path:
    """Returns the zk_custody_cli path, or raises RuntimeError if missing/not executable."""
    return _resolve_binary(path, ZK_BIN_ENV_VAR, DEFAULT_ZK_BIN_PATH, "zk_custody_cli")


def resolve_h3_binary(path: Union[str, os.PathLike, None] = None) -> Path:
    """Returns the h3_cell path, or raises RuntimeError if missing/not executable."""
    return _resolve_binary(path, H3_BIN_ENV_VAR, DEFAULT_H3_BIN_PATH, "h3_cell")


def derive_h3_cells(
    coords: Sequence[Union[Coordinate, Tuple[float, float]]],
    resolution: int = H3_RESOLUTION,
    binary_path: Union[str, os.PathLike, None] = None,
) -> List[str]:
    """Derives real H3 cell hex strings for a batch of coordinates via the Rust `h3_cell` binary."""
    if not coords:
        return []
    binary = resolve_h3_binary(binary_path)
    payload = []
    for item in coords:
        if isinstance(item, Coordinate):
            lat, lng = item.lat, item.lng
        else:
            lat, lng = item
        payload.append({"lat": float(lat), "lng": float(lng), "res": int(resolution)})

    proc = subprocess.run(
        [str(binary)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"h3_cell exited with status {proc.returncode}: {proc.stderr.strip()}"
        )
    try:
        cells = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"h3_cell produced invalid JSON: {exc}") from exc
    if not isinstance(cells, list) or len(cells) != len(coords):
        raise RuntimeError("h3_cell returned unexpected output length")
    return [str(c) for c in cells]


def derive_h3_cell(
    lat: float,
    lng: float,
    resolution: int = H3_RESOLUTION,
    binary_path: Union[str, os.PathLike, None] = None,
) -> str:
    """Derives a single real H3 cell hex string from (lat, lng)."""
    return derive_h3_cells([(lat, lng)], resolution=resolution, binary_path=binary_path)[0]


@dataclass
class RfidScanEvent:
    tag_id: str
    package_id: str
    driver_id: str
    timestamp_epoch_s: int
    reader_public_key: str
    signature_hex: str
    location_h3: str


@dataclass
class RfidVerificationResult:
    signature_valid: bool
    commitment: str
    event: Optional[RfidScanEvent] = None
    tampered: bool = False


@dataclass
class ColdChainProofResult:
    in_band: bool
    proof_verified: bool
    commitment_hex: str
    proof_bytes_len: int
    proof_type: Optional[str] = None
    error: Optional[str] = None


class ZkCustodyBridge:
    """Thin client for the Rust `zk_custody_cli` binary."""

    def __init__(self, binary_path: Union[str, os.PathLike, None] = None):
        self.binary_path = resolve_zk_custody_binary(binary_path)

    def _invoke(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        proc = subprocess.run(
            [str(self.binary_path)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"zk_custody_cli exited with status {proc.returncode}: {proc.stderr.strip()}"
            )
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"zk_custody_cli produced invalid JSON: {exc}") from exc

    def verify_rfid(self, event: Union[RfidScanEvent, Dict[str, Any]]) -> RfidVerificationResult:
        event_dict = asdict(event) if isinstance(event, RfidScanEvent) else dict(event)
        out = self._invoke({"action": "verify_rfid", "event": event_dict})
        return RfidVerificationResult(
            signature_valid=bool(out["signature_valid"]),
            commitment=str(out["commitment"]),
            event=RfidScanEvent(**event_dict),
            tampered=False,
        )

    def sign_and_verify_rfid(
        self,
        tag_id: str,
        package_id: str,
        driver_id: str,
        timestamp_epoch_s: int,
        location_h3: str,
        tamper: bool = False,
        seed: Optional[int] = None,
    ) -> RfidVerificationResult:
        payload: Dict[str, Any] = {
            "action": "sign_and_verify_rfid",
            "tag_id": tag_id,
            "package_id": package_id,
            "driver_id": driver_id,
            "timestamp_epoch_s": int(timestamp_epoch_s),
            "location_h3": location_h3,
            "tamper": bool(tamper),
        }
        if seed is not None:
            payload["seed"] = int(seed)
        out = self._invoke(payload)
        return RfidVerificationResult(
            signature_valid=bool(out["signature_valid"]),
            commitment=str(out["commitment"]),
            event=RfidScanEvent(**out["event"]),
            tampered=bool(out["tampered"]),
        )

    def prove_and_verify_cold_chain(
        self,
        readings_celsius: Sequence[float],
        min_celsius: float = 2.0,
        max_celsius: float = 8.0,
        seed: Optional[int] = None,
    ) -> ColdChainProofResult:
        payload: Dict[str, Any] = {
            "action": "prove_and_verify_cold_chain",
            "readings_celsius": [float(r) for r in readings_celsius],
            "min_celsius": float(min_celsius),
            "max_celsius": float(max_celsius),
        }
        if seed is not None:
            payload["seed"] = int(seed)
        out = self._invoke(payload)
        return ColdChainProofResult(
            in_band=bool(out["in_band"]),
            proof_verified=bool(out["proof_verified"]),
            commitment_hex=str(out["commitment_hex"]),
            proof_bytes_len=int(out["proof_bytes_len"]),
            proof_type=out.get("proof_type"),
            error=out.get("error"),
        )
