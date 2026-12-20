"""SQLite persistence for the leased chauffeur fleet.

The schema uses portable SQL types so the same statements can move to Postgres.
The default database path is `<repo>/data/chauffeur.db`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = _REPO_ROOT / "data" / "chauffeur.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS chauffeurs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    license_number TEXT NOT NULL,
    status TEXT NOT NULL,
    rating REAL NOT NULL,
    current_lat REAL NOT NULL,
    current_lng REAL NOT NULL,
    current_h3 TEXT NOT NULL,
    hourly_pay_usd REAL NOT NULL,
    per_mile_pay_usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS vehicles (
    id TEXT PRIMARY KEY,
    vin TEXT NOT NULL,
    plate TEXT NOT NULL,
    make TEXT NOT NULL,
    model TEXT NOT NULL,
    year INTEGER NOT NULL,
    color TEXT NOT NULL,
    vehicle_class TEXT NOT NULL,
    lease_provider TEXT NOT NULL,
    monthly_lease_usd REAL NOT NULL,
    monthly_mileage_cap REAL NOT NULL,
    overage_per_mile_usd REAL NOT NULL,
    miles_used_this_month REAL NOT NULL,
    odometer_miles REAL NOT NULL,
    availability TEXT NOT NULL,
    maintenance_status TEXT NOT NULL,
    commercial_auto_status TEXT NOT NULL,
    hnoa_coverage_status TEXT NOT NULL,
    inspection_expires_epoch_s INTEGER NOT NULL,
    assigned_chauffeur_id TEXT,
    current_lat REAL NOT NULL,
    current_lng REAL NOT NULL,
    current_h3 TEXT NOT NULL,
    lease_start TEXT NOT NULL,
    lease_end TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS rides (
    id TEXT PRIMARY KEY,
    rider_name TEXT NOT NULL,
    rider_phone TEXT NOT NULL,
    pickup_label TEXT NOT NULL,
    dropoff_label TEXT NOT NULL,
    pickup_lat REAL NOT NULL,
    pickup_lng REAL NOT NULL,
    pickup_h3 TEXT NOT NULL,
    dropoff_lat REAL NOT NULL,
    dropoff_lng REAL NOT NULL,
    dropoff_h3 TEXT NOT NULL,
    vehicle_class TEXT NOT NULL,
    priority TEXT NOT NULL,
    schedule_type TEXT NOT NULL,
    scheduled_pickup_epoch_s INTEGER,
    flight_number TEXT,
    vip_notes TEXT,
    passenger_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    assigned_vehicle_id TEXT,
    assigned_chauffeur_id TEXT,
    handoff_pin TEXT,
    handoff_commitment TEXT,
    handoff_verified INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    completed_at INTEGER,
    actual_miles REAL,
    deadhead_km REAL,
    trip_km REAL,
    economics_json TEXT,
    nav_json TEXT
);

CREATE TABLE IF NOT EXISTS ride_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ride_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ride_id TEXT,
    vehicle_id TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    h3 TEXT NOT NULL,
    speed_mph REAL NOT NULL,
    heading REAL NOT NULL,
    recorded_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Optional[os.PathLike | str] = None):
        env_path = os.environ.get("OPENHAUL_CHAUFFEUR_DB")
        self.path = Path(path or env_path or DEFAULT_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            return [dict(row) for row in cur.fetchall()]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, row: Dict[str, Any]) -> None:
        columns = ", ".join(row.keys())
        placeholders = ", ".join("?" for _ in row)
        self.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
            list(row.values()),
        )

    def update(self, table: str, key: str, key_value: Any, fields: Dict[str, Any]) -> None:
        assignments = ", ".join(f"{col} = ?" for col in fields)
        self.execute(
            f"UPDATE {table} SET {assignments} WHERE {key} = ?",
            list(fields.values()) + [key_value],
        )

    def count(self, table: str) -> int:
        row = self.query_one(f"SELECT COUNT(*) AS n FROM {table}")
        return int(row["n"]) if row else 0

    def get_meta(self, key: str) -> Optional[str]:
        row = self.query_one("SELECT value FROM meta WHERE key = ?", (key,))
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


def loads(value: Optional[str], default: Any = None) -> Any:
    if not value:
        return default
    return json.loads(value)
