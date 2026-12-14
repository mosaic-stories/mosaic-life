"""Tests for reading the date and position a photo file carries."""

import io
from collections.abc import Callable
from datetime import date

import pytest

from app.services.photos.errors import MalformedPhotoError, UnhandledLayoutError
from app.services.photos.metadata import read_details, xmp_has_location
from tests.services import photo_fixtures as pf
from tests.services.photo_fixtures import ASCII, RATIONAL, build_exif, picture

JULY_14 = date(2018, 7, 14)


def _jpeg_with(exif: bytes) -> bytes:
    out = io.BytesIO()
    picture().save(out, format="JPEG", exif=exif)
    return out.getvalue()


def test_iphone_jpeg_date_and_position() -> None:
    details = read_details(pf.iphone_jpeg().data)

    assert details.format == "jpeg"
    assert details.taken_on == JULY_14
    assert details.had_gps is True
    assert details.latitude == pytest.approx(pf.DAYTON[0], abs=1e-5)
    assert details.longitude == pytest.approx(pf.DAYTON[1], abs=1e-5)


def test_android_jpeg_southern_and_eastern_hemispheres() -> None:
    details = read_details(pf.android_jpeg().data)

    assert details.taken_on == JULY_14
    assert details.latitude == pytest.approx(pf.SYDNEY[0], abs=1e-5)
    assert details.longitude == pytest.approx(pf.SYDNEY[1], abs=1e-5)


@pytest.mark.parametrize(
    ("fixture", "fmt"),
    [(pf.png_with_exif, "png"), (pf.webp_with_exif, "webp")],
)
def test_png_and_webp_exif(fixture: Callable[[], pf.Fixture], fmt: str) -> None:
    details = read_details(fixture().data)

    assert details.format == fmt
    assert details.taken_on == JULY_14
    assert details.latitude is not None and details.longitude is not None


def test_xmp_only_position() -> None:
    details = read_details(pf.xmp_only_jpeg().data)

    assert details.had_gps is True
    assert details.taken_on is None
    assert details.latitude == pytest.approx(39.758375, abs=1e-5)
    assert details.longitude == pytest.approx(-84.191667, abs=1e-5)


@pytest.mark.parametrize("fixture", pf.clean_fixtures(), ids=lambda f: f.name)
def test_no_metadata(fixture: pf.Fixture) -> None:
    details = read_details(fixture.data)

    assert details.had_gps is False
    assert details.taken_on is None
    assert details.latitude is None and details.longitude is None


def test_datetime_alone_is_never_used() -> None:
    exif = build_exif("II", ifd0=[(0x0132, ASCII, "2018:07:14 09:41:07")])

    assert read_details(_jpeg_with(exif)).taken_on is None


@pytest.mark.parametrize(
    ("original", "digitized", "expected"),
    [
        ("2018:07:14 09:41:07", "2019:01:01 00:00:00", JULY_14),
        ("1800:01:01 00:00:00", "2018:07:14 09:41:07", JULY_14),
        ("2999:01:01 00:00:00", "2018:07:14 09:41:07", JULY_14),
        ("0000:00:00 00:00:00", "2018:07:14 09:41:07", JULY_14),
        ("2018:02:30 00:00:00", "    :  :     :  :  ", None),
        ("1838:12:31 23:59:59", None, None),
        ("1839:01:01 00:00:00", None, date(1839, 1, 1)),
    ],
)
def test_date_choice_and_range(
    original: str, digitized: str | None, expected: date | None
) -> None:
    fields = [(0x9003, ASCII, original)]
    if digitized is not None:
        fields.append((0x9004, ASCII, digitized))
    exif = build_exif("MM", ifd0=[(0x0132, ASCII, "2020:01:01 00:00:00")], exif=fields)

    assert read_details(_jpeg_with(exif)).taken_on == expected


def test_date_after_latest_is_ignored() -> None:
    exif = build_exif("II", ifd0=[], exif=[(0x9003, ASCII, "2018:07:14 09:41:07")])
    data = _jpeg_with(exif)

    assert read_details(data, latest=date(2018, 7, 13)).taken_on == JULY_14  # slack
    assert read_details(data, latest=date(2018, 7, 12)).taken_on is None


def test_gps_without_reference_gives_no_position() -> None:
    gps = [(0x0002, RATIONAL, pf.dms(39.75)), (0x0004, RATIONAL, pf.dms(84.19))]
    details = read_details(_jpeg_with(build_exif("II", ifd0=[], gps=gps)))

    assert details.had_gps is True
    assert details.latitude is None and details.longitude is None


def test_zero_position_and_zero_denominator_are_ignored() -> None:
    zero = [
        (0x0001, ASCII, "N"),
        (0x0002, RATIONAL, [(0, 1), (0, 1), (0, 1)]),
        (0x0003, ASCII, "E"),
        (0x0004, RATIONAL, [(0, 1), (0, 1), (0, 1)]),
    ]
    broken = [
        (0x0001, ASCII, "N"),
        (0x0002, RATIONAL, [(39, 0), (0, 1), (0, 1)]),
        (0x0003, ASCII, "E"),
        (0x0004, RATIONAL, [(84, 1), (0, 1), (0, 1)]),
    ]
    for gps in (zero, broken):
        details = read_details(_jpeg_with(build_exif("II", ifd0=[], gps=gps)))
        assert details.had_gps is True
        assert details.latitude is None


def test_repr_hides_date_and_position() -> None:
    text = repr(read_details(pf.android_jpeg().data))

    assert "2018" not in text
    assert "33.8" not in text and "151.2" not in text


def test_unsupported_format_raises() -> None:
    with pytest.raises(UnhandledLayoutError):
        read_details(b"BM" + bytes(64))


def test_unparseable_image_raises() -> None:
    with pytest.raises(MalformedPhotoError):
        read_details(b"\xff\xd8\xff\xe0\x00\x10JFIF" + bytes(8))


def test_xmp_location_detection() -> None:
    assert xmp_has_location(pf.LOCATION_XMP)
    assert not xmp_has_location(pf.PLAIN_XMP)
    assert xmp_has_location(b'<rdf:Description Iptc4xmpExt:LocationShown="x"/>')
    assert xmp_has_location(b'<rdf:Description drone-dji:GpsLatitude="1"/>')
    # UTF-16 cannot be searched as ASCII, so it counts as location-bearing.
    assert xmp_has_location("<x:xmpmeta/>".encode("utf-16-le"))
