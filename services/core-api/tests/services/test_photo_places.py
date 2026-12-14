"""Tests for the offline town lookup used to name where a photo was taken."""

import math

import pytest

from app.services.photos import places
from app.services.photos.places import (
    NEAR_KM,
    REGION_KM,
    Town,
    _distance_km,
    _nearest_town,
    nearest_place,
)


def test_table_ships_with_attribution_header() -> None:
    import gzip

    with gzip.open(places.TABLE_PATH, "rt", encoding="utf-8") as handle:
        header = [handle.readline() for _ in range(3)]
    assert "GeoNames" in header[0]
    assert "CC BY 4.0" in header[1]
    assert header[2].startswith("# downloaded: ")
    assert len(places.load_table().towns) > 30000


def test_point_in_dayton_names_the_town() -> None:
    assert nearest_place(39.7589, -84.1916) == "near Dayton, Ohio, United States"


def test_point_at_sea_has_no_place() -> None:
    assert nearest_place(0.0, -30.0) is None


def test_point_about_100_km_from_any_town_names_region_and_country() -> None:
    # 100 km south of Alice Springs; nothing else is near in the outback.
    found = _nearest_town(-24.60, 133.88)
    assert found is not None
    assert NEAR_KM < found[1] <= REGION_KM
    assert nearest_place(-24.60, 133.88) == "Northern Territory, Australia"


def test_point_near_a_border_uses_the_nearest_town_not_the_nearest_country() -> None:
    # Just north of the US/Mexico border, closer to Tijuana than to San Diego.
    assert nearest_place(32.5428, -117.0300) == "near Tijuana, Baja California, Mexico"


def test_longitude_wraps_across_the_antimeridian() -> None:
    assert _distance_km(0.0, 179.9, 0.0, -179.9) == pytest.approx(22.2, abs=0.2)
    # Anadyr lies at 177.5 E; a point at 179.9 W is about 120 km east of it.
    assert nearest_place(64.73, -179.9) == "Chukotka, Russia"


@pytest.mark.parametrize(
    ("lat", "lon"),
    [
        (math.nan, 0.0),
        (0.0, math.inf),
        (91.0, 0.0),
        (-90.5, 0.0),
        (0.0, 180.5),
    ],
)
def test_invalid_positions_return_none(lat: float, lon: float) -> None:
    assert nearest_place(lat, lon) is None


def test_distance_bands_and_missing_region(monkeypatch: pytest.MonkeyPatch) -> None:
    town = Town("Testville", "Testshire", "Testland", 10.0, 20.0)
    bare = Town("Barecity", "", "Bareland", 50.0, 20.0)
    table = places._Table(towns=(town, bare), lats=(town.lat, bare.lat))
    monkeypatch.setattr(places, "load_table", lambda: table)

    def north_of(base: Town, km: float) -> float:
        return base.lat + km / places.KM_PER_DEGREE_LAT

    assert nearest_place(north_of(town, 49.0), 20.0) == (
        "near Testville, Testshire, Testland"
    )
    assert nearest_place(north_of(town, 51.0), 20.0) == "Testshire, Testland"
    assert nearest_place(north_of(town, 149.0), 20.0) == "Testshire, Testland"
    assert nearest_place(north_of(town, 151.0), 20.0) is None
    assert nearest_place(bare.lat, bare.lon) == "near Barecity, Bareland"
    assert nearest_place(north_of(bare, 100.0), 20.0) == "Bareland"


def test_load_table_is_cached() -> None:
    assert places.load_table() is places.load_table()
