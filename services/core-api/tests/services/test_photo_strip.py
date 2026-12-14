"""Tests for removing location and owner fields from photo files."""

import io
import struct
import zlib

import pytest
from PIL import ExifTags, Image, PngImagePlugin

from app.services.photos import strip as strip_module
from app.services.photos.errors import MalformedPhotoError, UnhandledLayoutError
from app.services.photos.metadata import XMP_LOCATION_PATTERN, read_details
from app.services.photos.strip import StripResult, strip_location
from tests.services import photo_fixtures as pf
from tests.services.photo_fixtures import LONG, build_exif, picture

REMOVED = (0x8825, 0xA430, 0xA431)


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def _frames(data: bytes) -> list[tuple[bytes, Image.Exif]]:
    """Decoded pixels and Exif of every frame."""
    image = _open(data)
    frames = []
    for index in range(getattr(image, "n_frames", 1)):
        image.seek(index)
        frames.append((image.copy().tobytes(), image.getexif()))
    return frames


def _save(image: Image.Image, fmt: str, **kwargs: object) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **kwargs)
    return out.getvalue()


def _with_segment(jpeg: bytes, marker: int, payload: bytes) -> bytes:
    """Insert a segment straight after SOI."""
    segment = bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + segment + jpeg[2:]


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    crc = struct.pack(">I", zlib.crc32(kind + body))
    return struct.pack(">I", len(body)) + kind + body + crc


def _with_png_chunk(png: bytes, kind: bytes, body: bytes) -> bytes:
    return png[:33] + _png_chunk(kind, body) + png[33:]  # after IHDR


LOCATED = pf.located_fixtures()


@pytest.mark.parametrize("fixture", LOCATED, ids=lambda f: f.name)
def test_pixels_are_byte_identical(fixture: pf.Fixture) -> None:
    result = strip_location(fixture.data)

    assert result.changed is True
    before = [pixels for pixels, _ in _frames(fixture.data)]
    after = [pixels for pixels, _ in _frames(result.data)]
    assert len(after) == fixture.frames
    assert after == before


@pytest.mark.parametrize("fixture", LOCATED, ids=lambda f: f.name)
def test_no_location_owner_or_serial_remains(fixture: pf.Fixture) -> None:
    out = strip_location(fixture.data).data

    for _, exif in _frames(out):
        assert not any(tag in exif for tag in REMOVED)
        assert not exif.get_ifd(ExifTags.IFD.GPSInfo)
        exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
        assert not any(tag in exif_ifd for tag in REMOVED)
    assert pf.GPS_MARKER not in out
    assert pf.OWNER_NAME.encode() not in out
    assert pf.BODY_SERIAL.encode() not in out
    assert b"Dayton" not in out
    assert XMP_LOCATION_PATTERN.search(out) is None
    details = read_details(out)
    assert details.had_gps is False
    assert details.latitude is None


@pytest.mark.parametrize(
    "fixture",
    [f for f in LOCATED if f.name != "xmp_only_jpeg"],
    ids=lambda f: f.name,
)
def test_orientation_date_and_camera_are_kept(fixture: pf.Fixture) -> None:
    out = strip_location(fixture.data).data

    for (_, before), (_, after) in zip(
        _frames(fixture.data), _frames(out), strict=True
    ):
        for tag in (0x010F, 0x0110, 0x0112, 0x0132):
            assert after.get(tag) == before.get(tag)
        before_ifd = before.get_ifd(ExifTags.IFD.Exif)
        after_ifd = after.get_ifd(ExifTags.IFD.Exif)
        assert after_ifd[0x9003] == pf.TAKEN
        assert {t: v for t, v in before_ifd.items() if t not in REMOVED} == dict(
            after_ifd
        )
    assert read_details(out).taken_on == read_details(fixture.data).taken_on


@pytest.mark.parametrize("fixture", LOCATED, ids=lambda f: f.name)
def test_stripping_again_changes_nothing(fixture: pf.Fixture) -> None:
    once = strip_location(fixture.data).data

    again = strip_location(once)

    assert again == StripResult(data=once, changed=False)


@pytest.mark.parametrize("fixture", pf.clean_fixtures(), ids=lambda f: f.name)
def test_clean_file_reports_nothing_changed(fixture: pf.Fixture) -> None:
    result = strip_location(fixture.data)

    assert result.changed is False
    assert result.data is fixture.data


def test_jpeg_keeps_its_length_and_plain_xmp() -> None:
    fixture = pf.iphone_jpeg()

    out = strip_location(fixture.data).data

    assert len(out) == len(fixture.data)
    image = _open(out)
    assert image.format == "MPO"
    assert image.info["xmp"] == pf.PLAIN_XMP
    exif = image.getexif()
    assert exif.get_ifd(ExifTags.IFD.Exif)[0x927C].startswith(b"Apple iOS")  # MakerNote
    assert exif.get_ifd(ExifTags.IFD.IFD1)  # thumbnail directory kept


def test_location_xmp_packet_is_emptied_in_place() -> None:
    fixture = pf.xmp_only_jpeg()

    out = strip_location(fixture.data).data

    assert len(out) == len(fixture.data)
    xmp = _open(out).info["xmp"]
    assert xmp.startswith(b"<?xpacket begin=")
    assert xmp.rstrip().endswith(b'<?xpacket end="w"?>')
    assert b"photoshop:" not in xmp


def test_png_drops_location_xmp_and_keeps_other_text() -> None:
    out = strip_location(pf.png_with_exif().data).data

    image = _open(out)
    assert image.info.get("Comment") == "kept"
    assert "XML:com.adobe.xmp" not in image.info
    _open(out).verify()  # chunk CRCs


def test_png_drops_location_in_raw_xmp_profile() -> None:
    hexed = pf.LOCATION_XMP.hex()
    text = f"\nxmp\n{len(pf.LOCATION_XMP):8d}\n{hexed}\n".encode()
    body = b"Raw profile type xmp\x00\x00" + zlib.compress(text)
    data = _with_png_chunk(pf.plain_png().data, b"zTXt", body)

    result = strip_location(data)

    assert result.changed is True
    assert result.data == pf.plain_png().data


def test_webp_fixes_riff_size_and_xmp_flag() -> None:
    fixture = pf.webp_with_exif()
    assert fixture.data[20] & 0x04  # VP8X says XMP present

    out = strip_location(fixture.data).data

    assert struct.unpack_from("<I", out, 4)[0] == len(out) - 8
    assert b"XMP " not in out
    assert out[20] & 0x04 == 0
    assert out[20] & 0x08  # Exif still present
    _open(out).load()


def test_pillow_written_exif_is_stripped() -> None:
    exif = Image.Exif()
    exif[0x0112] = 8
    exif.get_ifd(ExifTags.IFD.Exif)[0x9003] = pf.TAKEN
    exif.get_ifd(ExifTags.IFD.Exif)[0xA430] = pf.OWNER_NAME
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[1] = "N"
    gps[2] = (39.0, 45.0, 30.0)
    data = _save(picture(), "JPEG", exif=exif)

    out = strip_location(data).data

    after = _open(out).getexif()
    assert after[0x0112] == 8
    assert not after.get_ifd(ExifTags.IFD.GPSInfo)
    assert 0xA430 not in after.get_ifd(ExifTags.IFD.Exif)
    assert pf.OWNER_NAME.encode() not in out


def test_extended_xmp_with_location_is_neutralized() -> None:
    whole = pf.LOCATION_XMP
    guid = b"0123456789ABCDEF0123456789ABCDEF"
    header = b"http://ns.adobe.com/xmp/extension/\x00"
    data = pf.plain_jpeg().data
    # Two parts, stored out of order.
    split = whole.index(b"GPSLatitude") + 3
    for offset, part in ((split, whole[split:]), (0, whole[:split])):
        payload = header + guid + struct.pack(">II", len(whole), offset) + part
        data = _with_segment(data, 0xE1, payload)

    out = strip_location(data).data

    assert len(out) == len(data)
    assert b"Dayton" not in out
    assert out.count(b"\xff\xfe") >= 2  # turned into comments
    assert _frames(out)[0][0] == _frames(data)[0][0]


def test_unsupported_format_raises() -> None:
    for fmt in ("BMP", "TIFF"):
        with pytest.raises(UnhandledLayoutError):
            strip_location(_save(picture(), fmt))


def test_location_in_unhandled_segment_raises() -> None:
    # Photoshop IRB (APP13) carrying an XMP packet: not rewritten, so refused.
    data = _with_segment(
        pf.plain_jpeg().data, 0xED, b"Photoshop 3.0\x00" + pf.LOCATION_XMP
    )

    with pytest.raises(UnhandledLayoutError):
        strip_location(data)


def test_png_raw_exif_profile_with_gps_raises() -> None:
    exif = pf.android_exif()
    text = f"\nexif\n{len(exif):8d}\n{exif.hex()}\n".encode()
    data = _with_png_chunk(
        pf.plain_png().data, b"tEXt", b"Raw profile type exif\x00" + text
    )

    with pytest.raises(UnhandledLayoutError):
        strip_location(data)


def test_exif_after_last_image_raises() -> None:
    # A second image that does not follow straight after the first.
    second = _save(picture(), "JPEG", exif=pf.android_exif())
    data = pf.plain_jpeg().data + b"\x00" * 4 + second

    with pytest.raises(UnhandledLayoutError):
        strip_location(data)


def test_truncated_jpeg_segment_raises() -> None:
    data = pf.android_jpeg().data
    app1 = data.index(b"\xff\xe1")

    with pytest.raises(MalformedPhotoError):
        strip_location(data[: app1 + 40])


def test_oversize_jpeg_segment_length_raises() -> None:
    data = bytearray(pf.android_jpeg().data)
    app1 = data.index(b"\xff\xe1")
    data[app1 + 2 : app1 + 4] = b"\xff\xff"

    with pytest.raises(MalformedPhotoError):
        strip_location(bytes(data))


def test_exif_directory_running_past_its_block_raises() -> None:
    exif = bytearray(pf.android_exif())
    exif[6 + 8 : 6 + 10] = struct.pack("<H", 5000)  # IFD0 entry count
    data = _save(picture(), "JPEG", exif=bytes(exif))

    with pytest.raises(MalformedPhotoError):
        strip_location(data)


def test_gps_directory_running_past_its_block_raises() -> None:
    exif = build_exif("II", ifd0=[(0x8825, LONG, 0xFFF0)])
    gps_at = len(exif) - 6
    exif += struct.pack("<H", 40)  # GPS count far beyond the block
    exif = bytearray(exif)
    pointer = exif.index(struct.pack("<HHI", 0x8825, LONG, 1)) + 8
    exif[pointer : pointer + 4] = struct.pack("<I", gps_at)
    data = _save(picture(), "JPEG", exif=bytes(exif))

    with pytest.raises(MalformedPhotoError):
        strip_location(data)


def test_png_chunk_length_overflow_raises() -> None:
    data = bytearray(pf.png_with_exif().data)
    data[33:37] = struct.pack(">I", 0x7FFFFFF0)

    with pytest.raises(MalformedPhotoError):
        strip_location(bytes(data))


def test_png_without_end_raises() -> None:
    data = pf.png_with_exif().data

    with pytest.raises(MalformedPhotoError):
        strip_location(data[: data.index(b"IEND") - 4])


def test_webp_size_overflow_raises() -> None:
    data = bytearray(pf.webp_with_exif().data)
    data[4:8] = struct.pack("<I", len(data) + 100)

    with pytest.raises(MalformedPhotoError):
        strip_location(bytes(data))


def test_utf16_xmp_is_removed() -> None:
    packet = "<x:xmpmeta xmlns:x='adobe:ns:meta/'/>".encode("utf-16-le")
    info = PngImagePlugin.PngInfo()
    data = _with_png_chunk(
        _save(picture(), "PNG", pnginfo=info),
        b"iTXt",
        b"XML:com.adobe.xmp\x00\x00\x00\x00\x00" + packet,
    )

    result = strip_location(data)

    assert result.changed is True
    assert packet not in result.data


def test_final_check_catches_gps_left_in_a_second_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = pf.iphone_jpeg().data
    primary_end = strip_module._strip_jpeg_image(bytearray(original), 0, {})
    cleaned = strip_location(original).data
    # Only the first image cleaned, the gain-map image left as it was.
    half_done = cleaned[:primary_end] + original[primary_end:]
    monkeypatch.setattr(strip_module, "_strip_jpeg", lambda data: half_done)

    with pytest.raises(UnhandledLayoutError):
        strip_location(original)
