"""Tests for page image preparation."""

import io
import os

import pytest
from PIL import Image

from app.config.settings import get_settings
from app.jobs.outcomes import PermanentJobError
from app.services.capture import images
from app.services.capture.images import MAX_PREPARED_BYTES, prepare_page_image


def _encode(image: Image.Image, fmt: str, **kwargs: object) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **kwargs)
    return out.getvalue()


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def test_returns_jpeg_and_media_type() -> None:
    data = _encode(Image.new("RGB", (100, 80), (10, 20, 30)), "PNG")

    out, media_type = prepare_page_image(data)

    assert media_type == "image/jpeg"
    assert _open(out).format == "JPEG"


def test_applies_exif_orientation() -> None:
    # A 200x100 landscape marked "rotate 90 degrees" displays as 100x200 portrait.
    image = Image.new("RGB", (200, 100), (255, 255, 255))
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 CW to display
    data = _encode(image, "JPEG", exif=exif)

    out, _ = prepare_page_image(data)

    assert _open(out).size == (100, 200)


def test_exif_metadata_is_not_carried_over() -> None:
    exif = Image.Exif()
    exif[0x010F] = "SomeCamera"
    data = _encode(Image.new("RGB", (50, 50)), "JPEG", exif=exif)

    out, _ = prepare_page_image(data)

    assert not _open(out).getexif()


def test_large_image_is_resized_to_configured_edge() -> None:
    data = _encode(Image.new("RGB", (4000, 3000), (200, 200, 200)), "JPEG")
    expected_edge = get_settings().page_reading_max_edge_px

    out, _ = prepare_page_image(data)

    width, height = _open(out).size
    assert max(width, height) == expected_edge
    assert width / height == pytest.approx(4000 / 3000, abs=0.01)


def test_default_edge_is_1568() -> None:
    assert get_settings().page_reading_max_edge_px == 1568


def test_explicit_edge_overrides_setting() -> None:
    data = _encode(Image.new("RGB", (1000, 500)), "PNG")

    out, _ = prepare_page_image(data, max_edge_px=400)

    assert _open(out).size == (400, 200)


def test_setting_is_the_default_edge(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"page_reading_max_edge_px": 300})
    monkeypatch.setattr(images, "get_settings", lambda: settings)
    data = _encode(Image.new("RGB", (1000, 500)), "PNG")

    out, _ = prepare_page_image(data)

    assert _open(out).size == (300, 150)


def test_small_image_is_not_upscaled() -> None:
    data = _encode(Image.new("RGB", (120, 90)), "PNG")

    out, _ = prepare_page_image(data)

    assert _open(out).size == (120, 90)


def test_png_with_alpha_is_flattened_onto_white() -> None:
    # Fully transparent left half, opaque black right half.
    image = Image.new("RGBA", (20, 10), (0, 0, 0, 0))
    image.paste((0, 0, 0, 255), (10, 0, 20, 10))
    data = _encode(image, "PNG")

    out, _ = prepare_page_image(data)

    result = _open(out)
    assert result.mode == "RGB"
    r, g, b = result.getpixel((2, 5))  # type: ignore[misc]
    assert min(r, g, b) >= 250  # white, not black
    r, g, b = result.getpixel((17, 5))  # type: ignore[misc]
    assert max(r, g, b) <= 5


def test_palette_png_with_transparency_is_flattened_onto_white() -> None:
    image = Image.new("P", (10, 10), 0)
    image.putpalette([0, 0, 0] * 256)
    image.info["transparency"] = 0
    data = _encode(image, "PNG", transparency=0)

    out, _ = prepare_page_image(data)

    r, g, b = _open(out).getpixel((5, 5))  # type: ignore[misc]
    assert min(r, g, b) >= 250


def test_grayscale_and_cmyk_become_rgb() -> None:
    for mode in ("L", "CMYK"):
        data = _encode(Image.new(mode, (30, 30)), "JPEG")
        out, _ = prepare_page_image(data)
        assert _open(out).mode == "RGB"


def test_oversized_result_steps_quality_down(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _encode(Image.new("RGB", (64, 64), (120, 130, 140)), "PNG")
    qualities: list[int] = []
    real_encode = images._encode_jpeg

    def fake_encode(image: Image.Image, quality: int) -> bytes:
        qualities.append(quality)
        if quality == 85:
            return b"\0" * (MAX_PREPARED_BYTES + 1)
        return real_encode(image, quality)

    monkeypatch.setattr(images, "_encode_jpeg", fake_encode)

    out, _ = prepare_page_image(data)

    assert qualities == [85, 70]
    assert len(out) <= MAX_PREPARED_BYTES


def test_noisy_page_stays_within_limit() -> None:
    # Random noise compresses badly; the result must still fit the provider cap.
    noise = Image.frombytes("RGB", (2400, 2400), os.urandom(2400 * 2400 * 3))
    data = _encode(noise, "PNG")

    out, _ = prepare_page_image(data, max_edge_px=2400)

    assert len(out) <= MAX_PREPARED_BYTES


def test_decompression_bomb_is_permanent_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Lower Pillow's limit instead of building a gigapixel file. 2x the limit
    # raises DecompressionBombError; just above it warns, which we escalate.
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    for size in ((100, 100), (40, 30)):  # 10_000 px (>2x), 1_200 px (>1x)
        data = _encode(Image.new("RGB", size), "PNG")
        with pytest.raises(PermanentJobError):
            prepare_page_image(data)


def test_image_at_the_limit_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    data = _encode(Image.new("RGB", (40, 25)), "PNG")  # exactly 1000 px

    out, _ = prepare_page_image(data)

    assert _open(out).size == (40, 25)


def test_default_pixel_limit_is_kept() -> None:
    assert Image.MAX_IMAGE_PIXELS == 89478485


@pytest.mark.parametrize("data", [b"", b"not an image", b"\xff\xd8\xff truncated"])
def test_unreadable_data_is_permanent_error(data: bytes) -> None:
    with pytest.raises(PermanentJobError):
        prepare_page_image(data)


def test_truncated_image_is_permanent_error() -> None:
    data = _encode(Image.new("RGB", (400, 400), (1, 2, 3)), "PNG")

    with pytest.raises(PermanentJobError):
        prepare_page_image(data[: len(data) // 2])
