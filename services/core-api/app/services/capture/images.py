"""Prepare page photos for the reading model.

Decoding happens in the worker, never in a request. Pillow's default pixel
limit (``Image.MAX_IMAGE_PIXELS``) is kept so decompression bombs are refused.
"""

import io
import logging
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from ...config.settings import get_settings

logger = logging.getLogger(__name__)

JPEG_MEDIA_TYPE = "image/jpeg"

# Bedrock accepts images up to 3.75 MB.
MAX_PREPARED_BYTES = int(3.75 * 1024 * 1024)

# Qualities tried in order; the first result within MAX_PREPARED_BYTES wins.
_JPEG_QUALITIES = (85, 70)

# If even the lowest quality is too large, the long edge shrinks by this factor
# until it fits (or MAX_SHRINK_ROUNDS is reached).
_SHRINK_FACTOR = 0.75
_MAX_SHRINK_ROUNDS = 4


# TODO(page-to-story 3.2): import from app.jobs.outcomes once it exists, and
# delete this local class.
class PermanentJobError(Exception):
    """The job can never succeed; retrying will not help."""


def _flatten_to_rgb(image: Image.Image) -> Image.Image:
    """Convert to RGB, flattening any transparency onto white."""
    has_alpha = image.mode in {"RGBA", "LA", "PA"} or (
        image.mode == "P" and "transparency" in image.info
    )
    if not has_alpha:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    background = Image.new("RGB", rgba.size, (255, 255, 255))
    background.paste(rgba, mask=rgba.getchannel("A"))
    return background


def _encode_jpeg(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def prepare_page_image(
    data: bytes, max_edge_px: int | None = None
) -> tuple[bytes, str]:
    """Return ``(jpeg_bytes, "image/jpeg")`` ready to send to the reading model.

    Applies the EXIF orientation, converts to RGB (transparency onto white),
    resizes so the long edge is at most ``max_edge_px`` (default:
    ``PAGE_READING_MAX_EDGE_PX``) and encodes as JPEG at quality 85, stepping
    down to 70 when the result exceeds 3.75 MB. Metadata is not carried over.

    Raises:
        PermanentJobError: If the data is not a readable image or is a
            decompression bomb. Retrying cannot help.
    """
    edge = max_edge_px or get_settings().page_reading_max_edge_px

    try:
        # Escalate Pillow's soft decompression-bomb warning to an error.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as opened:
                oriented = ImageOps.exif_transpose(opened)
                rgb = _flatten_to_rgb(oriented)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
        logger.warning(
            "capture.image_rejected", extra={"error_kind": "too_many_pixels"}
        )
        raise PermanentJobError("Image has too many pixels to read safely") from e
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as e:
        logger.warning("capture.image_rejected", extra={"error_kind": "unreadable"})
        raise PermanentJobError("Image could not be decoded") from e

    for _ in range(_MAX_SHRINK_ROUNDS + 1):
        rgb.thumbnail((edge, edge), Image.Resampling.LANCZOS)  # in place; only shrinks
        for quality in _JPEG_QUALITIES:
            encoded = _encode_jpeg(rgb, quality)
            if len(encoded) <= MAX_PREPARED_BYTES:
                return encoded, JPEG_MEDIA_TYPE
        edge = max(1, int(edge * _SHRINK_FACTOR))

    return encoded, JPEG_MEDIA_TYPE
