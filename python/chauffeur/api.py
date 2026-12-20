"""FastAPI application for the OpenHaul private chauffeur service."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .service import ChauffeurService

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="OpenHaul Private Chauffeur",
    description="Leased-fleet chauffeur booking, dispatch, and unit economics.",
    version="0.1.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_service: Optional[ChauffeurService] = None


def get_service() -> ChauffeurService:
    global _service
    if _service is None:
        _service = ChauffeurService()
    return _service


def reset_service(service: Optional[ChauffeurService] = None) -> None:
    global _service
    _service = service


class QuoteIn(BaseModel):
    pickup_lat: float
    pickup_lng: float
    dropoff_lat: float
    dropoff_lng: float
    vehicle_class: str
    priority: str = "STANDARD"
    scheduled: bool = False
    passenger_count: int = 1


class RideIn(QuoteIn):
    rider_name: str
    rider_phone: str
    pickup_label: str
    dropoff_label: str
    scheduled_pickup_epoch_s: Optional[int] = None
    flight_number: Optional[str] = None
    vip_notes: Optional[str] = None


class TransitionIn(BaseModel):
    to_state: str
    pin: Optional[str] = None


class TelemetryIn(BaseModel):
    lat: float
    lng: float
    speed_mph: float = 0.0
    heading: float = 0.0


class VehicleIn(BaseModel):
    id: Optional[str] = None
    vin: str
    plate: str
    make: str
    model: str
    year: int
    color: str = "Black"
    vehicle_class: str
    lease_provider: str
    monthly_lease_usd: float
    monthly_mileage_cap: float
    overage_per_mile_usd: float = 0.45
    miles_used_this_month: float = 0.0
    odometer_miles: float = 0.0
    availability: str = "AVAILABLE"
    maintenance_status: str = "CURRENT"
    commercial_auto_status: str = "ACTIVE"
    hnoa_coverage_status: str = "ACTIVE"
    inspection_expires_epoch_s: Optional[int] = None
    assigned_chauffeur_id: Optional[str] = None
    current_lat: float
    current_lng: float
    lease_start: str = "2026-01-01"
    lease_end: str = "2028-12-31"
    notes: str = ""


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail="not found")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@app.get("/api/health")
def health() -> Dict[str, Any]:
    service = get_service()
    return {
        "ok": True,
        "service": "openhaul-chauffeur",
        "engine": str(service.engine.binary_path),
        "db": str(service.db.path),
    }


@app.get("/api/places")
def places() -> Dict[str, Any]:
    return {"places": get_service().places()}


@app.post("/api/quotes")
def create_quote(body: QuoteIn) -> Dict[str, Any]:
    try:
        return get_service().quote(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.get("/api/rides")
def list_rides(audience: str = Query("ops")) -> Dict[str, Any]:
    return {"rides": get_service().list_rides(audience=audience)}


@app.post("/api/rides")
def create_ride(body: RideIn) -> Dict[str, Any]:
    try:
        payload = body.model_dump()
        payload["scheduled"] = bool(body.scheduled_pickup_epoch_s)
        return get_service().create_ride(payload)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.get("/api/rides/{ride_id}")
def get_ride(ride_id: str, audience: str = Query("rider")) -> Dict[str, Any]:
    try:
        return get_service().get_ride(ride_id, audience=audience)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/rides/{ride_id}/dispatch")
def dispatch_ride(ride_id: str) -> Dict[str, Any]:
    try:
        return get_service().dispatch_ride(ride_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/rides/{ride_id}/transition")
def transition_ride(ride_id: str, body: TransitionIn) -> Dict[str, Any]:
    try:
        return get_service().transition_ride(ride_id, body.to_state, body.pin)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/rides/{ride_id}/cancel")
def cancel_ride(ride_id: str) -> Dict[str, Any]:
    try:
        return get_service().transition_ride(ride_id, "CANCELED")
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/rides/{ride_id}/dispute")
def dispute_ride(ride_id: str) -> Dict[str, Any]:
    try:
        return get_service().transition_ride(ride_id, "DISPUTED")
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/rides/{ride_id}/telemetry")
def ride_telemetry(ride_id: str, body: TelemetryIn) -> Dict[str, Any]:
    service = get_service()
    try:
        ride = service.get_ride(ride_id, audience="ops")
        if not ride["assigned_vehicle_id"]:
            raise ValueError("ride has no assigned vehicle")
        return service.record_telemetry(
            ride_id,
            ride["assigned_vehicle_id"],
            body.lat,
            body.lng,
            body.speed_mph,
            body.heading,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.get("/api/fleet")
def list_fleet() -> Dict[str, Any]:
    return {"vehicles": get_service().list_vehicles()}


@app.get("/api/fleet/{vehicle_id}")
def get_vehicle(vehicle_id: str) -> Dict[str, Any]:
    try:
        return get_service().get_vehicle(vehicle_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/fleet")
def create_vehicle(body: VehicleIn) -> Dict[str, Any]:
    try:
        return get_service().upsert_vehicle(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.put("/api/fleet/{vehicle_id}")
def update_vehicle(vehicle_id: str, body: VehicleIn) -> Dict[str, Any]:
    try:
        payload = body.model_dump()
        payload["id"] = vehicle_id
        return get_service().upsert_vehicle(payload, vehicle_id=vehicle_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.get("/api/chauffeurs")
def list_chauffeurs() -> Dict[str, Any]:
    return {"chauffeurs": get_service().list_chauffeurs()}


@app.get("/api/ops/dashboard")
def dashboard() -> Dict[str, Any]:
    return get_service().dashboard()


@app.get("/api/ops/map")
def map_state() -> Dict[str, Any]:
    return get_service().map_state()


@app.post("/api/ops/match")
def match_open_rides() -> Dict[str, Any]:
    try:
        return get_service().dispatch_match()
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.post("/api/ops/tick")
def ops_tick() -> Dict[str, Any]:
    try:
        return get_service().progress_active_rides()
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
