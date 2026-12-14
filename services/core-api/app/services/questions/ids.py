"""Stable question keys (design D2).

A key is ``q_`` followed by the first 20 characters of the lowercase,
unpadded RFC 4648 base32 encoding of ``sha256(legacy_id|lens|rule|subject)``,
where ``subject`` is the entity's node id for entity rules, the photo's media
id for ``photo_untold``, the starter id for starters, and empty for rules that
name neither. ``lens`` is the question's
own lens (``house`` for house rules, the starter's lens or empty for starters),
never the lens the caller asked for, so a question keeps its key across
requests. A starter uses the rule name ``starter``.

The key is the same for every member, stays while the gap exists, and does not
reveal the entity or photo (the node or media id is hashed, never included). 20 base32
characters are 100 bits; with the prefix the key is 22 characters, inside the
32-character ``question_responses.question_key`` column.
"""

from __future__ import annotations

import base64
import hashlib
from uuid import UUID

KEY_PREFIX = "q_"
KEY_DIGEST_CHARS = 20
STARTER_RULE = "starter"
HOUSE_LENS = "house"


def question_key(
    legacy_id: UUID,
    *,
    lens: str | None,
    rule: str,
    subject: UUID | str | None = None,
) -> str:
    """The key for a question; ``subject`` is a node id, a starter id or None."""
    material = f"{legacy_id}|{lens or ''}|{rule}|{subject if subject else ''}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return KEY_PREFIX + encoded[:KEY_DIGEST_CHARS]


def gap_key(legacy_id: UUID, rule: str, subject: UUID | None) -> str:
    """Key of a house-rule gap question.

    ``subject`` is what the gap concerns: the entity's node id, the photo's
    media id for ``photo_untold``, or None for a rule that names neither.
    """
    return question_key(legacy_id, lens=HOUSE_LENS, rule=rule, subject=subject)


def starter_key(legacy_id: UUID, starter_id: str, lens: str | None) -> str:
    """Key of a starter question (``lens`` is the starter's own lens)."""
    return question_key(legacy_id, lens=lens, rule=STARTER_RULE, subject=starter_id)
