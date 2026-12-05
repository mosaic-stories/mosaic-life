"""World sync cursors (``world-api-foundation`` design D5, task 8.3).

A cursor is the caller's position in one legacy's change log. It is Fernet
encrypted (AES-128-CBC + HMAC) so a caller cannot read the counter out of it,
forge one, or reuse another member's. The payload carries the legacy, the user,
the legacy's ``world_heads.version`` and the ``include`` setting it was issued
for; the key is derived from the session secret, so rotating that secret
invalidates every cursor (each client then costs one full snapshot).

The version is written zero-padded to a fixed width, so the ciphertext length
does not move as a legacy's counter grows.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config.settings import get_settings

# Fixed context label: the same session secret derives other keys elsewhere.
_KEY_CONTEXT = b"mosaic-life/world-cursor/v1"
_VERSION_WIDTH = 16


@dataclass(frozen=True)
class WorldCursor:
    """A decoded cursor."""

    legacy_id: UUID
    user_id: UUID
    version: int
    include_disputed: bool
    # The view digest at that version; set on stream event ids only.
    digest: str | None = None


@lru_cache(maxsize=8)
def _fernet_for(secret: str) -> Fernet:
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=_KEY_CONTEXT
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def _fernet() -> Fernet:
    return _fernet_for(get_settings().session_secret_key)


def encode_cursor(
    *,
    legacy_id: UUID,
    user_id: UUID,
    version: int,
    include_disputed: bool,
    digest: str | None = None,
) -> str:
    """The opaque cursor for a caller at *version* of a legacy's change log.

    Event ids also carry the caller's view *digest* at that version, so a
    reconnecting stream can tell whether the view changed while it was away.
    """
    payload: dict[str, str | int] = {
        "l": str(legacy_id),
        "u": str(user_id),
        "v": str(version).zfill(_VERSION_WIDTH),
        "d": 1 if include_disputed else 0,
    }
    if digest is not None:
        payload["g"] = digest
    token = _fernet().encrypt(json.dumps(payload, separators=(",", ":")).encode())
    return token.decode("ascii")


def decode_cursor(token: str, *, legacy_id: UUID, user_id: UUID) -> WorldCursor | None:
    """The cursor, or ``None`` when it is unusable.

    Unusable means: not issued by this service (garbage, tampered or issued
    under another secret), or issued to another user or for another legacy.
    Callers answer a full snapshot for ``None``; the reason is never revealed.
    """
    try:
        raw = _fernet().decrypt(token.encode("ascii"))
        data = json.loads(raw)
        cursor = WorldCursor(
            legacy_id=UUID(data["l"]),
            user_id=UUID(data["u"]),
            version=int(data["v"]),
            include_disputed=bool(data["d"]),
            digest=str(data["g"]) if "g" in data else None,
        )
    except (InvalidToken, ValueError, KeyError, TypeError, UnicodeError):  # fmt: skip
        return None
    if cursor.legacy_id != legacy_id or cursor.user_id != user_id or cursor.version < 0:
        return None
    return cursor
