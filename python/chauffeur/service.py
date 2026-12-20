"""Application service for leased-fleet chauffeur operations."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

from .db import Database, dumps, loads
from .engine import ChauffeurEngine
from .geo import PLACES, haversine_km, interpolate
from .loop import ChauffeurDispatchLoop
from .seed import seed_if_empty

ACTIVE_RIDE_STATES = {
    "DISPATCHED",
    "CHAUFFEUR_EN_ROUTE",
    "ARRIVED",
    "IN_TRANSIT",
}


def _now() -> int:
    return int(time.time())


def _lease_from_vehicle(vehicle: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "lease_provider": vehicle["lease_provider"],
        "monthly_cost_usd": vehicle["monthly_lease_usd"],
        "monthly_mileage_cap": vehicle["monthly_mileage_cap"],
        "overage_per_mile_usd": vehicle["overage_per_mile_usd"],
        "miles_used_this_month": vehicle["miles_used_this_month"],
        "odometer_miles": vehicle["odometer_miles"],
    }


class ChauffeurService:
    def __init__(
        self,
        db: Optional[Database] = None,
        engine: Optional[ChauffeurEngine] = None,
    ):
        self.db = db or Database()
        self.engine = engine or ChauffeurEngine()
        self.loop = ChauffeurDispatchLoop(engine=self.engine)
        seed_if_empty(self.db, self.engine)

    def places(self) -> List[Dict[str, Any]]:
        return list(PLACES)

    def _event(self, ride_id: str, event_type: str, payload: Dict[str, Any]) -> None:
        self.db.insert(
            "ride_events",
            {
                "ride_id": ride_id,
                "event_type": event_type,
                "payload_json": dumps(payload),
                "created_at": _now(),
            },
        )

    def list_chauffeurs(self) -> List[Dict[str, Any]]:
        return self.db.query("SELECT * FROM chauffeurs ORDER BY name")

    def list_vehicles(self) -> List[Dict[str, Any]]:
        vehicles = self.db.query("SELECT * FROM vehicles ORDER BY vehicle_class, id")
        chauffeurs = {c["id"]: c for c in self.list_chauffeurs()}
        enriched = []
        for vehicle in vehicles:
            status = self.engine.lease_status(_lease_from_vehicle(vehicle))
            chauffeur = chauffeurs.get(vehicle["assigned_chauffeur_id"])
            item = dict(vehicle)
            item["lease_status"] = status
            item["chauffeur"] = chauffeur
            item["monthly_obligation_usd"] = vehicle["monthly_lease_usd"]
            enriched.append(item)
        return enriched

    def get_vehicle(self, vehicle_id: str) -> Dict[str, Any]:
        vehicle = self.db.query_one("SELECT * FROM vehicles WHERE id = ?", (vehicle_id,))
        if vehicle is None:
            raise KeyError(vehicle_id)
        vehicle["lease_status"] = self.engine.lease_status(_lease_from_vehicle(vehicle))
        if vehicle["assigned_chauffeur_id"]:
            vehicle["chauffeur"] = self.db.query_one(
                "SELECT * FROM chauffeurs WHERE id = ?",
                (vehicle["assigned_chauffeur_id"],),
            )
        return vehicle

    def upsert_vehicle(self, payload: Dict[str, Any], vehicle_id: Optional[str] = None) -> Dict[str, Any]:
        now_id = vehicle_id or payload.get("id") or f"veh_{uuid.uuid4().hex[:8]}"
        lat = float(payload["current_lat"])
        lng = float(payload["current_lng"])
        cell = self.engine.cell(lat, lng)["index_hex"]
        row = {
            "id": now_id,
            "vin": payload["vin"],
            "plate": payload["plate"],
            "make": payload["make"],
            "model": payload["model"],
            "year": int(payload["year"]),
            "color": payload.get("color") or "Black",
            "vehicle_class": payload["vehicle_class"],
            "lease_provider": payload["lease_provider"],
            "monthly_lease_usd": float(payload["monthly_lease_usd"]),
            "monthly_mileage_cap": float(payload["monthly_mileage_cap"]),
            "overage_per_mile_usd": float(payload.get("overage_per_mile_usd") or 0.45),
            "miles_used_this_month": float(payload.get("miles_used_this_month") or 0.0),
            "odometer_miles": float(payload.get("odometer_miles") or 0.0),
            "availability": payload.get("availability") or "AVAILABLE",
            "maintenance_status": payload.get("maintenance_status") or "CURRENT",
            "commercial_auto_status": payload.get("commercial_auto_status") or "ACTIVE",
            "hnoa_coverage_status": payload.get("hnoa_coverage_status") or "ACTIVE",
            "inspection_expires_epoch_s": int(
                payload.get("inspection_expires_epoch_s") or (_now() + 180 * 24 * 3600)
            ),
            "assigned_chauffeur_id": payload.get("assigned_chauffeur_id") or None,
            "current_lat": lat,
            "current_lng": lng,
            "current_h3": cell,
            "lease_start": payload.get("lease_start") or "2026-01-01",
            "lease_end": payload.get("lease_end") or "2028-12-31",
            "notes": payload.get("notes") or "",
        }
        existing = self.db.query_one("SELECT * FROM vehicles WHERE id = ?", (now_id,))
        if existing:
            if payload.get("inspection_expires_epoch_s") in (None, "", 0):
                row["inspection_expires_epoch_s"] = existing["inspection_expires_epoch_s"]
            if not payload.get("lease_start"):
                row["lease_start"] = existing["lease_start"]
            if not payload.get("lease_end"):
                row["lease_end"] = existing["lease_end"]
            fields = dict(row)
            fields.pop("id")
            self.db.update("vehicles", "id", now_id, fields)
        else:
            self.db.insert("vehicles", row)
        if row["assigned_chauffeur_id"]:
            self.db.update(
                "chauffeurs",
                "id",
                row["assigned_chauffeur_id"],
                {
                    "current_lat": lat,
                    "current_lng": lng,
                    "current_h3": cell,
                },
            )
        return self.get_vehicle(now_id)

    def quote(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pickup_lat = float(payload["pickup_lat"])
        pickup_lng = float(payload["pickup_lng"])
        dropoff_lat = float(payload["dropoff_lat"])
        dropoff_lng = float(payload["dropoff_lng"])
        trip_km = haversine_km(pickup_lat, pickup_lng, dropoff_lat, dropoff_lng)
        quote = self.engine.quote(
            payload["vehicle_class"],
            payload.get("priority") or "STANDARD",
            trip_km,
            bool(payload.get("scheduled")),
            int(payload.get("passenger_count") or 1),
        )
        quote["pickup_h3"] = self.engine.cell(pickup_lat, pickup_lng)["index_hex"]
        quote["dropoff_h3"] = self.engine.cell(dropoff_lat, dropoff_lng)["index_hex"]
        return quote

    def create_ride(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        quote = self.quote(payload)
        ride_id = f"ride_{uuid.uuid4().hex[:10]}"
        now = _now()
        scheduled = payload.get("scheduled_pickup_epoch_s")
        schedule_type = "SCHEDULED" if scheduled else "ON_DEMAND"
        row = {
            "id": ride_id,
            "rider_name": payload["rider_name"].strip(),
            "rider_phone": payload["rider_phone"].strip(),
            "pickup_label": payload["pickup_label"].strip(),
            "dropoff_label": payload["dropoff_label"].strip(),
            "pickup_lat": float(payload["pickup_lat"]),
            "pickup_lng": float(payload["pickup_lng"]),
            "pickup_h3": quote["pickup_h3"],
            "dropoff_lat": float(payload["dropoff_lat"]),
            "dropoff_lng": float(payload["dropoff_lng"]),
            "dropoff_h3": quote["dropoff_h3"],
            "vehicle_class": payload["vehicle_class"],
            "priority": payload.get("priority") or "STANDARD",
            "schedule_type": schedule_type,
            "scheduled_pickup_epoch_s": int(scheduled) if scheduled else None,
            "flight_number": (payload.get("flight_number") or "").strip() or None,
            "vip_notes": (payload.get("vip_notes") or "").strip() or None,
            "passenger_count": int(payload.get("passenger_count") or 1),
            "status": "REQUESTED",
            "quote_json": dumps(quote),
            "assigned_vehicle_id": None,
            "assigned_chauffeur_id": None,
            "handoff_pin": None,
            "handoff_commitment": None,
            "handoff_verified": 0,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "actual_miles": None,
            "deadhead_km": None,
            "trip_km": quote["trip_km"],
            "economics_json": None,
            "nav_json": None,
        }
        if not row["rider_name"] or not row["rider_phone"]:
            raise ValueError("rider name and phone are required")
        self.db.insert("rides", row)
        self._event(ride_id, "REQUESTED", {"quote_total": quote["total_usd"]})
        return self.get_ride(ride_id, audience="rider")

    def _ride_row(self, ride_id: str) -> Dict[str, Any]:
        ride = self.db.query_one("SELECT * FROM rides WHERE id = ?", (ride_id,))
        if ride is None:
            raise KeyError(ride_id)
        return ride

    def _public_ride(self, ride: Dict[str, Any], audience: str) -> Dict[str, Any]:
        quote = loads(ride["quote_json"], {})
        economics = loads(ride["economics_json"])
        vehicle = None
        chauffeur = None
        if ride["assigned_vehicle_id"]:
            vehicle = self.db.query_one(
                "SELECT * FROM vehicles WHERE id = ?", (ride["assigned_vehicle_id"],)
            )
        if ride["assigned_chauffeur_id"]:
            chauffeur = self.db.query_one(
                "SELECT * FROM chauffeurs WHERE id = ?", (ride["assigned_chauffeur_id"],)
            )

        current = {
            "lat": vehicle["current_lat"] if vehicle else ride["pickup_lat"],
            "lng": vehicle["current_lng"] if vehicle else ride["pickup_lng"],
        }
        in_transit = ride["status"] in {"IN_TRANSIT", "COMPLETED"}
        disclosure = self.engine.obfuscate(
            pickup={"lat": ride["pickup_lat"], "lng": ride["pickup_lng"]},
            dropoff={"lat": ride["dropoff_lat"], "lng": ride["dropoff_lng"]},
            current=current,
            priority=ride["priority"],
            ride_in_transit=in_transit or ride["status"] == "ARRIVED",
            rider_name=ride["rider_name"],
        )
        nav = disclosure["nav"]

        item = {
            "id": ride["id"],
            "pickup_label": ride["pickup_label"],
            "pickup_lat": ride["pickup_lat"],
            "pickup_lng": ride["pickup_lng"],
            "pickup_h3": ride["pickup_h3"],
            "vehicle_class": ride["vehicle_class"],
            "priority": ride["priority"],
            "schedule_type": ride["schedule_type"],
            "scheduled_pickup_epoch_s": ride["scheduled_pickup_epoch_s"],
            "flight_number": ride["flight_number"],
            "passenger_count": ride["passenger_count"],
            "status": ride["status"],
            "quote": quote,
            "assigned_vehicle_id": ride["assigned_vehicle_id"],
            "assigned_chauffeur_id": ride["assigned_chauffeur_id"],
            "handoff_verified": bool(ride["handoff_verified"]),
            "created_at": ride["created_at"],
            "updated_at": ride["updated_at"],
            "completed_at": ride["completed_at"],
            "actual_miles": ride["actual_miles"],
            "deadhead_km": ride["deadhead_km"],
            "trip_km": ride["trip_km"],
            "economics": economics,
            "nav": nav,
            "vehicle": None
            if vehicle is None
            else {
                "id": vehicle["id"],
                "make": vehicle["make"],
                "model": vehicle["model"],
                "plate": vehicle["plate"],
                "color": vehicle["color"],
                "vehicle_class": vehicle["vehicle_class"],
                "current_lat": vehicle["current_lat"],
                "current_lng": vehicle["current_lng"],
                "availability": vehicle["availability"],
            },
            "chauffeur": None
            if chauffeur is None
            else {
                "id": chauffeur["id"],
                "name": chauffeur["name"],
                "rating": chauffeur["rating"],
                "status": chauffeur["status"],
            },
        }

        rider_view = audience == "rider"
        ops_view = audience == "ops"
        # Dispatchers need the itinerary to assign cars. Progressive disclosure
        # still applies to the chauffeur nav payload (`nav.destination_withheld`).
        pii_released = (not nav["rider_pii_withheld"]) or rider_view or ops_view

        if rider_view or pii_released:
            item["rider_name"] = ride["rider_name"]
            item["rider_phone"] = ride["rider_phone"]
            item["vip_notes"] = ride["vip_notes"]
        else:
            item["rider_name"] = disclosure["rider_label"]
            item["rider_phone"] = None
            item["vip_notes"] = None

        destination_visible = (
            rider_view
            or ops_view
            or (not nav["destination_withheld"])
            or ride["status"] in {"COMPLETED", "DISPUTED", "CANCELED"}
        )
        if destination_visible:
            item["dropoff_label"] = ride["dropoff_label"]
            item["dropoff_lat"] = ride["dropoff_lat"]
            item["dropoff_lng"] = ride["dropoff_lng"]
            item["dropoff_h3"] = ride["dropoff_h3"]
        else:
            item["dropoff_label"] = "Destination released on terminal approach"
            item["dropoff_lat"] = nav["coordinate"]["lat"]
            item["dropoff_lng"] = nav["coordinate"]["lng"]
            item["dropoff_h3"] = None

        if rider_view and ride["handoff_pin"] and ride["status"] in {
            "DISPATCHED",
            "CHAUFFEUR_EN_ROUTE",
            "ARRIVED",
        }:
            item["handoff_pin"] = ride["handoff_pin"]
        else:
            item["handoff_pin"] = None

        events = self.db.query(
            "SELECT event_type, payload_json, created_at FROM ride_events WHERE ride_id = ? ORDER BY id",
            (ride["id"],),
        )
        item["events"] = [
            {
                "event_type": ev["event_type"],
                "payload": loads(ev["payload_json"], {}),
                "created_at": ev["created_at"],
            }
            for ev in events
        ]
        telemetry = self.db.query(
            "SELECT lat, lng, speed_mph, heading, recorded_at FROM telemetry WHERE ride_id = ? ORDER BY id DESC LIMIT 40",
            (ride["id"],),
        )
        item["telemetry"] = list(reversed(telemetry))
        return item

    def get_ride(self, ride_id: str, audience: str = "ops") -> Dict[str, Any]:
        return self._public_ride(self._ride_row(ride_id), audience)

    def list_rides(self, audience: str = "ops") -> List[Dict[str, Any]]:
        rows = self.db.query("SELECT * FROM rides ORDER BY created_at DESC")
        return [self._public_ride(row, audience) for row in rows]

    def _fleet_units_for_match(self) -> List[Dict[str, Any]]:
        units = []
        chauffeurs = {c["id"]: c for c in self.list_chauffeurs()}
        for vehicle in self.db.query("SELECT * FROM vehicles"):
            chauffeur = chauffeurs.get(vehicle["assigned_chauffeur_id"])
            if chauffeur is None:
                continue
            units.append(
                {
                    "vehicle_id": vehicle["id"],
                    "chauffeur_id": chauffeur["id"],
                    "vehicle_class": vehicle["vehicle_class"],
                    "availability": vehicle["availability"],
                    "chauffeur_online": chauffeur["status"] == "ONLINE",
                    "commercial_auto": vehicle["commercial_auto_status"],
                    "hnoa_coverage": vehicle["hnoa_coverage_status"],
                    "inspection_expires_epoch_s": vehicle["inspection_expires_epoch_s"],
                    "current_location": {
                        "lat": vehicle["current_lat"],
                        "lng": vehicle["current_lng"],
                    },
                    "current_cell": {
                        "index_hex": vehicle["current_h3"],
                        "resolution": 8,
                    },
                    "lease": _lease_from_vehicle(vehicle),
                    "hourly_pay_usd": chauffeur["hourly_pay_usd"],
                    "per_mile_pay_usd": chauffeur["per_mile_pay_usd"],
                }
            )
        return units

    def _ride_requests_for_match(self) -> List[Dict[str, Any]]:
        rides = []
        for ride in self.db.query("SELECT * FROM rides WHERE status = 'REQUESTED'"):
            quote = loads(ride["quote_json"], {})
            rides.append(
                {
                    "ride_id": ride["id"],
                    "pickup_location": {"lat": ride["pickup_lat"], "lng": ride["pickup_lng"]},
                    "pickup_cell": {"index_hex": ride["pickup_h3"], "resolution": 8},
                    "dropoff_location": {
                        "lat": ride["dropoff_lat"],
                        "lng": ride["dropoff_lng"],
                    },
                    "dropoff_cell": {"index_hex": ride["dropoff_h3"], "resolution": 8},
                    "vehicle_class": ride["vehicle_class"],
                    "passenger_count": ride["passenger_count"],
                    "priority": ride["priority"],
                    "scheduled_pickup_epoch_s": ride["scheduled_pickup_epoch_s"],
                    "payout_usd": quote.get("total_usd") or 0.0,
                }
            )
        return rides

    def dispatch_match(self) -> Dict[str, Any]:
        vehicles = self._fleet_units_for_match()
        rides = self._ride_requests_for_match()
        result = self.loop.tick(vehicles, rides, _now())
        assigned = []
        for edge in result.get("matches", []):
            assigned.append(self._assign_match(edge))
        result["assigned_rides"] = assigned
        return result

    def dispatch_ride(self, ride_id: str) -> Dict[str, Any]:
        ride = self._ride_row(ride_id)
        if ride["status"] != "REQUESTED":
            raise ValueError("only REQUESTED rides can be dispatched")
        vehicles = self._fleet_units_for_match()
        rides = [r for r in self._ride_requests_for_match() if r["ride_id"] == ride_id]
        result = self.loop.tick(vehicles, rides, _now())
        if not result.get("matches"):
            raise ValueError("no feasible leased vehicle for this ride")
        self._assign_match(result["matches"][0])
        return self.get_ride(ride_id, audience="ops")

    def _assign_match(self, edge: Dict[str, Any]) -> Dict[str, Any]:
        ride = self._ride_row(edge["ride_id"])
        issued = self.engine.issue_handoff(
            ride["id"],
            edge["chauffeur_id"],
            ride["pickup_h3"],
            nonce=str(ride["created_at"]),
        )
        now = _now()
        self.db.update(
            "rides",
            "id",
            ride["id"],
            {
                "status": "DISPATCHED",
                "assigned_vehicle_id": edge["vehicle_id"],
                "assigned_chauffeur_id": edge["chauffeur_id"],
                "handoff_pin": issued["pin"],
                "handoff_commitment": issued["commitment"],
                "deadhead_km": edge["deadhead_km"],
                "trip_km": edge["trip_km"],
                "updated_at": now,
            },
        )
        self.db.update(
            "vehicles",
            "id",
            edge["vehicle_id"],
            {"availability": "ON_TRIP"},
        )
        self.db.update(
            "chauffeurs",
            "id",
            edge["chauffeur_id"],
            {"status": "ON_TRIP"},
        )
        corridor = self.loop.corridor_preview(
            ride["id"],
            edge["chauffeur_id"],
            {"lat": ride["pickup_lat"], "lng": ride["pickup_lng"]},
            {"lat": ride["dropoff_lat"], "lng": ride["dropoff_lng"]},
        )
        self._event(
            ride["id"],
            "DISPATCHED",
            {
                "vehicle_id": edge["vehicle_id"],
                "chauffeur_id": edge["chauffeur_id"],
                "welfare_score": edge["welfare_score"],
                "deadhead_km": edge["deadhead_km"],
                "corridor": corridor,
            },
        )
        return self.get_ride(ride["id"], audience="ops")

    def transition_ride(self, ride_id: str, to_state: str, pin: Optional[str] = None) -> Dict[str, Any]:
        ride = self._ride_row(ride_id)
        if not self.engine.can_transition(ride["status"], to_state):
            raise ValueError(f"illegal transition {ride['status']} -> {to_state}")

        if to_state == "IN_TRANSIT":
            if not pin:
                raise ValueError("handoff PIN is required to start the trip")
            valid = self.engine.verify_handoff(
                ride["id"],
                ride["assigned_chauffeur_id"],
                pin,
                ride["pickup_h3"],
                ride["handoff_commitment"],
            )
            if not valid:
                raise ValueError("handoff PIN verification failed")
            self.db.update("rides", "id", ride_id, {"handoff_verified": 1})

        now = _now()
        fields: Dict[str, Any] = {"status": to_state, "updated_at": now}

        if to_state == "CHAUFFEUR_EN_ROUTE":
            self._nudge_vehicle_toward(ride, target="pickup", ratio=0.35)
        elif to_state == "ARRIVED":
            self._set_vehicle_location(ride["assigned_vehicle_id"], ride["pickup_lat"], ride["pickup_lng"])
        elif to_state == "IN_TRANSIT":
            self._nudge_vehicle_toward(ride, target="dropoff", ratio=0.25)
        elif to_state == "COMPLETED":
            self._complete_ride(ride, fields)
        elif to_state in {"CANCELED", "DISPUTED"}:
            if ride["assigned_vehicle_id"] and to_state == "CANCELED":
                self._release_assignment(ride)

        if to_state != "COMPLETED":
            self.db.update("rides", "id", ride_id, fields)
        self._event(ride_id, to_state, {"from": ride["status"]})
        return self.get_ride(ride_id, audience="ops")

    def _release_assignment(self, ride: Dict[str, Any]) -> None:
        if ride["assigned_vehicle_id"]:
            self.db.update(
                "vehicles",
                "id",
                ride["assigned_vehicle_id"],
                {"availability": "AVAILABLE"},
            )
        if ride["assigned_chauffeur_id"]:
            self.db.update(
                "chauffeurs",
                "id",
                ride["assigned_chauffeur_id"],
                {"status": "ONLINE"},
            )

    def _set_vehicle_location(self, vehicle_id: str, lat: float, lng: float) -> None:
        cell = self.engine.cell(lat, lng)["index_hex"]
        vehicle = self.db.query_one("SELECT * FROM vehicles WHERE id = ?", (vehicle_id,))
        self.db.update(
            "vehicles",
            "id",
            vehicle_id,
            {"current_lat": lat, "current_lng": lng, "current_h3": cell},
        )
        if vehicle and vehicle["assigned_chauffeur_id"]:
            self.db.update(
                "chauffeurs",
                "id",
                vehicle["assigned_chauffeur_id"],
                {"current_lat": lat, "current_lng": lng, "current_h3": cell},
            )

    def _nudge_vehicle_toward(self, ride: Dict[str, Any], target: str, ratio: float) -> None:
        vehicle = self.db.query_one(
            "SELECT * FROM vehicles WHERE id = ?", (ride["assigned_vehicle_id"],)
        )
        if vehicle is None:
            return
        dest_lat = ride["pickup_lat"] if target == "pickup" else ride["dropoff_lat"]
        dest_lng = ride["pickup_lng"] if target == "pickup" else ride["dropoff_lng"]
        point = interpolate(
            vehicle["current_lat"], vehicle["current_lng"], dest_lat, dest_lng, ratio
        )
        self._set_vehicle_location(vehicle["id"], point["lat"], point["lng"])
        self.record_telemetry(
            ride["id"],
            vehicle["id"],
            point["lat"],
            point["lng"],
            speed_mph=28.0,
            heading=90.0,
        )

    def _complete_ride(self, ride: Dict[str, Any], fields: Dict[str, Any]) -> None:
        vehicle = self.db.query_one(
            "SELECT * FROM vehicles WHERE id = ?", (ride["assigned_vehicle_id"],)
        )
        chauffeur = self.db.query_one(
            "SELECT * FROM chauffeurs WHERE id = ?", (ride["assigned_chauffeur_id"],)
        )
        trip_km = float(ride["trip_km"] or 0.0)
        deadhead_km = float(ride["deadhead_km"] or 0.0)
        duration_s = max(600, _now() - int(ride["created_at"]))
        quote = loads(ride["quote_json"], {})
        economics = self.engine.economics(
            revenue_usd=quote.get("total_usd") or 0.0,
            trip_km=trip_km,
            deadhead_km=deadhead_km,
            duration_s=duration_s,
            lease=_lease_from_vehicle(vehicle),
            hourly_pay_usd=chauffeur["hourly_pay_usd"],
            per_mile_pay_usd=chauffeur["per_mile_pay_usd"],
            priority=ride["priority"],
        )
        billed = float(economics["billed_miles"])
        self.db.update(
            "vehicles",
            "id",
            vehicle["id"],
            {
                "availability": "AVAILABLE",
                "miles_used_this_month": vehicle["miles_used_this_month"] + billed,
                "odometer_miles": vehicle["odometer_miles"] + billed,
                "current_lat": ride["dropoff_lat"],
                "current_lng": ride["dropoff_lng"],
                "current_h3": ride["dropoff_h3"],
            },
        )
        self.db.update(
            "chauffeurs",
            "id",
            chauffeur["id"],
            {
                "status": "ONLINE",
                "current_lat": ride["dropoff_lat"],
                "current_lng": ride["dropoff_lng"],
                "current_h3": ride["dropoff_h3"],
            },
        )
        fields.update(
            {
                "completed_at": _now(),
                "actual_miles": billed,
                "economics_json": dumps(economics),
            }
        )
        self.db.update("rides", "id", ride["id"], fields)
        self.record_telemetry(
            ride["id"],
            vehicle["id"],
            ride["dropoff_lat"],
            ride["dropoff_lng"],
            speed_mph=0.0,
            heading=0.0,
        )

    def record_telemetry(
        self,
        ride_id: Optional[str],
        vehicle_id: str,
        lat: float,
        lng: float,
        speed_mph: float,
        heading: float,
    ) -> Dict[str, Any]:
        cell = self.engine.cell(lat, lng)["index_hex"]
        self._set_vehicle_location(vehicle_id, lat, lng)
        row = {
            "ride_id": ride_id,
            "vehicle_id": vehicle_id,
            "lat": lat,
            "lng": lng,
            "h3": cell,
            "speed_mph": speed_mph,
            "heading": heading,
            "recorded_at": _now(),
        }
        self.db.insert("telemetry", row)
        return row

    def progress_active_rides(self) -> Dict[str, Any]:
        """Advance live telemetry for active rides and refresh nav disclosure."""
        updated = []
        for ride in self.db.query(
            "SELECT * FROM rides WHERE status IN ('DISPATCHED','CHAUFFEUR_EN_ROUTE','ARRIVED','IN_TRANSIT')"
        ):
            vehicle = self.db.query_one(
                "SELECT * FROM vehicles WHERE id = ?", (ride["assigned_vehicle_id"],)
            )
            if vehicle is None:
                continue
            if ride["status"] in {"DISPATCHED", "CHAUFFEUR_EN_ROUTE"}:
                target_lat, target_lng = ride["pickup_lat"], ride["pickup_lng"]
            elif ride["status"] == "IN_TRANSIT":
                target_lat, target_lng = ride["dropoff_lat"], ride["dropoff_lng"]
            else:
                target_lat, target_lng = ride["pickup_lat"], ride["pickup_lng"]
            point = interpolate(
                vehicle["current_lat"],
                vehicle["current_lng"],
                target_lat,
                target_lng,
                0.28,
            )
            self.record_telemetry(
                ride["id"],
                vehicle["id"],
                point["lat"],
                point["lng"],
                speed_mph=31.0,
                heading=100.0,
            )
            updated.append(ride["id"])
        return {"updated_ride_ids": updated, "count": len(updated)}

    def dashboard(self) -> Dict[str, Any]:
        vehicles = self.list_vehicles()
        rides = self.db.query("SELECT * FROM rides")
        chauffeurs = self.list_chauffeurs()
        completed = [r for r in rides if r["status"] == "COMPLETED" and r["economics_json"]]
        margins = [loads(r["economics_json"]) for r in completed]
        revenue = sum(m["revenue_usd"] for m in margins)
        margin = sum(m["gross_margin_usd"] for m in margins)
        monthly_obligation = sum(v["monthly_lease_usd"] for v in vehicles)
        alerts = [
            {
                "vehicle_id": v["id"],
                "plate": v["plate"],
                "alert_level": v["lease_status"]["alert_level"],
                "utilization_pct": v["lease_status"]["utilization_pct"],
                "remaining_miles": v["lease_status"]["remaining_miles"],
            }
            for v in vehicles
            if v["lease_status"]["alert_level"] != "OK"
        ]
        return {
            "market": "New Orleans",
            "fleet_size": len(vehicles),
            "available_vehicles": sum(1 for v in vehicles if v["availability"] == "AVAILABLE"),
            "online_chauffeurs": sum(1 for c in chauffeurs if c["status"] == "ONLINE"),
            "open_requests": sum(1 for r in rides if r["status"] == "REQUESTED"),
            "active_rides": sum(1 for r in rides if r["status"] in ACTIVE_RIDE_STATES),
            "completed_rides": sum(1 for r in rides if r["status"] == "COMPLETED"),
            "monthly_lease_obligation_usd": round(monthly_obligation, 2),
            "completed_revenue_usd": round(revenue, 2),
            "completed_margin_usd": round(margin, 2),
            "completed_margin_pct": round((margin / revenue) * 100.0, 2) if revenue else 0.0,
            "mileage_alerts": alerts,
            "loop_metrics": {
                "tick_count": self.loop.metrics.tick_count,
                "last_tick_duration_ms": self.loop.metrics.last_tick_duration_ms,
                "last_match_count": self.loop.metrics.last_match_count,
            },
        }

    def map_state(self) -> Dict[str, Any]:
        vehicles = []
        for vehicle in self.list_vehicles():
            vehicles.append(
                {
                    "id": vehicle["id"],
                    "label": f"{vehicle['make']} {vehicle['model']}",
                    "plate": vehicle["plate"],
                    "lat": vehicle["current_lat"],
                    "lng": vehicle["current_lng"],
                    "availability": vehicle["availability"],
                    "vehicle_class": vehicle["vehicle_class"],
                    "chauffeur": None
                    if not vehicle.get("chauffeur")
                    else vehicle["chauffeur"]["name"],
                    "alert_level": vehicle["lease_status"]["alert_level"],
                }
            )
        rides = []
        for ride in self.list_rides(audience="ops"):
            if ride["status"] in ACTIVE_RIDE_STATES or ride["status"] == "REQUESTED":
                rides.append(
                    {
                        "id": ride["id"],
                        "status": ride["status"],
                        "priority": ride["priority"],
                        "pickup_lat": ride["pickup_lat"],
                        "pickup_lng": ride["pickup_lng"],
                        "dropoff_lat": ride["dropoff_lat"],
                        "dropoff_lng": ride["dropoff_lng"],
                        "rider_name": ride["rider_name"],
                    }
                )
        return {"vehicles": vehicles, "rides": rides, "places": self.places()}
