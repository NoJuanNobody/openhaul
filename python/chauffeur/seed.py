"""Deterministic demo fleet, chauffeurs, and sample rides for local runs."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from .db import Database, dumps
from .engine import ChauffeurEngine
from .geo import haversine_km, place_by_id

NOW_FALLBACK = 1_798_000_000  # used only if the clock is unavailable


def _now() -> int:
    return int(time.time())


def _cell(engine: ChauffeurEngine, lat: float, lng: float) -> str:
    return str(engine.cell(lat, lng)["index_hex"])


def seed_if_empty(db: Database, engine: ChauffeurEngine) -> bool:
    """Insert demo data when the chauffeurs table is empty. Returns True if seeded."""
    if db.count("chauffeurs") > 0:
        return False
    seed(db, engine)
    return True


def seed(db: Database, engine: ChauffeurEngine) -> None:
    now = _now()
    inspection_ok = now + 180 * 24 * 3600
    inspection_soon = now + 12 * 24 * 3600

    chauffeurs: List[Dict[str, Any]] = [
        {
            "id": "ch_voss",
            "name": "Amelia Voss",
            "phone": "504-555-0142",
            "license_number": "LA-CH-44182",
            "status": "ONLINE",
            "rating": 4.97,
            "lat": 29.9511,
            "lng": -90.0715,
            "hourly": 34.0,
            "mile": 0.58,
        },
        {
            "id": "ch_ellison",
            "name": "Marcus Ellison",
            "phone": "504-555-0198",
            "license_number": "LA-CH-33810",
            "status": "ONLINE",
            "rating": 4.93,
            "lat": 29.9440,
            "lng": -90.0680,
            "hourly": 33.0,
            "mile": 0.55,
        },
        {
            "id": "ch_raman",
            "name": "Priya Raman",
            "phone": "504-555-0117",
            "license_number": "LA-CH-55201",
            "status": "ON_TRIP",
            "rating": 4.99,
            "lat": 29.9700,
            "lng": -90.1600,
            "hourly": 36.0,
            "mile": 0.62,
        },
        {
            "id": "ch_briggs",
            "name": "Jonah Briggs",
            "phone": "504-555-0164",
            "license_number": "LA-CH-22974",
            "status": "ONLINE",
            "rating": 4.88,
            "lat": 29.9841,
            "lng": -90.1528,
            "hourly": 32.0,
            "mile": 0.54,
        },
        {
            "id": "ch_cho",
            "name": "Elena Cho",
            "phone": "504-555-0133",
            "license_number": "LA-CH-61045",
            "status": "ONLINE",
            "rating": 4.95,
            "lat": 29.9280,
            "lng": -90.0840,
            "hourly": 38.0,
            "mile": 0.70,
        },
        {
            "id": "ch_okonkwo",
            "name": "David Okonkwo",
            "phone": "504-555-0181",
            "license_number": "LA-CH-18733",
            "status": "OFFLINE",
            "rating": 4.90,
            "lat": 29.9396,
            "lng": -90.0636,
            "hourly": 33.5,
            "mile": 0.56,
        },
    ]

    for ch in chauffeurs:
        db.insert(
            "chauffeurs",
            {
                "id": ch["id"],
                "name": ch["name"],
                "phone": ch["phone"],
                "license_number": ch["license_number"],
                "status": ch["status"],
                "rating": ch["rating"],
                "current_lat": ch["lat"],
                "current_lng": ch["lng"],
                "current_h3": _cell(engine, ch["lat"], ch["lng"]),
                "hourly_pay_usd": ch["hourly"],
                "per_mile_pay_usd": ch["mile"],
            },
        )

    vehicles: List[Dict[str, Any]] = [
        {
            "id": "veh_s580",
            "vin": "W1K6G7GB5PA123401",
            "plate": "LA CHAUF 18",
            "make": "Mercedes-Benz",
            "model": "S 580",
            "year": 2024,
            "color": "Obsidian Black",
            "vehicle_class": "EXECUTIVE_SEDAN",
            "lease_provider": "Meridian Fleet Lease",
            "monthly_lease_usd": 2450.0,
            "monthly_mileage_cap": 2000.0,
            "overage_per_mile_usd": 0.42,
            "miles_used_this_month": 864.0,
            "odometer_miles": 14220.0,
            "availability": "AVAILABLE",
            "maintenance_status": "CURRENT",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_ok,
            "assigned_chauffeur_id": "ch_voss",
            "lat": 29.9511,
            "lng": -90.0715,
            "lease_start": "2026-03-01",
            "lease_end": "2029-02-28",
            "notes": "Flagship executive sedan, rear executive seating.",
        },
        {
            "id": "veh_bmw760",
            "vin": "WBA33EJ09RCR88210",
            "plate": "LA CHAUF 22",
            "make": "BMW",
            "model": "760i xDrive",
            "year": 2023,
            "color": "Black Sapphire",
            "vehicle_class": "EXECUTIVE_SEDAN",
            "lease_provider": "Crescent Commercial Lease",
            "monthly_lease_usd": 2280.0,
            "monthly_mileage_cap": 1800.0,
            "overage_per_mile_usd": 0.48,
            "miles_used_this_month": 1512.0,
            "odometer_miles": 22104.0,
            "availability": "AVAILABLE",
            "maintenance_status": "CURRENT",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_soon,
            "assigned_chauffeur_id": "ch_ellison",
            "lat": 29.9440,
            "lng": -90.0680,
            "lease_start": "2025-11-15",
            "lease_end": "2028-11-14",
            "notes": "Mileage watch: 84% of monthly cap consumed.",
        },
        {
            "id": "veh_escalade",
            "vin": "1GYS4KKL8RR204419",
            "plate": "LA CHAUF 31",
            "make": "Cadillac",
            "model": "Escalade ESV",
            "year": 2024,
            "color": "Black Raven",
            "vehicle_class": "LUXURY_SUV",
            "lease_provider": "Meridian Fleet Lease",
            "monthly_lease_usd": 2890.0,
            "monthly_mileage_cap": 2200.0,
            "overage_per_mile_usd": 0.50,
            "miles_used_this_month": 990.0,
            "odometer_miles": 11880.0,
            "availability": "ON_TRIP",
            "maintenance_status": "CURRENT",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_ok,
            "assigned_chauffeur_id": "ch_raman",
            "lat": 29.9700,
            "lng": -90.1600,
            "lease_start": "2026-01-10",
            "lease_end": "2029-01-09",
            "notes": "Assigned to live airport transfer.",
        },
        {
            "id": "veh_navigator",
            "vin": "5LMJJ3LG4PEL77302",
            "plate": "LA CHAUF 07",
            "make": "Lincoln",
            "model": "Navigator L",
            "year": 2023,
            "color": "Infinite Black",
            "vehicle_class": "LUXURY_SUV",
            "lease_provider": "Gulf Coast Fleet Partners",
            "monthly_lease_usd": 2760.0,
            "monthly_mileage_cap": 2100.0,
            "overage_per_mile_usd": 0.47,
            "miles_used_this_month": 2016.0,
            "odometer_miles": 30440.0,
            "availability": "AVAILABLE",
            "maintenance_status": "CURRENT",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_ok,
            "assigned_chauffeur_id": "ch_briggs",
            "lat": 29.9841,
            "lng": -90.1528,
            "lease_start": "2025-08-01",
            "lease_end": "2028-07-31",
            "notes": "Critical mileage-cap alert: 96% of monthly allowance used.",
        },
        {
            "id": "veh_sprinter",
            "vin": "W1Z4NFVY5RP551902",
            "plate": "LA CHAUF 44",
            "make": "Mercedes-Benz",
            "model": "Sprinter 3500 VIP",
            "year": 2024,
            "color": "Jet Black",
            "vehicle_class": "SPRINTER_VIP_VAN",
            "lease_provider": "Meridian Fleet Lease",
            "monthly_lease_usd": 3650.0,
            "monthly_mileage_cap": 2500.0,
            "overage_per_mile_usd": 0.55,
            "miles_used_this_month": 720.0,
            "odometer_miles": 8640.0,
            "availability": "AVAILABLE",
            "maintenance_status": "CURRENT",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_ok,
            "assigned_chauffeur_id": "ch_cho",
            "lat": 29.9280,
            "lng": -90.0840,
            "lease_start": "2026-04-01",
            "lease_end": "2029-03-31",
            "notes": "Conference seating for 10, privacy partition, VIP security kit.",
        },
        {
            "id": "veh_a8",
            "vin": "WAUL2BF27NN018822",
            "plate": "LA CHAUF 12",
            "make": "Audi",
            "model": "A8 L",
            "year": 2022,
            "color": "Mythos Black",
            "vehicle_class": "EXECUTIVE_SEDAN",
            "lease_provider": "Crescent Commercial Lease",
            "monthly_lease_usd": 2190.0,
            "monthly_mileage_cap": 1800.0,
            "overage_per_mile_usd": 0.44,
            "miles_used_this_month": 410.0,
            "odometer_miles": 27650.0,
            "availability": "MAINTENANCE",
            "maintenance_status": "IN_SHOP",
            "commercial_auto_status": "ACTIVE",
            "hnoa_coverage_status": "ACTIVE",
            "inspection_expires_epoch_s": inspection_ok,
            "assigned_chauffeur_id": "ch_okonkwo",
            "lat": 29.9396,
            "lng": -90.0636,
            "lease_start": "2025-06-01",
            "lease_end": "2028-05-31",
            "notes": "Brake service at Convention Center fleet bay.",
        },
    ]

    for veh in vehicles:
        db.insert(
            "vehicles",
            {
                "id": veh["id"],
                "vin": veh["vin"],
                "plate": veh["plate"],
                "make": veh["make"],
                "model": veh["model"],
                "year": veh["year"],
                "color": veh["color"],
                "vehicle_class": veh["vehicle_class"],
                "lease_provider": veh["lease_provider"],
                "monthly_lease_usd": veh["monthly_lease_usd"],
                "monthly_mileage_cap": veh["monthly_mileage_cap"],
                "overage_per_mile_usd": veh["overage_per_mile_usd"],
                "miles_used_this_month": veh["miles_used_this_month"],
                "odometer_miles": veh["odometer_miles"],
                "availability": veh["availability"],
                "maintenance_status": veh["maintenance_status"],
                "commercial_auto_status": veh["commercial_auto_status"],
                "hnoa_coverage_status": veh["hnoa_coverage_status"],
                "inspection_expires_epoch_s": veh["inspection_expires_epoch_s"],
                "assigned_chauffeur_id": veh["assigned_chauffeur_id"],
                "current_lat": veh["lat"],
                "current_lng": veh["lng"],
                "current_h3": _cell(engine, veh["lat"], veh["lng"]),
                "lease_start": veh["lease_start"],
                "lease_end": veh["lease_end"],
                "notes": veh["notes"],
            },
        )

    _seed_rides(db, engine, now)
    db.set_meta("seeded_at", str(now))
    db.set_meta("market", "New Orleans")


def _quote_for(
    engine: ChauffeurEngine,
    vehicle_class: str,
    priority: str,
    pickup: Dict[str, Any],
    dropoff: Dict[str, Any],
    scheduled: bool,
    passengers: int,
) -> Dict[str, Any]:
    trip_km = haversine_km(
        float(pickup["lat"]),
        float(pickup["lng"]),
        float(dropoff["lat"]),
        float(dropoff["lng"]),
    )
    return engine.quote(vehicle_class, priority, trip_km, scheduled, passengers)


def _seed_rides(db: Database, engine: ChauffeurEngine, now: int) -> None:
    canal = place_by_id("canal")
    msy = place_by_id("msy")
    jackson = place_by_id("jackson")
    garden = place_by_id("garden")
    monteleone = place_by_id("monteleone")
    convention = place_by_id("convention")

    samples = [
        {
            "id": "ride_live_airport",
            "rider_name": "Helena Ward",
            "rider_phone": "504-555-2201",
            "pickup": msy,
            "dropoff": jackson,
            "vehicle_class": "LUXURY_SUV",
            "priority": "AIRPORT_FLIGHT_TRACKED",
            "schedule_type": "ON_DEMAND",
            "scheduled": None,
            "flight_number": "DL 1482",
            "vip_notes": "Meet at MSY arrivals, Delta carousel 4. Two garment bags.",
            "passenger_count": 3,
            "status": "IN_TRANSIT",
            "vehicle_id": "veh_escalade",
            "chauffeur_id": "ch_raman",
            "created_at": now - 2400,
            "handoff_verified": 1,
        },
        {
            "id": "ride_requested_exec",
            "rider_name": "Julian Hart",
            "rider_phone": "504-555-2288",
            "pickup": canal,
            "dropoff": garden,
            "vehicle_class": "EXECUTIVE_SEDAN",
            "priority": "EXECUTIVE",
            "schedule_type": "ON_DEMAND",
            "scheduled": None,
            "flight_number": None,
            "vip_notes": "Quiet cabin, still water.",
            "passenger_count": 1,
            "status": "REQUESTED",
            "vehicle_id": None,
            "chauffeur_id": None,
            "created_at": now - 180,
            "handoff_verified": 0,
        },
        {
            "id": "ride_vip_hold",
            "rider_name": "Sable Quinn",
            "rider_phone": "504-555-2304",
            "pickup": monteleone,
            "dropoff": convention,
            "vehicle_class": "SPRINTER_VIP_VAN",
            "priority": "VIP_SECURITY",
            "schedule_type": "SCHEDULED",
            "scheduled": now + 5400,
            "flight_number": None,
            "vip_notes": "Close-protection detail. Withhold dropoff until terminal approach.",
            "passenger_count": 6,
            "status": "REQUESTED",
            "vehicle_id": None,
            "chauffeur_id": None,
            "created_at": now - 90,
            "handoff_verified": 0,
        },
        {
            "id": "ride_completed_dinner",
            "rider_name": "Owen Barrett",
            "rider_phone": "504-555-2410",
            "pickup": garden,
            "dropoff": jackson,
            "vehicle_class": "EXECUTIVE_SEDAN",
            "priority": "STANDARD",
            "schedule_type": "SCHEDULED",
            "scheduled": now - 14400,
            "flight_number": None,
            "vip_notes": "",
            "passenger_count": 2,
            "status": "COMPLETED",
            "vehicle_id": "veh_s580",
            "chauffeur_id": "ch_voss",
            "created_at": now - 18000,
            "handoff_verified": 1,
        },
    ]

    for sample in samples:
        pickup = sample["pickup"]
        dropoff = sample["dropoff"]
        quote = _quote_for(
            engine,
            sample["vehicle_class"],
            sample["priority"],
            pickup,
            dropoff,
            sample["schedule_type"] == "SCHEDULED",
            sample["passenger_count"],
        )
        trip_km = haversine_km(
            float(pickup["lat"]),
            float(pickup["lng"]),
            float(dropoff["lat"]),
            float(dropoff["lng"]),
        )
        pickup_h3 = _cell(engine, float(pickup["lat"]), float(pickup["lng"]))
        dropoff_h3 = _cell(engine, float(dropoff["lat"]), float(dropoff["lng"]))
        pin = None
        commitment = None
        economics = None
        actual_miles = None
        completed_at = None
        deadhead_km = None
        if sample["vehicle_id"] and sample["chauffeur_id"]:
            issued = engine.issue_handoff(
                sample["id"], sample["chauffeur_id"], pickup_h3, "seed"
            )
            pin = issued["pin"]
            commitment = issued["commitment"]
        if sample["status"] == "COMPLETED":
            vehicle = db.query_one("SELECT * FROM vehicles WHERE id = ?", (sample["vehicle_id"],))
            chauffeur = db.query_one(
                "SELECT * FROM chauffeurs WHERE id = ?", (sample["chauffeur_id"],)
            )
            deadhead_km = 1.8
            duration_s = int((trip_km / 32.0) * 3600) + 420
            economics = engine.economics(
                revenue_usd=quote["total_usd"],
                trip_km=trip_km,
                deadhead_km=deadhead_km,
                duration_s=duration_s,
                lease={
                    "lease_provider": vehicle["lease_provider"],
                    "monthly_cost_usd": vehicle["monthly_lease_usd"],
                    "monthly_mileage_cap": vehicle["monthly_mileage_cap"],
                    "overage_per_mile_usd": vehicle["overage_per_mile_usd"],
                    "miles_used_this_month": vehicle["miles_used_this_month"],
                    "odometer_miles": vehicle["odometer_miles"],
                },
                hourly_pay_usd=chauffeur["hourly_pay_usd"],
                per_mile_pay_usd=chauffeur["per_mile_pay_usd"],
                priority=sample["priority"],
            )
            actual_miles = economics["billed_miles"]
            completed_at = now - 12000

        db.insert(
            "rides",
            {
                "id": sample["id"],
                "rider_name": sample["rider_name"],
                "rider_phone": sample["rider_phone"],
                "pickup_label": pickup["label"],
                "dropoff_label": dropoff["label"],
                "pickup_lat": pickup["lat"],
                "pickup_lng": pickup["lng"],
                "pickup_h3": pickup_h3,
                "dropoff_lat": dropoff["lat"],
                "dropoff_lng": dropoff["lng"],
                "dropoff_h3": dropoff_h3,
                "vehicle_class": sample["vehicle_class"],
                "priority": sample["priority"],
                "schedule_type": sample["schedule_type"],
                "scheduled_pickup_epoch_s": sample["scheduled"],
                "flight_number": sample["flight_number"],
                "vip_notes": sample["vip_notes"],
                "passenger_count": sample["passenger_count"],
                "status": sample["status"],
                "quote_json": dumps(quote),
                "assigned_vehicle_id": sample["vehicle_id"],
                "assigned_chauffeur_id": sample["chauffeur_id"],
                "handoff_pin": pin,
                "handoff_commitment": commitment,
                "handoff_verified": sample["handoff_verified"],
                "created_at": sample["created_at"],
                "updated_at": now,
                "completed_at": completed_at,
                "actual_miles": actual_miles,
                "deadhead_km": deadhead_km,
                "trip_km": trip_km,
                "economics_json": dumps(economics) if economics else None,
                "nav_json": None,
            },
        )
        db.insert(
            "ride_events",
            {
                "ride_id": sample["id"],
                "event_type": "SEEDED",
                "payload_json": dumps({"status": sample["status"]}),
                "created_at": sample["created_at"],
            },
        )

    live = db.query_one("SELECT * FROM rides WHERE id = ?", ("ride_live_airport",))
    db.insert(
        "telemetry",
        {
            "ride_id": "ride_live_airport",
            "vehicle_id": "veh_escalade",
            "lat": live["pickup_lat"] * 0.35 + live["dropoff_lat"] * 0.65,
            "lng": live["pickup_lng"] * 0.35 + live["dropoff_lng"] * 0.65,
            "h3": _cell(
                engine,
                live["pickup_lat"] * 0.35 + live["dropoff_lat"] * 0.65,
                live["pickup_lng"] * 0.35 + live["dropoff_lng"] * 0.65,
            ),
            "speed_mph": 38.0,
            "heading": 112.0,
            "recorded_at": now - 30,
        },
    )
