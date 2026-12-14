"""Read the date and position a photo file carries.

The date comes from ``DateTimeOriginal`` (0x9003), else ``DateTimeDigitized``
(0x9004). ``DateTime`` (0x0132) is never used: it is the time of the last
edit. Only the calendar date is kept; the time and time zone are dropped.

The position comes from the Exif GPS IFD (latitude, longitude and their
references), or failing that from XMP ``exif:GPSLatitude`` and
``exif:GPSLongitude``. It is returned in memory only, for the caller to turn
into a town-level place. Nothing here logs or stores a coordinate, and
``PhotoDetails`` leaves the date and coordinates out of its ``repr``.

No pixels are decoded.
"""

import io
import math
import re
import struct
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from PIL import ExifTags, Image, UnidentifiedImageError

from .errors import MalformedPhotoError, UnhandledLayoutError

PhotoFormat = Literal["jpeg", "png", "webp", "gif"]

# Exif tags this package reads or removes.
EXIF_IFD_TAG = 0x8769
GPS_IFD_TAG = 0x8825
CAMERA_OWNER_NAME_TAG = 0xA430
BODY_SERIAL_NUMBER_TAG = 0xA431
_DATETIME_ORIGINAL_TAG = 0x9003
_DATETIME_DIGITIZED_TAG = 0x9004

# GPS IFD tags.
_GPS_LATITUDE_REF = 1
_GPS_LATITUDE = 2
_GPS_LONGITUDE_REF = 3
_GPS_LONGITUDE = 4

# The first photograph that survives dates from the 1820s; dated photography
# starts with the daguerreotype in 1839. Earlier dates are clock errors.
EARLIEST_PHOTO_DATE = date(1839, 1, 1)

# The file's date is local time. Allow one day past ``latest`` so a photo
# taken this morning east of UTC is not refused.
_TIME_ZONE_SLACK = timedelta(days=1)

_EXIF_DATE = re.compile(r"^\s*(\d{4})[:\-/](\d{2})[:\-/](\d{2})")

# XMP properties that carry a location. A packet containing any of them is
# "location-bearing" and is removed whole by ``strip.strip_location``.
XMP_LOCATION_PATTERN = re.compile(
    rb"(?<![\w.-])[A-Za-z][\w.-]*:(?:GPS|Gps)\w*"
    rb"|photoshop:(?:City|State|Country)\b"
    rb"|Iptc4xmpCore:(?:Location|CountryCode)\b"
    rb"|Iptc4xmpExt:(?:LocationCreated|LocationShown|City|Sublocation"
    rb"|ProvinceState|CountryName|CountryCode|WorldRegion)\b"
)

_XMP_GPS_PROPERTY = re.compile(
    rb"exif:GPS(Latitude|Longitude)\s*=\s*[\"']([^\"'<>]{1,64})[\"']"
    rb"|<exif:GPS(Latitude|Longitude)>([^<]{1,64})</"
)
# XMP GPSCoordinate: "DDD,MM,SSk" or "DDD,MM.mmk", k one of N S E W.
_XMP_COORDINATE = re.compile(
    r"^\s*(\d{1,3}),(\d{1,2}(?:\.\d+)?)(?:,(\d{1,2}(?:\.\d+)?))?\s*([NSEW])\s*$"
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, slots=True)
class PhotoDetails:
    """What a photo file says about when and where it was taken.

    ``latitude`` and ``longitude`` are both set or both ``None``. They exist
    only to be turned into a place name and must never be stored or logged.
    ``had_gps`` is true when the file carried any GPS field, even one too
    broken to read.
    """

    format: PhotoFormat
    had_gps: bool
    taken_on: date | None = field(default=None, repr=False)
    latitude: float | None = field(default=None, repr=False)
    longitude: float | None = field(default=None, repr=False)


def detect_format(data: bytes) -> PhotoFormat:
    """Return the image format from the file's leading bytes.

    Raises:
        UnhandledLayoutError: The bytes are not JPEG, PNG, WebP or GIF.
    """
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == _PNG_SIGNATURE:
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    raise UnhandledLayoutError("Unsupported image format")


def xmp_has_location(packet: bytes) -> bool:
    """Whether an XMP packet carries a location, or cannot be inspected.

    A packet in UTF-16 or UTF-32 holds NUL bytes and cannot be searched as
    ASCII, so it counts as location-bearing.
    """
    if b"\x00" in packet.rstrip(b"\x00 \t\r\n"):
        return True
    return XMP_LOCATION_PATTERN.search(packet) is not None


def read_details(data: bytes, *, latest: date | None = None) -> PhotoDetails:
    """Read the date and position a photo file carries.

    Args:
        data: The whole file.
        latest: The latest plausible date, normally the upload day. Defaults
            to today (UTC). Dates after it (with one day of slack for time
            zones) or before 1839 are ignored.

    Raises:
        UnhandledLayoutError: Not a JPEG, PNG, WebP or GIF file.
        MalformedPhotoError: The file cannot be parsed as an image.
    """
    image_format = detect_format(data)
    latest_day = latest or datetime.now(UTC).date()

    try:
        # No pixels are decoded, so Pillow's soft pixel-count warning is
        # noise here; its hard limit still raises.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                exif = image.getexif()
                ifd0 = dict(exif)
                exif_ifd = dict(exif.get_ifd(ExifTags.IFD.Exif))
                gps_ifd = dict(exif.get_ifd(ExifTags.IFD.GPSInfo))
                xmp = image.info.get("xmp")
    except Image.DecompressionBombError as e:
        raise MalformedPhotoError("Image has too many pixels") from e
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
        struct.error,
    ) as e:
        raise MalformedPhotoError("Image could not be parsed") from e

    xmp_bytes = xmp.encode("utf-8") if isinstance(xmp, str) else xmp
    if not isinstance(xmp_bytes, bytes):
        xmp_bytes = b""

    taken_on = _taken_on(exif_ifd, ifd0, latest_day)

    position = _exif_position(gps_ifd)
    if position is None and xmp_bytes:
        position = _xmp_position(xmp_bytes)
    had_gps = bool(gps_ifd) or bool(
        xmp_bytes and re.search(rb":(?:GPS|Gps)", xmp_bytes)
    )

    return PhotoDetails(
        format=image_format,
        had_gps=had_gps or position is not None,
        taken_on=taken_on,
        latitude=position[0] if position else None,
        longitude=position[1] if position else None,
    )


def _taken_on(
    exif_ifd: Mapping[int, object], ifd0: Mapping[int, object], latest: date
) -> date | None:
    # Some writers put the Exif date tags in IFD0; the Exif IFD wins.
    for tag in (_DATETIME_ORIGINAL_TAG, _DATETIME_DIGITIZED_TAG):
        for source in (exif_ifd, ifd0):
            found = _parse_exif_date(source.get(tag), latest)
            if found is not None:
                return found
    return None


def _parse_exif_date(value: object, latest: date) -> date | None:
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not isinstance(value, str):
        return None
    match = _EXIF_DATE.match(value)
    if match is None:
        return None
    try:
        found = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None
    if found < EARLIEST_PHOTO_DATE or found > latest + _TIME_ZONE_SLACK:
        return None
    return found


def _exif_position(gps: Mapping[int, object]) -> tuple[float, float] | None:
    latitude = _degrees(gps.get(_GPS_LATITUDE), gps.get(_GPS_LATITUDE_REF), "N", "S")
    longitude = _degrees(gps.get(_GPS_LONGITUDE), gps.get(_GPS_LONGITUDE_REF), "E", "W")
    return _plausible(latitude, longitude)


def _degrees(value: object, ref: object, positive: str, negative: str) -> float | None:
    """Degrees/minutes/seconds rationals and a hemisphere letter, as decimal."""
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", errors="replace")
    if not isinstance(ref, str):
        return None
    hemisphere = ref.strip("\x00 ").upper()[:1]
    if hemisphere not in (positive, negative):
        return None
    if not isinstance(value, (tuple, list)) or not 1 <= len(value) <= 3:
        return None
    try:
        parts = [float(part) for part in value]
    except TypeError, ValueError, ZeroDivisionError:
        return None
    if not all(math.isfinite(part) and part >= 0 for part in parts):
        return None
    parts += [0.0] * (3 - len(parts))
    decimal = parts[0] + parts[1] / 60 + parts[2] / 3600
    return -decimal if hemisphere == negative else decimal


def _xmp_position(xmp: bytes) -> tuple[float, float] | None:
    values: dict[str, float] = {}
    for match in _XMP_GPS_PROPERTY.finditer(xmp):
        axis = (match[1] or match[3]).decode("ascii")
        raw = (match[2] or match[4]).decode("ascii", errors="replace")
        parsed = _xmp_coordinate(raw, axis)
        if parsed is not None:
            values.setdefault(axis, parsed)
    return _plausible(values.get("Latitude"), values.get("Longitude"))


def _xmp_coordinate(raw: str, axis: str) -> float | None:
    match = _XMP_COORDINATE.match(raw)
    if match is None:
        return None
    if match[4] not in (("N", "S") if axis == "Latitude" else ("E", "W")):
        return None
    decimal = float(match[1]) + float(match[2]) / 60 + float(match[3] or 0) / 3600
    return -decimal if match[4] in ("S", "W") else decimal


def _plausible(
    latitude: float | None, longitude: float | None
) -> tuple[float, float] | None:
    if latitude is None or longitude is None:
        return None
    if abs(latitude) > 90 or abs(longitude) > 180:
        return None
    # Cameras without a fix often write 0/0; that is not a place.
    if latitude == 0 and longitude == 0:
        return None
    return latitude, longitude
