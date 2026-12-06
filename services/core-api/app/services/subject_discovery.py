"""Which legacy subjects a signed-in viewer may discover (story-told-by D5).

Kept apart from ``services/person.py`` and ``services/legacy.py`` so both, and
``services/legacy_link.py``, can use it without an import cycle.
"""

from uuid import UUID

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models.legacy import Legacy, LegacyMember
from .story_access import ACTIVE_ROLES


def _is_active_member(viewer_id: UUID) -> ColumnElement[bool]:
    """Correlated condition on ``Legacy``: the viewer is a non-pending member."""
    return exists().where(
        LegacyMember.legacy_id == Legacy.id,
        LegacyMember.user_id == viewer_id,
        LegacyMember.role.in_(ACTIVE_ROLES),
    )


def legacy_known_to(viewer_id: UUID | None) -> ColumnElement[bool]:
    """Condition on ``Legacy``: the viewer may see the legacy and its name.

    A public legacy, or one the viewer is an active (non-pending) member of; an
    anonymous viewer knows public legacies only. Narrower than
    ``subject_discoverable_by``: subject discovery shares a subject's name for
    matching, not that a story belongs to a private legacy, so it does not count
    here. Used where a legacy's name reaches a response through another object,
    such as a story's teller byline (story-told-by D8).
    """
    if viewer_id is None:
        return Legacy.visibility == "public"
    return or_(Legacy.visibility == "public", _is_active_member(viewer_id))


def subject_discoverable_by(viewer_id: UUID) -> ColumnElement[bool]:
    """Condition on ``Legacy``: the viewer may match the legacy's subject.

    The one definition of a discoverable subject association (story-told-by
    design D5). A signed-in viewer discovers a legacy's subject through a
    public legacy, a private legacy they are an active member of, or a private
    legacy whose manager enabled subject discovery. Discovery shares only the
    subject's name and years; it grants no access to stories or files.

    Matching, ``legacy_count``, creation with a ``person_id`` and related
    legacy targets all use it, so an association hidden here is hidden
    everywhere, even for a person shared by two legacies.
    """
    return or_(
        Legacy.visibility == "public",
        Legacy.subject_discovery_enabled.is_(True),
        _is_active_member(viewer_id),
    )


async def is_discoverable_subject(
    db: AsyncSession, viewer_id: UUID, person_id: UUID
) -> bool:
    """Whether the person is the subject of a legacy the viewer may discover.

    A person who is no legacy's subject, or whose every legacy is hidden from
    the viewer, answers False, the same as an unknown identifier.
    """
    stmt = select(
        exists().where(
            Legacy.person_id == person_id,
            subject_discoverable_by(viewer_id),
        )
    )
    return bool((await db.execute(stmt)).scalar())


async def is_discoverable_legacy(
    db: AsyncSession, viewer_id: UUID, legacy_id: UUID
) -> bool:
    """Whether the viewer may discover this legacy's subject association.

    Used where a caller names another legacy about the same person (a link
    request target), so a hidden legacy answers as an unknown one.
    """
    stmt = select(
        exists().where(Legacy.id == legacy_id, subject_discoverable_by(viewer_id))
    )
    return bool((await db.execute(stmt)).scalar())
