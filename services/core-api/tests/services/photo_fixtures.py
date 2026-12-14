"""Small photo files built in code for the photo metadata and strip tests.

The Exif blocks are written by hand, not by Pillow, so they look like what
phones produce: big-endian with a MakerNote and a thumbnail directory
(iPhone-style), little-endian with owner and serial fields (Android-style),
and a GPS directory whose values include a recognisable marker string.
"""

import io
import struct
from dataclasses import dataclass

from PIL import Image, PngImagePlugin

# A string inside the GPS directory, to check that its bytes are erased.
GPS_MARKER = b"GPS-SECRET-FIX"
OWNER_NAME = "Jane Example"
BODY_SERIAL = "SN0123456789"
TAKEN = "2018:07:14 09:41:07"
EDITED = "2024:01:02 03:04:05"  # IFD0 DateTime: the last edit, never used

# Field types.
BYTE, ASCII, SHORT, LONG, RATIONAL, UNDEFINED = 1, 2, 3, 4, 5, 7

Value = str | bytes | int | list[int] | list[tuple[int, int]]
Field = tuple[int, int, Value]


def _encode(order: str, kind: int, value: Value) -> tuple[bytes, int]:
    """Encode a field's value; return its bytes and its count."""
    if kind == ASCII:
        assert isinstance(value, str)
        raw = value.encode("ascii") + b"\x00"
        return raw, len(raw)
    if kind in (BYTE, UNDEFINED):
        assert isinstance(value, bytes)
        return value, len(value)
    if kind in (SHORT, LONG):
        values = [value] if isinstance(value, int) else value
        code = "H" if kind == SHORT else "I"
        return struct.pack(order + code * len(values), *values), len(values)
    assert kind == RATIONAL and isinstance(value, list)
    flat = [part for pair in value for part in pair]  # type: ignore[union-attr]
    return struct.pack(order + "I" * len(flat), *flat), len(value)


def _ifd_size(order: str, fields: list[Field]) -> int:
    size = 2 + 12 * len(fields) + 4
    for kind_value in fields:
        raw, _ = _encode(order, kind_value[1], kind_value[2])
        if len(raw) > 4:
            size += len(raw) + (len(raw) & 1)
    return size


def _ifd(order: str, fields: list[Field], offset: int, next_offset: int) -> bytes:
    fields = sorted(fields, key=lambda f: f[0])
    data_at = offset + 2 + 12 * len(fields) + 4
    table = struct.pack(order + "H", len(fields))
    data = b""
    for tag, kind, value in fields:
        raw, count = _encode(order, kind, value)
        if len(raw) <= 4:
            inline = raw.ljust(4, b"\x00")
        else:
            inline = struct.pack(order + "I", data_at + len(data))
            data += raw + (b"\x00" if len(raw) & 1 else b"")
        table += struct.pack(order + "HHI", tag, kind, count) + inline
    return table + struct.pack(order + "I", next_offset) + data


def build_exif(
    order: str,
    ifd0: list[Field],
    exif: list[Field] | None = None,
    gps: list[Field] | None = None,
    thumbnail: bytes | None = None,
) -> bytes:
    """An Exif block (``Exif\\0\\0`` + TIFF) with optional sub-directories."""
    e = "<" if order == "II" else ">"
    ifd0 = list(ifd0)
    # Pointers are LONGs; their values are filled in once the layout is known.
    if exif is not None:
        ifd0.append((0x8769, LONG, 0))
    if gps is not None:
        ifd0.append((0x8825, LONG, 0))
    at = 8 + _ifd_size(e, ifd0)
    exif_at = at
    if exif is not None:
        at += _ifd_size(e, exif)
    gps_at = at
    if gps is not None:
        at += _ifd_size(e, gps)
    ifd1_at = at
    ifd1: list[Field] = []
    if thumbnail is not None:
        ifd1 = [(0x0103, SHORT, 6), (0x0201, LONG, 0), (0x0202, LONG, len(thumbnail))]
        at += _ifd_size(e, ifd1)
        ifd1 = [(0x0103, SHORT, 6), (0x0201, LONG, at), (0x0202, LONG, len(thumbnail))]

    ifd0 = [
        (tag, kind, exif_at if tag == 0x8769 else gps_at if tag == 0x8825 else value)
        for tag, kind, value in ifd0
    ]
    out = order.encode("ascii") + struct.pack(e + "HI", 42, 8)
    out += _ifd(e, ifd0, 8, ifd1_at if thumbnail is not None else 0)
    if exif is not None:
        out += _ifd(e, exif, exif_at, 0)
    if gps is not None:
        out += _ifd(e, gps, gps_at, 0)
    if thumbnail is not None:
        out += _ifd(e, ifd1, ifd1_at, 0) + thumbnail
    return b"Exif\x00\x00" + out


def dms(value: float) -> list[tuple[int, int]]:
    degrees = int(value)
    minutes = int((value - degrees) * 60)
    seconds = round(((value - degrees) * 60 - minutes) * 60 * 10000)
    return [(degrees, 1), (minutes, 1), (seconds, 10000)]


def gps_fields(lat: float, lon: float) -> list[Field]:
    return [
        (0x0000, BYTE, b"\x02\x03\x00\x00"),
        (0x0001, ASCII, "N" if lat >= 0 else "S"),
        (0x0002, RATIONAL, dms(abs(lat))),
        (0x0003, ASCII, "E" if lon >= 0 else "W"),
        (0x0004, RATIONAL, dms(abs(lon))),
        (0x0006, RATIONAL, [(23456, 100)]),
        (0x001B, UNDEFINED, b"ASCII\x00\x00\x00" + GPS_MARKER),
        (0x001D, ASCII, "2018:07:14"),
    ]


def xmp_packet(properties: str) -> bytes:
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:exif="http://ns.adobe.com/exif/1.0/" '
        'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
        f"{properties}/></rdf:RDF></x:xmpmeta>" + " " * 200 + '<?xpacket end="w"?>'
    ).encode("utf-8")


PLAIN_XMP = xmp_packet('xmp:CreatorTool="17.5.1" photoshop:DateCreated="2018-07-14"')
LOCATION_XMP = xmp_packet(
    'photoshop:City="Dayton" photoshop:State="Ohio" '
    'exif:GPSLatitude="39,45.5025N" exif:GPSLongitude="84,11.5W"'
)

DAYTON = (39.758333, -84.191667)
SYDNEY = (-33.8675, 151.207)


def picture(size: tuple[int, int] = (24, 16), mode: str = "RGB") -> Image.Image:
    """A small image with a gradient, so pixel comparisons mean something."""
    image = Image.new(mode, size)
    width, height = size
    for x in range(width):
        for y in range(height):
            if mode == "RGB":
                image.putpixel((x, y), (x * 10 % 256, y * 15 % 256, (x + y) * 7 % 256))
            else:
                image.putpixel((x, y), (x * 10 + y * 3) % 256)
    return image


def _save(image: Image.Image, fmt: str, **kwargs: object) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **kwargs)
    return out.getvalue()


def _thumbnail() -> bytes:
    return _save(picture((8, 6)), "JPEG", quality=60)


def iphone_exif() -> bytes:
    return build_exif(
        "MM",
        ifd0=[
            (0x010F, ASCII, "Apple"),
            (0x0110, ASCII, "iPhone 15 Pro"),
            (0x0112, SHORT, 6),
            (0x011A, RATIONAL, [(72, 1)]),
            (0x0131, ASCII, "17.5.1"),
            (0x0132, ASCII, EDITED),
        ],
        exif=[
            (0x829A, RATIONAL, [(1, 120)]),
            (0x9003, ASCII, TAKEN),
            (0x9004, ASCII, TAKEN),
            (0x9011, ASCII, "-04:00"),
            (0x927C, UNDEFINED, b"Apple iOS\x00\x00\x01MM" + bytes(range(40))),
            (0xA431, ASCII, BODY_SERIAL),
            (0xA434, ASCII, "iPhone 15 Pro back triple camera 6.86mm f/1.78"),
        ],
        gps=gps_fields(*DAYTON),
        thumbnail=_thumbnail(),
    )


def android_exif() -> bytes:
    return build_exif(
        "II",
        ifd0=[
            (0x010F, ASCII, "Google"),
            (0x0110, ASCII, "Pixel 8"),
            (0x0112, SHORT, 3),
            (0x0132, ASCII, EDITED),
        ],
        exif=[
            (0x9003, ASCII, TAKEN),
            (0x9004, ASCII, TAKEN),
            (0x9291, ASCII, "123"),
            (0xA430, ASCII, OWNER_NAME),
            (0xA431, ASCII, BODY_SERIAL),
        ],
        gps=gps_fields(*SYDNEY),
    )


@dataclass(frozen=True)
class Fixture:
    name: str
    data: bytes
    frames: int = 1


def iphone_jpeg() -> Fixture:
    """MPO like a recent iPhone JPEG: a primary and a gain-map image, both
    with Exif and GPS, plus a plain XMP packet that must be kept."""
    data = _save(
        picture(),
        "MPO",
        save_all=True,
        append_images=[picture((12, 8), "L")],
        exif=iphone_exif(),
        xmp=PLAIN_XMP,
        quality=90,
    )
    return Fixture("iphone_jpeg", data, frames=2)


def android_jpeg() -> Fixture:
    """Little-endian Exif with owner, serial and GPS, and a location XMP."""
    data = _save(picture(), "JPEG", exif=android_exif(), xmp=LOCATION_XMP, quality=90)
    return Fixture("android_jpeg", data)


def png_with_exif() -> Fixture:
    """``eXIf`` with GPS and owner, a compressed XMP ``iTXt`` with location,
    and a plain comment that must be kept."""
    info = PngImagePlugin.PngInfo()
    info.add_itxt("XML:com.adobe.xmp", LOCATION_XMP.decode("utf-8"), zip=True)
    info.add_text("Comment", "kept")
    data = _save(picture(), "PNG", exif=android_exif(), pnginfo=info)
    return Fixture("png_with_exif", data)


def webp_with_exif() -> Fixture:
    data = _save(picture(), "WEBP", exif=iphone_exif(), xmp=LOCATION_XMP, lossless=True)
    return Fixture("webp_with_exif", data)


def xmp_only_jpeg() -> Fixture:
    """A location XMP packet and no Exif at all."""
    return Fixture("xmp_only_jpeg", _save(picture(), "JPEG", xmp=LOCATION_XMP))


def plain_jpeg() -> Fixture:
    return Fixture("plain_jpeg", _save(picture(), "JPEG"))


def plain_png() -> Fixture:
    return Fixture("plain_png", _save(picture(), "PNG"))


def plain_gif() -> Fixture:
    return Fixture("plain_gif", _save(picture(mode="L"), "GIF"))


def located_fixtures() -> list[Fixture]:
    return [
        iphone_jpeg(),
        android_jpeg(),
        png_with_exif(),
        webp_with_exif(),
        xmp_only_jpeg(),
    ]


def clean_fixtures() -> list[Fixture]:
    return [plain_jpeg(), plain_png(), plain_gif()]
