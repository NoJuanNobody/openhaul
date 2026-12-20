"""Named New Orleans service points and haversine helpers for the chauffeur UI."""

from __future__ import annotations

import math
from typing import Dict, List

# Curated pickup/dropoff points so booking works without a third-party geocoder.
PLACES: List[Dict[str, object]] = [
    {"id": "msy", "label": "Louis Armstrong New Orleans International (MSY)", "lat": 29.9934, "lng": -90.2580},
    {"id": "jackson", "label": "Jackson Square, French Quarter", "lat": 29.9574, "lng": -90.0629},
    {"id": "monteleone", "label": "Hotel Monteleone, French Quarter", "lat": 29.9550, "lng": -90.0674},
    {"id": "canal", "label": "Canal Street CBD", "lat": 29.9511, "lng": -90.0715},
    {"id": "convention", "label": "Ernest N. Morial Convention Center", "lat": 29.9396, "lng": -90.0636},
    {"id": "superdome", "label": "Caesars Superdome", "lat": 29.9511, "lng": -90.0812},
    {"id": "garden", "label": "Garden District, Prytania Street", "lat": 29.9280, "lng": -90.0840},
    {"id": "warehouse", "label": "Warehouse District, Julia Street", "lat": 29.9440, "lng": -90.0680},
    {"id": "audubon", "label": "Audubon Park", "lat": 29.9270, "lng": -90.1270},
    {"id": "magazine", "label": "Magazine Street, Uptown", "lat": 29.9220, "lng": -90.1050},
    {"id": "lakeview", "label": "Lakeview, Harrison Avenue", "lat": 30.0100, "lng": -90.1100},
    {"id": "metairie", "label": "Metairie, Causeway Boulevard", "lat": 29.9841, "lng": -90.1528},
    {"id": "fq_hotel", "label": "Royal Sonesta, Bourbon Street", "lat": 29.9563, "lng": -90.0686},
    {"id": "nola_east", "label": "New Orleans East, Read Boulevard", "lat": 30.0270, "lng": -89.9630},
]


def place_by_id(place_id: str) -> Dict[str, object]:
    for place in PLACES:
        if place["id"] == place_id:
            return place
    raise KeyError(place_id)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2.0) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return radius * c


def interpolate(
    lat1: float, lng1: float, lat2: float, lng2: float, ratio: float
) -> Dict[str, float]:
    ratio = min(1.0, max(0.0, ratio))
    return {
        "lat": lat1 + (lat2 - lat1) * ratio,
        "lng": lng1 + (lng2 - lng1) * ratio,
    }
