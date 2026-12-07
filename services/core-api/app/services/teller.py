"""Story tellers: who a caller may see and name, and how a teller is shown.

Implements the ``story-told-by`` OpenSpec change (design D4, D5, D7, D8;
``story-tellers`` and ``person-records`` specs):

* ``visible_people`` is the one answer to "which people can this caller see in
  this legacy"; person search, the teller choice validation and the World
  ``listPeople`` read all use it.
* ``resolve_teller`` applies an author's teller choice to a story. It does not
  commit or note World changes: the caller owns the transaction, so a capture
  can preset a draft's teller inside its own, and notes the change beside its
  other story notes (``story.created`` on create; ``note_story_fanout(...,
  "story.updated")`` when ``teller_person_id`` changed on update, design D9).
* ``teller_identities`` and ``teller_views`` resolve tellers' kinds and display
  names for many stories in one query.

Status codes raised by ``resolve_teller``: 403 when the caller is not the
story's author; 422 for every refused choice (an unknown or invisible person,
which answer alike; a legacy that is not one of the story's; a user who is not
a non-pending member of the story's legacies; a member who removed their name
from this story; and a person without an account named without a
confirmation). A refused choice leaves the story unchanged and creates no
person record.

``remove_own_name`` is the one teller write a non-author may make (design D3;
``story-access`` "Author-only editing"): a member named as teller clears their
own name. It answers 404 for a missing story or another author's draft and 403
for any other story the caller cannot read (the story read gate), and 403 when
the caller is the author or is not the story's teller.

``notify_named_tellers`` is the one place the ``story_teller_named`` notice is
decided. Story writes (create, update, publish) and membership or link grants
call it after they commit.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, cast
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import (
    Integer,
    Select,
    and_,
    delete,
    false,
    literal_column,
    or_,
    select,
    union,
    union_all,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..models.associations import MediaPerson, StoryLegacy
from ..models.knowledge_graph import KgNode
from ..models.legacy import Legacy, LegacyMember
from ..models.legacy_link import LegacyLink
from ..models.media import Media
from ..models.person import Person
from ..models.notification import Notification
from ..models.story import Story
from ..models.story_attachment import StoryAttachment
from ..models.story_teller_decline import StoryTellerDecline
from ..models.user import User
from ..observability.metrics import PERSONS_REMOVED, STORY_TELLER_CHANGES
from ..schemas.teller import (
    MemberTellerChoice,
    NewTellerChoice,
    PersonTellerChoice,
    SubjectTellerChoice,
    TellerChoice,
    TellerConfirmation,
    TellerResponse,
)
from . import notification as notification_service
from .knowledge_read import KnowledgeAccess, readable_story_filters
from .legacy import ROLE_LEVELS
from .media_access import in_legacy_gallery, readable_media_filters
from .story_access import (
    ACTIVE_ROLES,
    can_read_story,
    link_shares_story,
    require_story_read_access,
)
from .subject_discovery import legacy_known_to
from .world_changes import note_story_fanout

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.teller")

PersonKind = Literal["subject", "member", "person"]


@dataclass(frozen=True)
class VisiblePerson:
    """One person a caller can see in a legacy.

    ``subject`` is the legacy's subject (``person_id`` set; ``user_id`` set
    when the subject is linked to an account). ``member`` is a non-pending
    member (``user_id`` set; ``person_id`` set once they have a person record).
    ``person`` is a person without an account (``person_id`` set).
    """

    kind: PersonKind
    name: str
    person_id: UUID | None = None
    user_id: UUID | None = None


def _sort_key(person: VisiblePerson) -> tuple[str, str]:
    return (person.name.casefold(), str(person.person_id or person.user_id))


async def _caller_role(db: AsyncSession, caller: UUID, legacy_id: UUID) -> str | None:
    role = (
        await db.execute(
            select(LegacyMember.role).where(
                LegacyMember.legacy_id == legacy_id,
                LegacyMember.user_id == caller,
            )
        )
    ).scalar_one_or_none()
    return role if role in ACTIVE_ROLES else None


async def visible_people(
    db: AsyncSession, caller: UUID, legacy_id: UUID
) -> list[VisiblePerson]:
    """The people ``caller`` can see in ``legacy_id``, sorted by name then id.

    That is the legacy's subject, its non-pending members, and persons without
    an account who are:

    * the teller of a story the caller can read in the legacy
      (``readable_story_filters``, drafts author-only);
    * tagged in a photo of the legacy (its gallery, or attached to one of its
      stories) that the caller can see (``readable_media_filters``);
    * created by the caller.

    A caller who is not an active member of the legacy sees no one. The list
    is the same whatever the caller's role; callers that narrow it by role
    (person search, ``listPeople``) do so themselves.
    """
    role = await _caller_role(db, caller, legacy_id)
    if role is None:
        return []
    access = KnowledgeAccess(
        user_id=caller,
        legacy_id=legacy_id,
        role=role,
        can_review=ROLE_LEVELS.get(role, 0) >= ROLE_LEVELS["advocate"],
    )

    found: list[VisiblePerson] = []

    subject = (
        await db.execute(
            select(Person.id, Person.user_id, Legacy.name)
            .join(Legacy, Legacy.person_id == Person.id)
            .where(Legacy.id == legacy_id)
        )
    ).one_or_none()
    subject_id: UUID | None = None
    if subject is not None:
        subject_id = subject.id
        # A subject's display name is the legacy's name (design D8).
        found.append(
            VisiblePerson(
                kind="subject",
                name=subject.name,
                person_id=subject.id,
                user_id=subject.user_id,
            )
        )

    members = await db.execute(
        select(User.id, User.name, Person.id.label("person_id"))
        .join(LegacyMember, LegacyMember.user_id == User.id)
        .outerjoin(Person, Person.user_id == User.id)
        .where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.role.in_(ACTIVE_ROLES),
        )
    )
    for user_id, name, person_id in members.all():
        if person_id is not None and person_id == subject_id:
            continue  # the subject is listed once, as the subject
        found.append(
            VisiblePerson(
                kind="member", name=name, person_id=person_id, user_id=user_id
            )
        )

    tellers = (
        select(Story.teller_person_id.label("person_id"))
        .join(
            StoryLegacy,
            and_(
                StoryLegacy.story_id == Story.id,
                StoryLegacy.legacy_id == legacy_id,
            ),
        )
        .where(Story.teller_person_id.is_not(None), *readable_story_filters(access))
    )
    on_legacy_story = (
        select(StoryAttachment.media_id)
        .join(StoryLegacy, StoryLegacy.story_id == StoryAttachment.story_id)
        .where(
            StoryAttachment.media_id == Media.id,
            StoryLegacy.legacy_id == legacy_id,
        )
        .correlate(Media)
        .exists()
    )
    tagged = (
        select(MediaPerson.person_id.label("person_id"))
        .join(Media, Media.id == MediaPerson.media_id)
        .where(
            or_(in_legacy_gallery(legacy_id), on_legacy_story),
            *readable_media_filters(access),
        )
    )
    created = select(Person.id.label("person_id")).where(
        Person.created_by_user_id == caller
    )
    used = union(tellers, tagged, created).subquery()

    others = await db.execute(
        select(Person.id, Person.canonical_name)
        .join(used, used.c.person_id == Person.id)
        .where(Person.user_id.is_(None))
    )
    for person_id, name in others.all():
        if person_id == subject_id:
            continue
        found.append(VisiblePerson(kind="person", name=name, person_id=person_id))

    return sorted(found, key=_sort_key)


# --- Removing a person nothing uses (design D6) -----------------------------

# Every column that makes a person record "used". This is the one list: a later
# change that references ``persons`` adds its column here, with a test in
# ``tests/test_person_removal.py``. A record linked to an account
# (``persons.user_id``) is also kept; account deletion handles it
# (``remove_account_person``).
# ``legacy_links.person_id`` cascades on delete, so a link would vanish with
# the record; it counts as a use even though its legacies normally do too.
PERSON_USES = (
    Legacy.person_id,  # a legacy's subject
    KgNode.person_id,  # backs a knowledge entity
    MediaPerson.person_id,  # tagged in a photo
    Story.teller_person_id,  # a story's teller
    LegacyLink.person_id,  # two legacies linked through this subject
)


PersonRemovalReason = Literal["unused", "account_deleted"]


async def remove_unused_person(
    db: AsyncSession,
    person_id: UUID | None,
    *,
    reason: PersonRemovalReason = "unused",
) -> bool:
    """Delete ``person_id`` when nothing uses it; return whether it was deleted.

    Call it in the transaction that removed a use (story delete, teller change
    or removal, photo untag, media delete, account deletion), after that write;
    it flushes first so the check sees it. It does not commit. ``reason``
    labels the metric and log: ``account_deleted`` when the last use went with
    a deleted account's content.

    The record is kept when it is linked to an account or appears in any
    ``PERSON_USES`` column. A record with no uses is on no story and in no
    legacy, so no member's World view holds it and nothing is noted. The row
    is locked before the check, so a concurrent tag or naming either lands
    first (and the record is kept) or fails its foreign key after the delete,
    instead of being silently cascaded away.
    """
    if person_id is None:
        return False
    with tracer.start_as_current_span("person.remove_unused") as span:
        span.set_attribute("person_id", str(person_id))
        await db.flush()
        person = (
            await db.execute(
                select(Person).where(Person.id == person_id).with_for_update()
            )
        ).scalar_one_or_none()
        if person is None:
            span.set_attribute("outcome", "missing")
            return False
        if person.user_id is not None:
            span.set_attribute("outcome", "linked")
            return False
        used = (
            await db.execute(
                select(
                    or_(
                        *(
                            select(column).where(column == person_id).exists()
                            for column in PERSON_USES
                        )
                    )
                )
            )
        ).scalar_one()
        if used:
            span.set_attribute("outcome", "used")
            return False

        await db.delete(person)
        await db.flush()
        span.set_attribute("outcome", "removed")
        _count_removal(person_id, reason)
        return True


def _count_removal(person_id: UUID, reason: PersonRemovalReason) -> None:
    """Count and log a removed record. Never log names."""
    PERSONS_REMOVED.labels(reason=reason).inc()
    logger.info(
        "person.removed",
        extra={"person_id": str(person_id), "reason": reason},
    )


# --- Account deletion (design D6, (a)) --------------------------------------


async def account_person_uses(
    db: AsyncSession, user_id: UUID, legacy_ids: Iterable[UUID]
) -> set[UUID]:
    """Person records the account's own content uses.

    Read before the account row goes: the tellers of its stories, the people
    tagged on its media and the subjects of ``legacy_ids`` (the legacies the
    account created). The users foreign keys remove all of those uses in bulk,
    so ``remove_unused_person`` is called for each afterwards.
    """
    found: set[UUID] = set()
    queries: list[Select[Any]] = [
        select(Story.teller_person_id).where(
            Story.author_id == user_id, Story.teller_person_id.is_not(None)
        ),
        select(MediaPerson.person_id)
        .join(Media, Media.id == MediaPerson.media_id)
        .where(Media.owner_id == user_id),
    ]
    legacy_ids = list(legacy_ids)
    if legacy_ids:
        queries.append(select(Legacy.person_id).where(Legacy.id.in_(legacy_ids)))
    for query in queries:
        found.update(pid for pid in (await db.execute(query)).scalars() if pid)
    return found


async def remove_account_person(db: AsyncSession, person_id: UUID | None) -> str:
    """Remove a deleted account's linked person record (design D6, (a)).

    Call it in the account deletion's transaction after the account row is
    deleted and flushed (its own stories and the legacies it created are gone
    by then), with the id of the record that was linked to the account. It
    does not commit. Returns the outcome: ``none``, ``unlinked`` or
    ``removed``.

    * If the record is still a legacy's subject it is kept and unlinked
      (``user_id`` null): the legacy keeps its subject, now a person without an
      account. Stories naming it keep it as their teller.
    * Otherwise it is deleted. Every story that named it as teller has no
      teller; the teller and its confirmation are cleared explicitly (the
      foreign key only nulls ``teller_person_id``, and SQLite may not enforce
      it), and so are its photo tags.

    Either way how the record is shown changes, so ``story.updated`` is noted
    (with the story's evidence) in every legacy of every story naming it. The
    statements here are bulk ones the World tripwire cannot see;
    ``tests/test_account_deletion_person.py`` covers them directly.
    """
    if person_id is None:
        return "none"
    with tracer.start_as_current_span("person.remove_account") as span:
        span.set_attribute("person_id", str(person_id))
        story_ids = (
            (
                await db.execute(
                    select(Story.id)
                    .where(Story.teller_person_id == person_id)
                    .order_by(Story.id)
                )
            )
            .scalars()
            .all()
        )
        span.set_attribute("story_count", len(story_ids))
        for story_id in story_ids:
            await note_story_fanout(
                db, story_id, await _story_legacy_ids(db, story_id), "story.updated"
            )

        is_subject = (
            await db.execute(
                select(Legacy.id).where(Legacy.person_id == person_id).limit(1)
            )
        ).scalar_one_or_none() is not None
        if is_subject:
            await db.execute(
                update(Person).where(Person.id == person_id).values(user_id=None)
            )
            span.set_attribute("outcome", "unlinked")
            logger.info("person.unlinked", extra={"person_id": str(person_id)})
            return "unlinked"

        if story_ids:
            await db.execute(
                update(Story)
                .where(Story.teller_person_id == person_id)
                .values(
                    teller_person_id=None,
                    teller_confirmation=None,
                    teller_confirmed_by=None,
                    teller_confirmed_at=None,
                )
            )
        await db.execute(delete(MediaPerson).where(MediaPerson.person_id == person_id))
        await db.execute(delete(Person).where(Person.id == person_id))
        span.set_attribute("outcome", "removed")
        _count_removal(person_id, "account_deleted")
        return "removed"


# --- Naming a teller (design D4, D7) ---------------------------------------

_UNKNOWN_TELLER = "Unknown teller"
_NOT_A_MEMBER = "The teller must be a member of one of the story's legacies"
_NOT_STORY_LEGACY = "The teller's legacy must be one of the story's legacies"
_DECLINED = "This member removed their name from this story"
_CONFIRMATION_REQUIRED = (
    "A confirmation is required to name a person without an account"
)


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


async def _story_legacy_ids(db: AsyncSession, story_id: UUID) -> list[UUID]:
    """The story's legacies, primary first, then by position."""
    rows = await db.execute(
        select(StoryLegacy.legacy_id)
        .where(StoryLegacy.story_id == story_id)
        .order_by(
            (StoryLegacy.role != "primary"), StoryLegacy.position, StoryLegacy.legacy_id
        )
    )
    return list(rows.scalars().all())


async def _visible_in(
    db: AsyncSession, caller: UUID, legacy_ids: Iterable[UUID]
) -> list[VisiblePerson]:
    found: list[VisiblePerson] = []
    for legacy_id in legacy_ids:
        found.extend(await visible_people(db, caller, legacy_id))
    return found


async def _has_declined(db: AsyncSession, story_id: UUID, user_id: UUID) -> bool:
    row = await db.execute(
        select(StoryTellerDecline.user_id).where(
            StoryTellerDecline.story_id == story_id,
            StoryTellerDecline.user_id == user_id,
        )
    )
    return row.scalar_one_or_none() is not None


async def member_person(db: AsyncSession, user_id: UUID, created_by: UUID) -> Person:
    """The member's linked person record, created on first need (design D2).

    The record's ``canonical_name`` is the member's name at creation; display
    always reads the member's current name. Idempotent: a member has at most
    one linked record (``uq_persons_user_id``), and a concurrent creation is
    resolved by reading the winner's row.
    """
    existing = (
        await db.execute(select(Person).where(Person.user_id == user_id))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    user = await db.get(User, user_id)
    if user is None:
        raise _refuse(_NOT_A_MEMBER)
    person = Person(
        canonical_name=user.name[:200],
        user_id=user_id,
        created_by_user_id=created_by,
    )
    try:
        async with db.begin_nested():
            db.add(person)
            await db.flush()
    except IntegrityError:
        # Another request linked this member first; use its record.
        return (
            await db.execute(select(Person).where(Person.user_id == user_id))
        ).scalar_one()
    return person


async def _choose_person(
    db: AsyncSession,
    story: Story,
    author_id: UUID,
    choice: SubjectTellerChoice | MemberTellerChoice | PersonTellerChoice,
) -> Person:
    """The existing (or member's linked) person the choice names, or 422."""
    legacy_ids = await _story_legacy_ids(db, story.id)

    if isinstance(choice, SubjectTellerChoice):
        if choice.legacy_id not in legacy_ids:
            raise _refuse(_NOT_STORY_LEGACY)
        subject = next(
            (
                p
                for p in await visible_people(db, author_id, choice.legacy_id)
                if p.kind == "subject"
            ),
            None,
        )
        if subject is None or subject.person_id is None:
            # The author is not an active member there, or there is no subject.
            raise _refuse(_NOT_STORY_LEGACY)
        person = await db.get(Person, subject.person_id)
        if person is None:  # pragma: no cover - the row was just read
            raise _refuse(_UNKNOWN_TELLER)
        return person

    visible = await _visible_in(db, author_id, legacy_ids)

    if isinstance(choice, MemberTellerChoice):
        # A member who is also a legacy's subject is listed as the subject.
        # Accepting any subject linked to this user is safe: the subject is
        # nameable anyway, and both paths resolve to the same linked record.
        if not any(
            p.user_id == choice.user_id and p.kind in ("member", "subject")
            for p in visible
        ):
            raise _refuse(_NOT_A_MEMBER)
        # Refuse before creating the member's record, so a refusal writes nothing.
        if await _has_declined(db, story.id, choice.user_id):
            raise _refuse(_DECLINED)
        return await member_person(db, choice.user_id, author_id)

    # PersonTellerChoice: any person the author can see in the story's
    # legacies. An invisible person answers exactly as an unknown one.
    if not any(p.person_id == choice.person_id for p in visible):
        raise _refuse(_UNKNOWN_TELLER)
    person = await db.get(Person, choice.person_id)
    if person is None:  # pragma: no cover - the row was just read
        raise _refuse(_UNKNOWN_TELLER)
    return person


def _clear_confirmation(story: Story) -> None:
    story.teller_confirmation = None
    story.teller_confirmed_by = None
    story.teller_confirmed_at = None


def _record_change(
    story: Story,
    author_id: UUID,
    kind: str,
    confirmation: str | None,
    *,
    count: bool = True,
) -> None:
    """Count a teller change (``count``) and log the write. Never log names."""
    if count:
        STORY_TELLER_CHANGES.labels(kind=kind, actor="author").inc()
    logger.info(
        "story.teller_set",
        extra={
            "story_id": str(story.id),
            "user_id": str(author_id),
            "teller_kind": kind,
            "confirmation": confirmation,
        },
    )


async def resolve_teller(
    db: AsyncSession,
    story: Story,
    author_id: UUID,
    choice: TellerChoice | None,
) -> Person | None:
    """Apply the author's teller ``choice`` to ``story``; return the teller.

    ``None`` clears the teller (the author told it). Otherwise the choice must
    name someone the author may name (``story-tellers`` spec): the subject of
    one of the story's legacies, a non-pending member of one of them, a person
    the author can see there (``visible_people``), or a new person, which is
    created with ``created_by_user_id = author_id``. A member is named through
    their linked person record, created the first time they are named.

    Naming a person without an account, including a legacy subject without
    one, requires a confirmation (design D4). It is stored with who gave it and
    when, and cleared whenever the teller changes or is cleared. Re-sending the
    current teller without a confirmation keeps the stored one; sending a
    different confirmation replaces it.

    Naming grants nothing: no membership, read or write access changes.

    The story must be flushed with its legacy associations. This sets
    ``story.teller_person_id`` and the confirmation fields, and removes the
    previous teller's record when nothing else uses it
    (``remove_unused_person``, design D6). It does not commit, note World
    changes, or notify. A
    caller that changes ``teller_person_id`` on an existing story must note
    ``note_story_fanout(..., "story.updated")`` for the story's legacies
    before committing (design D9); the confirmation is not in the snapshot.

    Raises:
        HTTPException: 403 if ``author_id`` is not the story's author; 422 for
            a refused choice (see the module docstring).
    """
    kind = "cleared" if choice is None else choice.kind
    with tracer.start_as_current_span("story.teller.set") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("teller_kind", kind)

        if story.author_id != author_id:
            raise HTTPException(
                status_code=403, detail="Only the author can set the teller"
            )

        previous_id = story.teller_person_id
        previous_confirmation = story.teller_confirmation

        if choice is None:
            story.teller_person_id = None
            _clear_confirmation(story)
            if previous_id is not None:
                _record_change(story, author_id, kind, None)
                await remove_unused_person(db, previous_id)
            return None

        confirmation: TellerConfirmation | None = None
        if isinstance(choice, NewTellerChoice):
            person = Person(canonical_name=choice.name, created_by_user_id=author_id)
            db.add(person)
            await db.flush()
            confirmation = choice.confirmation
        else:
            person = await _choose_person(db, story, author_id, choice)
            if person.user_id is not None:
                # A subject linked to an account, or reached by person_id.
                if not isinstance(choice, MemberTellerChoice) and (
                    await _has_declined(db, story.id, person.user_id)
                ):
                    raise _refuse(_DECLINED)
            else:
                # A MemberTellerChoice always yields a linked record.
                confirmation = (
                    None
                    if isinstance(choice, MemberTellerChoice)
                    else choice.confirmation
                )
                if confirmation is None:
                    if person.id != previous_id or previous_confirmation is None:
                        raise _refuse(_CONFIRMATION_REQUIRED)
                    # Unchanged teller: keep the stored confirmation.
                    confirmation = cast(TellerConfirmation, previous_confirmation)

        changed = person.id != previous_id
        if changed or confirmation != previous_confirmation:
            story.teller_person_id = person.id
            if confirmation is None:
                _clear_confirmation(story)
            else:
                story.teller_confirmation = confirmation
                story.teller_confirmed_by = author_id
                story.teller_confirmed_at = datetime.now(timezone.utc)
            _record_change(story, author_id, kind, confirmation, count=changed)
            if changed:
                await remove_unused_person(db, previous_id)
            # Hook (task 4.2): notify a named member once the story is readable.
        return person


# --- A named member removes their name (design D3) --------------------------


async def _record_decline(db: AsyncSession, story_id: UUID, user_id: UUID) -> bool:
    """Insert the member's decline; return False when it was already recorded.

    ``INSERT ... ON CONFLICT DO NOTHING`` on the (story_id, user_id) key, so a
    retry or a concurrent request records one row, and only the request that
    inserted it goes on to notify the author.
    """
    insert = (
        postgresql.insert
        if db.get_bind().dialect.name == "postgresql"
        else sqlite.insert
    )
    inserted = await db.execute(
        insert(StoryTellerDecline)
        .values(story_id=story_id, user_id=user_id)
        .on_conflict_do_nothing(index_elements=["story_id", "user_id"])
        .returning(StoryTellerDecline.user_id)
    )
    return inserted.scalar_one_or_none() is not None


def _story_link(story: Story) -> str | None:
    """The story's page, under its primary legacy (else its first)."""
    if not story.legacy_associations:
        return None
    primary = next(
        (a for a in story.legacy_associations if a.role == "primary"),
        story.legacy_associations[0],
    )
    return f"/legacy/{primary.legacy_id}/story/{story.id}"


async def remove_own_name(db: AsyncSession, story_id: UUID, user_id: UUID) -> None:
    """Clear the teller of ``story_id`` when ``user_id`` is that teller.

    The named member must be able to read the story (``story-access``: 404 for
    a missing story or another author's draft, 403 otherwise). The author is
    refused (403): they change the teller through the story's update. Any
    other caller who is not the story's teller is refused (403), including
    when the story has no teller.

    Removing the name clears the teller and its confirmation and nothing else
    (``updated_at`` included), records the decline so the author cannot name
    this member on this story again, notes ``story.updated`` for the story's
    legacies (design D9) and notifies the author (``story_teller_removed``).
    All of it commits once.

    Idempotent: a caller who already removed their name gets the same success
    without a second write or notice.
    """
    with tracer.start_as_current_span("story.teller.remove") as span:
        span.set_attribute("story_id", str(story_id))

        story = await require_story_read_access(db, story_id, user_id)

        if story.author_id == user_id:
            span.set_attribute("outcome", "author")
            raise HTTPException(
                status_code=403,
                detail="The author changes the teller by editing the story",
            )

        teller_user_id: UUID | None = None
        if story.teller_person_id is not None:
            teller_user_id = (
                await db.execute(
                    select(Person.user_id).where(Person.id == story.teller_person_id)
                )
            ).scalar_one_or_none()

        if teller_user_id != user_id:
            if await _has_declined(db, story.id, user_id):
                # Already removed (a retry): nothing left to do.
                span.set_attribute("outcome", "already_removed")
                return
            span.set_attribute("outcome", "not_teller")
            raise HTTPException(
                status_code=403,
                detail="Only the story's named teller can remove their name",
            )

        first_decline = await _record_decline(db, story.id, user_id)
        previous_id = story.teller_person_id
        story.teller_person_id = None
        _clear_confirmation(story)
        # The teller change reaches the snapshot through the story (design D9).
        await note_story_fanout(
            db,
            story.id,
            {assoc.legacy_id for assoc in story.legacy_associations},
            "story.updated",
        )
        # The member's linked record has a user_id, so this keeps it; it goes
        # through the shared path so the rule lives in one place.
        await remove_unused_person(db, previous_id)

        STORY_TELLER_CHANGES.labels(kind="cleared", actor="teller").inc()
        logger.info(
            "story.teller_removed",
            extra={"story_id": str(story.id), "user_id": str(user_id)},
        )
        span.set_attribute("outcome", "removed")

        if not first_decline:
            # A concurrent request recorded the decline and notifies the author.
            await db.commit()
            return

        member = await db.get(User, user_id)
        member_name = (member.name or member.username) if member else "Someone"
        # create_notification commits the whole unit: the cleared teller, the
        # decline, the World notes and the notice.
        await notification_service.create_notification(
            db=db,
            user_id=story.author_id,
            notification_type="story_teller_removed",
            title="Name removed",
            message=f'{member_name} removed their name as teller of "{story.title}"',
            link=_story_link(story),
            actor_id=user_id,
            resource_type="story",
            resource_id=story.id,
        )


# --- Telling a member they were named (design D3) ---------------------------

# The notice's copy lives here and nowhere else (the owner reviews it).
STORY_TELLER_NAMED = "story_teller_named"
NAMED_NOTICE_TITLE = "You were named as a teller"
NAMED_NOTICE_MESSAGE = (
    "{author} shared a story and named you as the one who told it. "
    "You can remove your name from it at any time."
)
_UNKNOWN_AUTHOR = "Someone"


async def _story_links(
    db: AsyncSession, pairs: Sequence[tuple[UUID, UUID]]
) -> dict[tuple[UUID, UUID], str]:
    """Each (story, recipient)'s link to the story's page. One query.

    Only under a legacy the recipient may know, so the link never carries a
    private legacy they are not a member of:

    1. the first of the story's legacies they know (public, or one they are an
       active member of, as ``legacy_known_to``), the primary first;
    2. else a legacy of their own (active member) that an active link joins to
       one of the story's legacies and that the story side shares the story
       with (``link_shares_story``, the link rule of ``story_readable_by``):
       the legacy through which they read a link-shared story.

    A pair with neither has no entry, and its notice carries no link.
    """
    story_ids = list({story_id for story_id, _ in pairs})
    member_ids = list({member_id for _, member_id in pairs})
    if not story_ids:
        return {}
    is_primary = (StoryLegacy.role == "primary").label("is_primary")
    # The story's own legacies; a public one is known to every recipient
    # (``member_id`` NULL when none of them is a member).
    own = (
        select(
            StoryLegacy.story_id,
            LegacyMember.user_id.label("member_id"),
            StoryLegacy.legacy_id,
            literal_column("0", Integer).label("tier"),
            (Legacy.visibility == "public").label("is_public"),
            is_primary,
            StoryLegacy.position,
        )
        .join(Legacy, Legacy.id == StoryLegacy.legacy_id)
        .outerjoin(
            LegacyMember,
            and_(
                LegacyMember.legacy_id == StoryLegacy.legacy_id,
                LegacyMember.user_id.in_(member_ids),
                LegacyMember.role.in_(ACTIVE_ROLES),
            ),
        )
        .where(StoryLegacy.story_id.in_(story_ids))
    )
    # The recipients' own legacies a link shares the story with.
    story_legacy = aliased(StoryLegacy)
    member = aliased(LegacyMember)
    link = aliased(LegacyLink)
    via_link = select(
        story_legacy.story_id,
        member.user_id,
        member.legacy_id,
        literal_column("1", Integer),
        false(),
        story_legacy.role == "primary",
        story_legacy.position,
    ).where(
        story_legacy.story_id.in_(story_ids),
        member.user_id.in_(member_ids),
        member.role.in_(ACTIVE_ROLES),
        link_shares_story(member, link, story_legacy, story_legacy.story_id),
    )
    rows = (await db.execute(union_all(own, via_link))).all()

    # Best first: tier, then the story legacy's primary flag and position.
    ranked = sorted(
        rows,
        key=lambda r: (r.tier, not r.is_primary, r.position, str(r.legacy_id)),
    )
    wanted = set(pairs)
    links: dict[tuple[UUID, UUID], str] = {}
    for row in ranked:
        if row.is_public:
            recipients = [m for s, m in wanted if s == row.story_id]
        elif row.member_id is not None:
            recipients = [row.member_id]
        else:
            continue
        for member_id in recipients:
            key = (row.story_id, member_id)
            if key in wanted:
                links.setdefault(key, f"/legacy/{row.legacy_id}/story/{row.story_id}")
    return links


async def notify_named_tellers(
    db: AsyncSession,
    *,
    story_ids: Iterable[UUID] | None = None,
    legacy_ids: Iterable[UUID] | None = None,
    user_id: UUID | None = None,
) -> int:
    """Tell each named member, once, that a story they can read names them.

    The one place the ``story_teller_named`` notice is decided and sent. Call
    it after the write that may have made a named story readable, with the
    stories that changed (``story_ids``) or the legacies whose membership or
    links changed (``legacy_ids``, optionally narrowed to the member just
    granted access with ``user_id``). It looks at published stories whose
    teller is a member (a teller without an account has nobody to tell), who
    is not the author (nobody is told about naming themselves), and who has
    not been told already. A story is noticed only when the member can read it
    now (``can_read_story``), so a draft, or a ``personal`` or private story
    they cannot see, sends nothing and is picked up by a later call once they
    can.

    Once per story and member: the existing-notice check keeps repeats out,
    and a unique index on the notification (user, story) settles a race
    between a save and a grant, where the loser's insert is dropped. The
    notices commit together, in a transaction of their own after the write's.
    Returns the number sent.
    """
    story_filter = list(story_ids) if story_ids is not None else None
    legacy_filter = list(legacy_ids) if legacy_ids is not None else None
    if not story_filter and not legacy_filter:
        return 0

    with tracer.start_as_current_span("story.teller.notify") as span:
        stmt = (
            select(Story, Person.user_id)
            .join(Person, Person.id == Story.teller_person_id)
            .where(
                Person.user_id.is_not(None),
                Person.user_id != Story.author_id,
                Story.status == "published",
            )
        )
        if story_filter:
            stmt = stmt.where(Story.id.in_(story_filter))
        if legacy_filter:
            stmt = stmt.where(
                Story.id.in_(
                    select(StoryLegacy.story_id).where(
                        StoryLegacy.legacy_id.in_(legacy_filter)
                    )
                )
            )
        if user_id is not None:
            stmt = stmt.where(Person.user_id == user_id)

        candidates = await _unnotified(db, stmt)
        span.set_attribute("candidates", len(candidates))
        if not candidates:
            return 0

        readable: list[tuple[Story, UUID]] = []
        for story, member_id in candidates:
            allowed, _reason = await can_read_story(db, story, member_id)
            if allowed:
                readable.append((story, member_id))
        if not readable:
            return 0

        links = await _story_links(
            db, [(story.id, member_id) for story, member_id in readable]
        )
        author_names = {
            row.id: row.name or row.username
            for row in (
                await db.execute(
                    select(User.id, User.name, User.username).where(
                        User.id.in_({story.author_id for story, _ in readable})
                    )
                )
            ).all()
        }

        sent = 0
        for story, member_id in readable:
            try:
                async with db.begin_nested():
                    db.add(
                        Notification(
                            user_id=member_id,
                            type=STORY_TELLER_NAMED,
                            title=NAMED_NOTICE_TITLE,
                            message=NAMED_NOTICE_MESSAGE.format(
                                author=author_names.get(story.author_id)
                                or _UNKNOWN_AUTHOR
                            ),
                            link=links.get((story.id, member_id)),
                            actor_id=story.author_id,
                            resource_type="story",
                            resource_id=story.id,
                        )
                    )
            except IntegrityError:
                # A concurrent save or grant sent it first.
                continue
            sent += 1
            logger.info(
                "story.teller_named_notified",
                extra={"story_id": str(story.id), "user_id": str(member_id)},
            )

        await db.commit()
        span.set_attribute("sent", sent)
        return sent


async def _unnotified(db: AsyncSession, stmt: Select[Any]) -> list[tuple[Story, UUID]]:
    """Rows of ``stmt`` whose member has no ``story_teller_named`` for the story."""
    already = (
        select(Notification.id)
        .where(
            Notification.type == STORY_TELLER_NAMED,
            Notification.user_id == Person.user_id,
            Notification.resource_id == Story.id,
        )
        .exists()
    )
    rows = (await db.execute(stmt.where(~already))).all()
    return [(story, member_id) for story, member_id in rows]


# --- Display (design D8) ----------------------------------------------------


@dataclass(frozen=True)
class TellerIdentity:
    """A story's teller as shown: kind and current display name."""

    person_id: UUID
    kind: PersonKind
    name: str
    user_id: UUID | None = None
    username: str | None = None


async def teller_identities(
    db: AsyncSession, story_ids: Iterable[UUID], viewer_id: UUID | None
) -> dict[UUID, TellerIdentity]:
    """The teller of each story that has one, as ``viewer_id`` sees it. One query.

    The name is the legacy's name when the teller is the subject of one of the
    story's legacies that the viewer knows (``legacy_known_to``: public, or one
    they are an active member of; public only when anonymous), the primary
    legacy first. Otherwise it is the linked member's current name, else the
    record's ``canonical_name``, so a story shared with a hidden private legacy
    never shows that legacy's name. Stories without a teller are absent from
    the result.
    """
    ids = list(dict.fromkeys(story_ids))
    if not ids:
        return {}
    rows = await db.execute(
        select(
            Story.id.label("story_id"),
            Person.id.label("person_id"),
            Person.user_id,
            Person.canonical_name,
            User.name.label("user_name"),
            User.username.label("username"),
            Legacy.name.label("legacy_name"),
            StoryLegacy.role,
            StoryLegacy.position,
            StoryLegacy.legacy_id,
        )
        .select_from(Story)
        .join(Person, Person.id == Story.teller_person_id)
        .outerjoin(User, User.id == Person.user_id)
        .outerjoin(StoryLegacy, StoryLegacy.story_id == Story.id)
        .outerjoin(
            Legacy,
            and_(
                Legacy.id == StoryLegacy.legacy_id,
                Legacy.person_id == Person.id,
                legacy_known_to(viewer_id),
            ),
        )
        .where(Story.id.in_(ids))
    )

    base: dict[UUID, TellerIdentity] = {}
    subject_names: dict[UUID, tuple[tuple[bool, int, str], str]] = {}
    for row in rows.all():
        if row.story_id not in base:
            if row.user_id is not None and row.user_name is not None:
                base[row.story_id] = TellerIdentity(
                    person_id=row.person_id,
                    kind="member",
                    name=row.user_name,
                    user_id=row.user_id,
                    username=row.username,
                )
            else:
                base[row.story_id] = TellerIdentity(
                    person_id=row.person_id, kind="person", name=row.canonical_name
                )
        if row.legacy_name is not None:
            rank = (row.role != "primary", row.position, str(row.legacy_id))
            current = subject_names.get(row.story_id)
            if current is None or rank < current[0]:
                subject_names[row.story_id] = (rank, row.legacy_name)

    result: dict[UUID, TellerIdentity] = {}
    for story_id, identity in base.items():
        subject = subject_names.get(story_id)
        if subject is not None:
            identity = TellerIdentity(
                person_id=identity.person_id,
                kind="subject",
                name=subject[1],
                user_id=identity.user_id,
                username=identity.username,
            )
        result[story_id] = identity
    return result


def teller_view(
    story: Story, identity: TellerIdentity | None, viewer_id: UUID | None
) -> TellerResponse | None:
    """The response ``teller`` object; the confirmation only for the author."""
    if identity is None or story.teller_person_id is None:
        return None
    is_author = viewer_id is not None and viewer_id == story.author_id
    confirmation: TellerConfirmation | None = None
    if is_author and story.teller_confirmation in ("knows", "deceased"):
        # The column's check constraint holds it to these two values.
        confirmation = cast(TellerConfirmation, story.teller_confirmation)
    return TellerResponse(
        person_id=identity.person_id,
        kind=identity.kind,
        name=identity.name,
        user_id=identity.user_id,
        username=identity.username,
        confirmation=confirmation,
        confirmed_by=story.teller_confirmed_by if is_author else None,
        confirmed_at=story.teller_confirmed_at if is_author else None,
    )


async def teller_views(
    db: AsyncSession, stories: Sequence[Story], viewer_id: UUID | None
) -> dict[UUID, TellerResponse | None]:
    """The ``teller`` object for each story, keyed by story id. One query."""
    identities = await teller_identities(
        db, (s.id for s in stories if s.teller_person_id is not None), viewer_id
    )
    return {
        story.id: teller_view(story, identities.get(story.id), viewer_id)
        for story in stories
    }
