"""Remove location and owner fields from a photo file without re-encoding it.

What is removed:

- the Exif GPS IFD (0x8825), with its values zeroed in place
- ``CameraOwnerName`` (0xA430) and ``BodySerialNumber`` (0xA431)
- any XMP packet carrying ``exif:GPS*``-style or ``photoshop:City``-level
  location (see ``metadata.XMP_LOCATION_PATTERN``)

Orientation, dates, camera make and model, every other Exif field and the
pixel data are kept byte for byte. The work is segment surgery:

- **JPEG** (including MPO, such as phone photos with a gain map): each Exif
  APP1 is rewritten in place, the same length, with the removed entries taken
  out of their directories and their values zeroed. A location-bearing XMP
  packet is replaced, in place, by an empty packet padded to the same length,
  and location-bearing extended-XMP segments are turned into zero-filled
  comments. Nothing moves, so MPF offsets to the secondary images stay valid.
- **PNG**: the ``eXIf`` chunk is rewritten the same way with a new CRC, and a
  location-bearing XMP text chunk is dropped.
- **WebP**: the ``EXIF`` chunk is rewritten the same way, a location-bearing
  ``XMP `` chunk is dropped, the RIFF size is fixed and the VP8X XMP flag is
  cleared when no XMP is left.
- **GIF** carries no Exif.

Every result, changed or not, is then checked with Pillow and by scanning its
bytes for XMP location properties. A file that still carries location, a
format or layout this module does not rewrite, or a broken structure raises a
``PhotoFileError``; the input is never returned as if it were clean.
"""

import io
import re
import struct
import warnings
import zlib
from dataclasses import dataclass, field

from PIL import ExifTags, Image, UnidentifiedImageError

from .errors import MalformedPhotoError, PhotoFileError, UnhandledLayoutError
from .metadata import (
    BODY_SERIAL_NUMBER_TAG,
    CAMERA_OWNER_NAME_TAG,
    EXIF_IFD_TAG,
    GPS_IFD_TAG,
    XMP_LOCATION_PATTERN,
    detect_format,
    xmp_has_location,
)

REMOVED_TAGS = frozenset({GPS_IFD_TAG, CAMERA_OWNER_NAME_TAG, BODY_SERIAL_NUMBER_TAG})


@dataclass(frozen=True, slots=True)
class StripResult:
    """The cleaned file, and whether it differs from the input.

    When ``changed`` is false, ``data`` is the input and nothing needs to be
    written back.
    """

    data: bytes = field(repr=False)
    changed: bool


def strip_location(data: bytes) -> StripResult:
    """Remove GPS, camera owner and serial fields and location XMP.

    Raises:
        UnhandledLayoutError: The format is not JPEG, PNG, WebP or GIF, or
            location sits somewhere this module does not rewrite.
        MalformedPhotoError: The file is truncated or its structure is broken.
    """
    image_format = detect_format(data)
    if image_format == "jpeg":
        cleaned = _strip_jpeg(data)
    elif image_format == "png":
        cleaned = _strip_png(data)
    elif image_format == "webp":
        cleaned = _strip_webp(data)
    else:
        cleaned = data
    _verify_clean(cleaned)
    if cleaned == data:
        return StripResult(data=data, changed=False)
    return StripResult(data=cleaned, changed=True)


# --- Exif (TIFF) ---------------------------------------------------------

# Bytes per value for each TIFF field type.
_TYPE_SIZES = {
    1: 1,
    2: 1,
    3: 2,
    4: 4,
    5: 8,
    6: 1,
    7: 1,
    8: 2,
    9: 4,
    10: 8,
    11: 4,
    12: 8,
    13: 4,
}
_POINTER_TYPES = (4, 13)  # LONG, IFD
_ENTRY_SIZE = 12


@dataclass(frozen=True, slots=True)
class _Entry:
    tag: int
    type: int
    count: int
    position: int  # of the 12-byte entry, from the TIFF header


class _Tiff:
    """An Exif TIFF structure inside ``buf[start:end]``, edited in place."""

    def __init__(self, buf: bytearray, start: int, end: int) -> None:
        order = bytes(buf[start : start + 2])
        if order == b"II":
            self._order = "<"
        elif order == b"MM":
            self._order = ">"
        else:
            raise MalformedPhotoError("Exif block has no byte order")
        self._buf = buf
        self._start = start
        self.size = end - start
        if self.u16(2) != 42:
            raise MalformedPhotoError("Exif block is not TIFF")

    def has(self, offset: int, length: int) -> bool:
        return offset >= 0 and length >= 0 and offset + length <= self.size

    def _require(self, offset: int, length: int) -> None:
        if not self.has(offset, length):
            raise MalformedPhotoError("Exif offset points outside its block")

    def u16(self, offset: int) -> int:
        self._require(offset, 2)
        value: int = struct.unpack_from(
            self._order + "H", self._buf, self._start + offset
        )[0]
        return value

    def u32(self, offset: int) -> int:
        self._require(offset, 4)
        value: int = struct.unpack_from(
            self._order + "I", self._buf, self._start + offset
        )[0]
        return value

    def write(self, offset: int, data: bytes) -> None:
        self._require(offset, len(data))
        at = self._start + offset
        self._buf[at : at + len(data)] = data

    def zero_clipped(self, offset: int, length: int) -> None:
        """Zero what lies inside the block; a value outside it is not here."""
        end = min(offset + length, self.size)
        if 0 <= offset < end:
            self.write(offset, bytes(end - offset))

    def read_ifd(self, offset: int) -> tuple[list[_Entry], bool]:
        """A directory's entries, and whether its next-IFD offset is present.

        Some writers leave the next-IFD offset off a sub-directory.
        """
        count = self.u16(offset)
        table = offset + 2
        if not self.has(table, _ENTRY_SIZE * count):
            raise MalformedPhotoError("Exif directory runs past its block")
        entries = [
            _Entry(self.u16(at), self.u16(at + 2), self.u32(at + 4), at)
            for at in range(table, table + _ENTRY_SIZE * count, _ENTRY_SIZE)
        ]
        return entries, self.has(table + _ENTRY_SIZE * count, 4)

    def next_ifd(self, offset: int, entries: list[_Entry], has_next: bool) -> int:
        return self.u32(offset + 2 + _ENTRY_SIZE * len(entries)) if has_next else 0

    def value_span(self, entry: _Entry) -> tuple[int, int] | None:
        """Where an entry's value lies when it does not fit in the entry."""
        size = _TYPE_SIZES.get(entry.type)
        if size is None:
            raise MalformedPhotoError("Exif field has an unknown type")
        length = size * entry.count
        if length <= 4:
            return None
        return self.u32(entry.position + 8), length

    def pointer(self, entry: _Entry) -> int:
        if entry.type not in _POINTER_TYPES or entry.count != 1:
            raise MalformedPhotoError("Exif directory pointer has the wrong type")
        return self.u32(entry.position + 8)

    def remove_entries(
        self, offset: int, entries: list[_Entry], has_next: bool, doomed: set[int]
    ) -> None:
        """Drop entries whose position is in ``doomed``, keeping the order.

        The directory keeps its size: later entries and the next-IFD offset
        move up and the freed bytes at the end are zeroed, so no other
        offset in the block changes.
        """
        table = offset + 2
        span = _ENTRY_SIZE * len(entries) + (4 if has_next else 0)
        kept = b"".join(
            self._slice(entry.position, _ENTRY_SIZE)
            for entry in entries
            if entry.position not in doomed
        )
        tail = self._slice(table + _ENTRY_SIZE * len(entries), 4) if has_next else b""
        self.write(offset, struct.pack(self._order + "H", len(entries) - len(doomed)))
        self.write(table, (kept + tail).ljust(span, b"\x00"))

    def _slice(self, offset: int, length: int) -> bytes:
        self._require(offset, length)
        return bytes(self._buf[self._start + offset : self._start + offset + length])


def _strip_tiff(buf: bytearray, start: int, end: int) -> bool:
    """Remove the location and owner tags from the TIFF in ``buf[start:end]``.

    Returns whether anything changed.
    """
    if end - start < 8:
        return False  # too short to hold a directory
    tiff = _Tiff(buf, start, end)
    ifd0 = tiff.u32(4)
    entries0, has_next0 = tiff.read_ifd(ifd0)
    exif_ifd = next(
        (tiff.pointer(entry) for entry in entries0 if entry.tag == EXIF_IFD_TAG), None
    )
    ifd1 = tiff.next_ifd(ifd0, entries0, has_next0)

    changed = _strip_directory(tiff, ifd0, entries0, has_next0)
    done = {ifd0}

    if exif_ifd is not None and exif_ifd not in done and tiff.has(exif_ifd, 2):
        entries, has_next = tiff.read_ifd(exif_ifd)
        changed |= _strip_directory(tiff, exif_ifd, entries, has_next)
        done.add(exif_ifd)

    # IFD1 holds the thumbnail. A broken pointer to it is common and harmless:
    # no reader finds anything there either.
    if ifd1 and ifd1 not in done and tiff.has(ifd1, 2):
        try:
            entries, has_next = tiff.read_ifd(ifd1)
        except MalformedPhotoError:
            entries = []
        if entries:
            changed |= _strip_directory(tiff, ifd1, entries, has_next)

    return changed


def _strip_directory(
    tiff: _Tiff, offset: int, entries: list[_Entry], has_next: bool
) -> bool:
    doomed = [entry for entry in entries if entry.tag in REMOVED_TAGS]
    if not doomed:
        return False
    for entry in doomed:
        if entry.tag == GPS_IFD_TAG:
            _erase_gps_ifd(tiff, tiff.pointer(entry))
        span = tiff.value_span(entry)
        if span is not None:
            tiff.zero_clipped(*span)
    tiff.remove_entries(offset, entries, has_next, {entry.position for entry in doomed})
    return True


def _erase_gps_ifd(tiff: _Tiff, offset: int) -> None:
    """Zero the GPS directory and every value it points to."""
    if not tiff.has(offset, 2):
        return  # points outside the block: there is nothing to erase
    entries, has_next = tiff.read_ifd(offset)
    for entry in entries:
        span = tiff.value_span(entry)
        if span is not None:
            tiff.zero_clipped(*span)
    tiff.zero_clipped(offset, 2 + _ENTRY_SIZE * len(entries) + (4 if has_next else 0))


# --- JPEG ----------------------------------------------------------------

_EXIF_HEADER = b"Exif\x00\x00"
_XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
_XMP_EXTENSION_HEADER = b"http://ns.adobe.com/xmp/extension/\x00"
# GUID (32 ASCII hex), full length (4), offset of this part (4).
_XMP_EXTENSION_FIELDS = 40

_SOI = 0xD8
_EOI = 0xD9
_SOS = 0xDA
_APP1 = 0xE1
_COM = 0xFE
_STANDALONE_MARKERS = frozenset({0x01, *range(0xD0, 0xD8)})
# In entropy-coded data a 0xFF is followed by 0x00 (stuffing), a restart
# marker or another 0xFF (fill). Anything else is the next real marker.
_MARKER_AFTER_SCAN = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")

_EMPTY_XMP_HEAD = (
    b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF'
    b' xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/></x:xmpmeta>\n'
)
_EMPTY_XMP_TAIL = b'<?xpacket end="w"?>'


@dataclass(frozen=True, slots=True)
class _Segment:
    marker_at: int  # the marker byte
    payload_at: int  # after the two length bytes
    end: int


@dataclass(frozen=True, slots=True)
class _ExtensionPart:
    offset: int
    data: bytes
    segment: _Segment


def _strip_jpeg(data: bytes) -> bytes:
    buf = bytearray(data)
    extensions: dict[bytes, list[_ExtensionPart]] = {}
    pos = 0
    while True:
        pos = _strip_jpeg_image(buf, pos, extensions)
        # MPO files (phone photos with a gain map or depth map) carry their
        # other images straight after the first one.
        if buf[pos : pos + 3] != b"\xff\xd8\xff":
            break
    if _EXIF_HEADER in buf[pos:]:
        raise UnhandledLayoutError("Exif data after the last image")
    for parts in extensions.values():
        whole = b"".join(part.data for part in sorted(parts, key=lambda p: p.offset))
        if xmp_has_location(whole):
            for part in parts:
                _neutralize(buf, part.segment)
    return bytes(buf)


def _strip_jpeg_image(
    buf: bytearray, pos: int, extensions: dict[bytes, list[_ExtensionPart]]
) -> int:
    """Clean one JPEG image starting at ``pos``; return the offset after it."""
    n = len(buf)
    if buf[pos : pos + 2] != b"\xff\xd8":
        raise MalformedPhotoError("JPEG image does not start with SOI")
    pos += 2
    scanned = False
    while True:
        if pos < n and buf[pos] != 0xFF:
            raise MalformedPhotoError("JPEG segment marker expected")
        while pos < n and buf[pos] == 0xFF:
            pos += 1
        if pos >= n:
            if scanned:
                return n  # image data cut short after the metadata: harmless
            raise MalformedPhotoError("JPEG ends before its image data")
        marker = buf[pos]
        pos += 1
        if marker == _EOI:
            return pos
        if marker in _STANDALONE_MARKERS:
            continue
        if marker in (0x00, _SOI):
            raise MalformedPhotoError("Unexpected JPEG marker")
        if pos + 2 > n:
            raise MalformedPhotoError("JPEG segment runs past the end of the file")
        length = (buf[pos] << 8) | buf[pos + 1]
        segment = _Segment(marker_at=pos - 1, payload_at=pos + 2, end=pos + length)
        if length < 2 or segment.end > n:
            raise MalformedPhotoError("JPEG segment runs past the end of the file")
        if marker == _APP1:
            _strip_app1(buf, segment, extensions)
        pos = segment.end
        if marker == _SOS:
            scanned = True
            found = _MARKER_AFTER_SCAN.search(buf, pos)
            if found is None:
                return n
            pos = found.start()


def _strip_app1(
    buf: bytearray, segment: _Segment, extensions: dict[bytes, list[_ExtensionPart]]
) -> None:
    start, end = segment.payload_at, segment.end
    if buf.startswith(_EXIF_HEADER, start, end):
        _strip_tiff(buf, start + len(_EXIF_HEADER), end)
    elif buf.startswith(_XMP_HEADER, start, end):
        packet_at = start + len(_XMP_HEADER)
        if xmp_has_location(bytes(buf[packet_at:end])):
            _blank_xmp(buf, segment, packet_at)
    elif buf.startswith(_XMP_EXTENSION_HEADER, start, end):
        fields = start + len(_XMP_EXTENSION_HEADER)
        if end - fields < _XMP_EXTENSION_FIELDS:
            _neutralize(buf, segment)
            return
        guid = bytes(buf[fields : fields + 32])
        (offset,) = struct.unpack_from(">I", buf, fields + 36)
        part = _ExtensionPart(
            offset=offset,
            data=bytes(buf[fields + _XMP_EXTENSION_FIELDS : end]),
            segment=segment,
        )
        extensions.setdefault(guid, []).append(part)


def _blank_xmp(buf: bytearray, segment: _Segment, packet_at: int) -> None:
    """Replace an XMP packet with an empty one of the same length."""
    room = segment.end - packet_at
    padding = room - len(_EMPTY_XMP_HEAD) - len(_EMPTY_XMP_TAIL)
    if padding < 0:
        _neutralize(buf, segment)
        return
    buf[packet_at : segment.end] = _EMPTY_XMP_HEAD + b" " * padding + _EMPTY_XMP_TAIL


def _neutralize(buf: bytearray, segment: _Segment) -> None:
    """Turn a segment into a zero-filled comment of the same length."""
    buf[segment.marker_at] = _COM
    buf[segment.payload_at : segment.end] = bytes(segment.end - segment.payload_at)


# --- PNG -----------------------------------------------------------------

_PNG_SIGNATURE_LENGTH = 8
_PNG_TEXT_CHUNKS = (b"tEXt", b"zTXt", b"iTXt")
_PNG_XMP_KEYWORD = b"XML:com.adobe.xmp"
_PNG_RAW_XMP_KEYWORD = b"Raw profile type xmp"
_PNG_RAW_EXIF_KEYWORDS = (b"Raw profile type exif", b"Raw profile type APP1")
_PNG_MAX_CHUNK = 0x7FFFFFFF
# Cap on a decompressed text chunk, against zlib bombs.
_MAX_TEXT_BYTES = 16 * 1024 * 1024


def _strip_png(data: bytes) -> bytes:
    n = len(data)
    pos = _PNG_SIGNATURE_LENGTH
    parts: list[bytes] = [data[:pos]]
    changed = False
    ended = False
    while pos < n:
        if pos + 12 > n:
            raise MalformedPhotoError("PNG chunk runs past the end of the file")
        (length,) = struct.unpack_from(">I", data, pos)
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if length > _PNG_MAX_CHUNK or end > n:
            raise MalformedPhotoError("PNG chunk runs past the end of the file")
        body = data[pos + 8 : pos + 8 + length]
        original = data[pos:end]
        chunk: bytes | None = original
        if kind == b"eXIf":
            edited = bytearray(body)
            base = len(_EXIF_HEADER) if edited.startswith(_EXIF_HEADER) else 0
            if _strip_tiff(edited, base, len(edited)):
                chunk = _png_chunk(kind, bytes(edited))
        elif kind in _PNG_TEXT_CHUNKS and _png_text_has_location(kind, body):
            chunk = None
        if chunk != original:
            changed = True
        if chunk is not None:
            parts.append(chunk)
        pos = end
        if kind == b"IEND":
            ended = True
            break
    if not ended:
        raise MalformedPhotoError("PNG has no end chunk")
    if not changed:
        return data
    parts.append(data[pos:])
    return b"".join(parts)


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(kind + body)
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def _png_text_has_location(kind: bytes, body: bytes) -> bool:
    nul = body.find(b"\x00", 0, 80)
    if nul < 1:
        return False  # no keyword: not a text chunk any reader uses
    keyword = body[:nul]
    if keyword == _PNG_XMP_KEYWORD:
        packet = _png_text(kind, body[nul + 1 :])
        return packet is None or xmp_has_location(packet)
    if keyword == _PNG_RAW_XMP_KEYWORD:
        packet = _raw_profile(_png_text(kind, body[nul + 1 :]))
        return packet is None or xmp_has_location(packet)
    if keyword in _PNG_RAW_EXIF_KEYWORDS:
        profile = _raw_profile(_png_text(kind, body[nul + 1 :]))
        if profile is None:
            raise MalformedPhotoError("PNG Exif text profile could not be read")
        trial = bytearray(profile)
        base = len(_EXIF_HEADER) if trial.startswith(_EXIF_HEADER) else 0
        if _strip_tiff(trial, base, len(trial)):
            raise UnhandledLayoutError("Location in a PNG Exif text profile")
    return False


def _png_text(kind: bytes, rest: bytes) -> bytes | None:
    """The text after a chunk's keyword, or ``None`` if it cannot be read."""
    if kind == b"tEXt":
        return rest
    if kind == b"zTXt":
        return _inflate(rest[1:]) if rest[:1] == b"\x00" else None
    # iTXt: flag, method, language\0, translated keyword\0, text
    if len(rest) < 2:
        return None
    language_end = rest.find(b"\x00", 2)
    translated_end = rest.find(b"\x00", language_end + 1) if language_end >= 0 else -1
    if translated_end < 0:
        return None
    text = rest[translated_end + 1 :]
    if rest[0] == 0:
        return text
    if rest[0] == 1 and rest[1] == 0:
        return _inflate(text)
    return None


def _inflate(data: bytes) -> bytes | None:
    inflater = zlib.decompressobj()
    try:
        out = inflater.decompress(data, _MAX_TEXT_BYTES)
    except zlib.error:
        return None
    if inflater.unconsumed_tail:
        return None
    return out


def _raw_profile(text: bytes | None) -> bytes | None:
    """Decode an ImageMagick raw profile: name, length, then hex lines."""
    if text is None:
        return None
    try:
        return bytes.fromhex(b"".join(text.split(b"\n")[3:]).decode("ascii"))
    except ValueError, UnicodeDecodeError:
        return None


# --- WebP ----------------------------------------------------------------

_VP8X_XMP_FLAG = 0x04


def _strip_webp(data: bytes) -> bytes:
    n = len(data)
    if n < 12:
        raise MalformedPhotoError("WebP file is too short")
    riff_end = 8 + struct.unpack_from("<I", data, 4)[0]
    if riff_end < 12 or riff_end > n:
        raise MalformedPhotoError("WebP size runs past the end of the file")
    chunks: list[tuple[bytes, bytes]] = []
    changed = False
    pos = 12
    while pos < riff_end:
        if pos + 8 > riff_end:
            raise MalformedPhotoError("WebP chunk runs past its container")
        kind = data[pos : pos + 4]
        (size,) = struct.unpack_from("<I", data, pos + 4)
        body_end = pos + 8 + size
        if body_end > riff_end:
            raise MalformedPhotoError("WebP chunk runs past its container")
        end = min(body_end + (size & 1), riff_end)
        body = data[pos + 8 : body_end]
        chunk = data[pos:end]
        pos = end
        if kind == b"EXIF":
            edited = bytearray(body)
            base = len(_EXIF_HEADER) if edited.startswith(_EXIF_HEADER) else 0
            if _strip_tiff(edited, base, len(edited)):
                chunk = _webp_chunk(kind, bytes(edited))
                changed = True
        elif kind == b"XMP " and xmp_has_location(body):
            changed = True
            continue
        chunks.append((kind, chunk))
    if not changed:
        return data

    keep_xmp = any(kind == b"XMP " for kind, _ in chunks)
    body_parts: list[bytes] = []
    for kind, chunk in chunks:
        if kind == b"VP8X" and not keep_xmp:
            if len(chunk) < 9:
                raise MalformedPhotoError("WebP VP8X chunk is too short")
            flags = chunk[8] & ~_VP8X_XMP_FLAG
            chunk = chunk[:8] + bytes([flags]) + chunk[9:]
        body_parts.append(chunk)
    riff_body = b"".join(body_parts)
    return (
        b"RIFF"
        + struct.pack("<I", 4 + len(riff_body))
        + b"WEBP"
        + riff_body
        + data[riff_end:]
    )


def _webp_chunk(kind: bytes, body: bytes) -> bytes:
    pad = b"\x00" if len(body) & 1 else b""
    return kind + struct.pack("<I", len(body)) + body + pad


# --- Check ---------------------------------------------------------------


def _verify_clean(data: bytes) -> None:
    """Fail unless the file shows no location to Pillow or to a byte scan."""
    if XMP_LOCATION_PATTERN.search(data):
        raise UnhandledLayoutError(
            "Location XMP in a place the cleaner does not rewrite"
        )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                frames = getattr(image, "n_frames", 1) if image.format == "MPO" else 1
                for index in range(frames):
                    if index:
                        image.seek(index)
                    if _exif_has_removed_tags(image.getexif()):
                        raise UnhandledLayoutError(
                            "Location Exif in a place the cleaner does not rewrite"
                        )
    except PhotoFileError:
        raise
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


def _exif_has_removed_tags(exif: Image.Exif) -> bool:
    if any(tag in exif for tag in REMOVED_TAGS):
        return True
    if exif.get_ifd(ExifTags.IFD.GPSInfo):
        return True
    exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
    return any(tag in exif_ifd for tag in REMOVED_TAGS)
