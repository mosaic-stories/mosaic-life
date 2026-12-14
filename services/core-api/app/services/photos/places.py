"""Offline town lookup for photo positions.

The table is built from GeoNames ``cities15000`` (CC BY 4.0, see
``scripts/build_geonames_table.py``) and ships in ``app/data/geonames/``. A
position is turned into a town-level place name in plain Python; no outside
service is called, and the coordinates are neither logged nor returned.
"""

import gzip
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

NEAR_KM = 50.0
REGION_KM = 150.0

EARTH_RADIUS_KM = 6371.0088
KM_PER_DEGREE_LAT = math.pi * EARTH_RADIUS_KM / 180.0

TABLE_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "geonames" / "towns.tsv.gz"
)


@dataclass(frozen=True, slots=True)
class Town:
    name: str
    region: str
    country: str
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class _Table:
    towns: tuple[Town, ...]  # sorted by latitude
    lats: tuple[float, ...]


def _parse(path: Path) -> _Table:
    towns: list[Town] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 5 or parts[0] == "name":
                continue
            towns.append(
                Town(parts[0], parts[1], parts[2], float(parts[3]), float(parts[4]))
            )
    towns.sort(key=lambda t: t.lat)
    return _Table(tuple(towns), tuple(t.lat for t in towns))


@lru_cache(maxsize=1)
def load_table() -> _Table:
    """Load the town table once per process."""
    return _parse(TABLE_PATH)


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in kilometres."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _nearest_town(lat: float, lon: float) -> tuple[Town, float] | None:
    """The nearest town within REGION_KM, or None."""
    table = load_table()
    window = REGION_KM / KM_PER_DEGREE_LAT
    lo = bisect_left(table.lats, lat - window)
    hi = bisect_right(table.lats, lat + window)
    best: Town | None = None
    best_km = math.inf
    for town in table.towns[lo:hi]:
        km = _distance_km(lat, lon, town.lat, town.lon)
        if km < best_km:
            best, best_km = town, km
    if best is None or best_km > REGION_KM:
        return None
    return best, best_km


def _join(*parts: str) -> str:
    return ", ".join(p for p in parts if p)


def nearest_place(lat: float, lon: float) -> str | None:
    """Name the place for a position, or None when no town is close enough.

    Up to 50 km from a town: "near {town}, {region}, {country}". From 50 to
    150 km: "{region}, {country}" of the nearest town. Further: None.
    """
    if not (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
    ):
        return None
    found = _nearest_town(lat, lon)
    if found is None:
        return None
    town, km = found
    if km <= NEAR_KM:
        return "near " + _join(town.name, town.region, town.country)
    return _join(town.region, town.country)
