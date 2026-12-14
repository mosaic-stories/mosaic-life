"""Media read and manage matrix (story-attachments D1, D3; media-access spec)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from prometheus_client import Counter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.legacy_link import LegacyLink
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.observability.metrics import AUTHZ_DECISIONS
from app.services import media_access as ma
from app.services.knowledge_read import KnowledgeAccess
from app.services.legacy import ROLE_LEVELS
from app.services.media_access import (
    can_manage_media,
    can_read_media,
    readable_media_filters,
    require_media_read,
)

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


async def _user(db: AsyncSession, label: str) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        email=f"{label}-{suffix}@example.com",
        google_id=f"google-{label}-{suffix}",
        provider="google",
        provider_id=f"google-{label}-{suffix}",
        name=label.title(),
        username=f"{label}-{suffix}",
    )
    db.add(user)
    await db.flush()
    return user


async def _legacy(db: AsyncSession, name: str, creator: User) -> Legacy:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    legacy = Legacy(
        name=name, created_by=creator.id, visibility="private", person_id=person.id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    await db.flush()
    return legacy


async def _member(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.flush()


async def _story(
    db: AsyncSession,
    *,
    author: User,
    legacy: Legacy,
    visibility: str = "private",
    status: str = "published",
) -> Story:
    story = Story(
        author_id=author.id,
        title=f"{visibility} {status} story",
        content="Body",
        visibility=visibility,
        status=status,
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.flush()
    return story


async def _media(
    db: AsyncSession,
    owner: User,
    *,
    galleries: tuple[Legacy, ...] = (),
    confirmed: bool = True,
) -> Media:
    media = Media(
        owner_id=owner.id,
        filename="photo.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"user/{owner.id}/{uuid4()}.jpg",
        confirmed_at=datetime.now(UTC) if confirmed else None,
        prepared_at=datetime.now(UTC) if confirmed else None,
    )
    db.add(media)
    await db.flush()
    for position, legacy in enumerate(galleries):
        db.add(
            MediaLegacy(
                media_id=media.id,
                legacy_id=legacy.id,
                role="primary",
                position=position,
            )
        )
    await db.flush()
    return media


async def _attach(
    db: AsyncSession, story: Story, media: Media, *, added_by: User
) -> None:
    db.add(
        StoryAttachment(
            story_id=story.id,
            media_id=media.id,
            role="illustration",
            position=0,
            added_by=added_by.id,
        )
    )
    await db.flush()


def _access(user: User, legacy: Legacy, role: str) -> KnowledgeAccess:
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=legacy.id,
        role=role,
        can_review=ROLE_LEVELS.get(role, 0) >= ROLE_LEVELS["advocate"],
    )


async def _listed(db: AsyncSession, access: KnowledgeAccess, media: Media) -> bool:
    ids = (
        (await db.execute(select(Media.id).where(*readable_media_filters(access))))
        .scalars()
        .all()
    )
    return media.id in ids


@dataclass
class World:
    legacy: Legacy
    owner: User  # media owner, advocate of `legacy`
    reader: User  # admirer of `legacy`
    other_author: User  # advocate of `legacy`
    outsider: User  # no membership
    pending: User  # pending member of `legacy`


async def _world(db: AsyncSession) -> World:
    creator = await _user(db, "creator")
    legacy = await _legacy(db, "Media Legacy", creator)
    world = World(
        legacy=legacy,
        owner=await _user(db, "owner"),
        reader=await _user(db, "reader"),
        other_author=await _user(db, "other"),
        outsider=await _user(db, "outsider"),
        pending=await _user(db, "pending"),
    )
    await _member(db, legacy, world.owner, "advocate")
    await _member(db, legacy, world.reader, "admirer")
    await _member(db, legacy, world.other_author, "advocate")
    await _member(db, legacy, world.pending, "pending")
    return world


async def _assert_readable(
    db: AsyncSession, media: Media, user: User, expected_reason: str
) -> None:
    allowed, reason = await can_read_media(db, media, user.id)
    assert (allowed, reason) == (True, expected_reason)
    loaded = await require_media_read(db, media.id, user.id)
    assert loaded.id == media.id


async def _assert_not_found(db: AsyncSession, media: Media, user: User) -> None:
    allowed, reason = await can_read_media(db, media, user.id)
    assert (allowed, reason) == (False, "none")
    with pytest.raises(HTTPException) as exc:
        await require_media_read(db, media.id, user.id)
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Read matrix
# ---------------------------------------------------------------------------


async def test_owner_reads_unattached_media(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    await db_session.commit()

    await _assert_readable(db_session, media, w.owner, "owner")
    await _assert_not_found(db_session, media, w.reader)
    await _assert_not_found(db_session, media, w.outsider)

    assert await _listed(db_session, _access(w.owner, w.legacy, "advocate"), media)
    assert not await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)


async def test_gallery_member_reads(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner, galleries=(w.legacy,))
    await db_session.commit()

    await _assert_readable(db_session, media, w.reader, "gallery_member")
    await _assert_not_found(db_session, media, w.pending)
    await _assert_not_found(db_session, media, w.outsider)

    assert await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)


async def test_member_of_two_associated_legacies(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    second = await _legacy(db_session, "Second Legacy", w.owner)
    await _member(db_session, second, w.reader, "admirer")
    media = await _media(db_session, w.owner, galleries=(w.legacy, second))
    await db_session.commit()

    await _assert_readable(db_session, media, w.reader, "gallery_member")
    assert await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)
    assert await _listed(db_session, _access(w.reader, second, "admirer"), media)


async def test_reader_of_attached_private_story(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    story = await _story(db_session, author=w.owner, legacy=w.legacy)
    await _attach(db_session, story, media, added_by=w.owner)
    await db_session.commit()

    await _assert_readable(db_session, media, w.reader, "story_reader")
    await _assert_not_found(db_session, media, w.outsider)
    assert await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)


async def test_story_turned_personal_stops_granting(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    story = await _story(db_session, author=w.owner, legacy=w.legacy)
    await _attach(db_session, story, media, added_by=w.owner)
    await db_session.commit()
    await _assert_readable(db_session, media, w.reader, "story_reader")

    story.visibility = "personal"
    await db_session.commit()

    await _assert_not_found(db_session, media, w.reader)
    await _assert_readable(db_session, media, w.owner, "owner")
    assert not await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)
    assert await _listed(db_session, _access(w.owner, w.legacy, "advocate"), media)


async def test_another_authors_draft_grants_nothing(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    draft = await _story(
        db_session, author=w.owner, legacy=w.legacy, visibility="public", status="draft"
    )
    await _attach(db_session, draft, media, added_by=w.owner)
    await db_session.commit()

    # Even a public draft is author-only.
    await _assert_not_found(db_session, media, w.reader)
    await _assert_not_found(db_session, media, w.outsider)
    assert not await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)
    await _assert_readable(db_session, media, w.owner, "owner")


async def test_public_story_grants_non_members(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    story = await _story(
        db_session, author=w.owner, legacy=w.legacy, visibility="public"
    )
    await _attach(db_session, story, media, added_by=w.owner)
    await db_session.commit()

    await _assert_readable(db_session, media, w.outsider, "story_reader")
    assert await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)


async def test_link_shared_story(db_session: AsyncSession) -> None:
    w = await _world(db_session)  # w.legacy is the source (B)
    receiver_creator = await _user(db_session, "receiver")
    receiver = await _legacy(db_session, "Receiver", receiver_creator)  # A
    media = await _media(db_session, w.owner)
    story = await _story(db_session, author=w.owner, legacy=w.legacy)
    await _attach(db_session, story, media, added_by=w.owner)
    db_session.add(
        LegacyLink(
            person_id=receiver.person_id,
            requester_legacy_id=receiver.id,
            target_legacy_id=w.legacy.id,
            requested_by=receiver_creator.id,
            status="active",
            target_share_mode="all",
        )
    )
    await db_session.commit()

    await _assert_readable(db_session, media, receiver_creator, "story_reader")
    # The bulk filter, like readable_story_filters, applies no link filters:
    # the story belongs to B's world, not A's.
    assert not await _listed(
        db_session, _access(receiver_creator, receiver, "creator"), media
    )


async def test_unconfirmed_media_only_owner(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner, galleries=(w.legacy,), confirmed=False)
    story = await _story(
        db_session, author=w.owner, legacy=w.legacy, visibility="public"
    )
    await _attach(db_session, story, media, added_by=w.owner)
    await db_session.commit()

    await _assert_readable(db_session, media, w.owner, "owner")
    await _assert_not_found(db_session, media, w.reader)
    await _assert_not_found(db_session, media, w.outsider)
    # Bulk surfaces never list a pending upload, not even to its owner.
    assert not await _listed(db_session, _access(w.owner, w.legacy, "advocate"), media)
    assert not await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)


async def test_attachment_by_non_owner_grants_nothing(
    db_session: AsyncSession,
) -> None:
    w = await _world(db_session)
    media = await _media(db_session, w.owner)
    story = await _story(
        db_session, author=w.other_author, legacy=w.legacy, visibility="public"
    )
    await _attach(db_session, story, media, added_by=w.other_author)
    await db_session.commit()

    await _assert_not_found(db_session, media, w.reader)
    await _assert_not_found(db_session, media, w.other_author)
    await _assert_not_found(db_session, media, w.outsider)
    assert not await _listed(db_session, _access(w.reader, w.legacy, "admirer"), media)
    assert not await _listed(
        db_session, _access(w.other_author, w.legacy, "advocate"), media
    )


async def test_missing_media_is_404(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    await db_session.commit()
    with pytest.raises(HTTPException) as exc:
        await require_media_read(db_session, uuid4(), w.owner.id)
    assert exc.value.status_code == 404


async def test_filters_do_not_capture_outer_story_query(
    db_session: AsyncSession,
) -> None:
    """Joined to stories/attachments in the outer query, the filter still holds."""
    w = await _world(db_session)
    readable = await _media(db_session, w.owner)
    hidden = await _media(db_session, w.owner)
    public_story = await _story(
        db_session, author=w.owner, legacy=w.legacy, visibility="public"
    )
    personal_story = await _story(
        db_session, author=w.owner, legacy=w.legacy, visibility="personal"
    )
    await _attach(db_session, public_story, readable, added_by=w.owner)
    # On the outer row for the personal story, `readable` must still pass: its
    # readability comes from the public story, not the row being filtered.
    await _attach(db_session, personal_story, readable, added_by=w.owner)
    await _attach(db_session, personal_story, hidden, added_by=w.owner)
    await db_session.commit()

    access = _access(w.reader, w.legacy, "admirer")
    rows = (
        await db_session.execute(
            select(StoryAttachment.story_id, Media.id)
            .join(Media, Media.id == StoryAttachment.media_id)
            .join(Story, Story.id == StoryAttachment.story_id)
            .where(*readable_media_filters(access))
        )
    ).all()
    assert {(r[0], r[1]) for r in rows} == {
        (public_story.id, readable.id),
        (personal_story.id, readable.id),
    }


# ---------------------------------------------------------------------------
# Manage
# ---------------------------------------------------------------------------


async def test_can_manage_media(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    in_gallery = await _media(db_session, w.owner, galleries=(w.legacy,))
    via_story = await _media(db_session, w.owner)
    pending_upload = await _media(
        db_session, w.owner, galleries=(w.legacy,), confirmed=False
    )
    story = await _story(db_session, author=w.owner, legacy=w.legacy)
    await _attach(db_session, story, via_story, added_by=w.owner)
    await db_session.commit()

    assert await can_manage_media(db_session, in_gallery, w.owner.id)
    assert await can_manage_media(db_session, in_gallery, w.reader.id)
    assert not await can_manage_media(db_session, in_gallery, w.pending.id)
    assert not await can_manage_media(db_session, in_gallery, w.outsider.id)

    # Readable through a story, but not manageable.
    assert (await can_read_media(db_session, via_story, w.reader.id))[0]
    assert not await can_manage_media(db_session, via_story, w.reader.id)
    assert await can_manage_media(db_session, via_story, w.owner.id)

    assert await can_manage_media(db_session, pending_upload, w.owner.id)
    assert not await can_manage_media(db_session, pending_upload, w.reader.id)


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


def _count(counter: Counter, **labels: str) -> float:
    return counter.labels(**labels)._value.get()  # type: ignore[attr-defined,no-any-return]


async def test_span_and_counter(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(ma, "tracer", provider.get_tracer("test"))

    w = await _world(db_session)
    media = await _media(db_session, w.owner, galleries=(w.legacy,))
    await db_session.commit()

    labels = {"service": "core-api"}
    allow_before = _count(
        AUTHZ_DECISIONS, decision="allow", reason="gallery_member", **labels
    )
    deny_before = _count(AUTHZ_DECISIONS, decision="deny", reason="none", **labels)

    await can_read_media(db_session, media, w.reader.id)
    await can_read_media(db_session, media, w.outsider.id)

    assert (
        _count(AUTHZ_DECISIONS, decision="allow", reason="gallery_member", **labels)
        == allow_before + 1
    )
    assert (
        _count(AUTHZ_DECISIONS, decision="deny", reason="none", **labels)
        == deny_before + 1
    )

    spans = [
        dict(s.attributes or {})
        for s in exporter.get_finished_spans()
        if s.name == "authz.can_read_media"
    ]
    media_id: UUID = media.id
    assert [(a["media_id"], a["decision"], a["reason"]) for a in spans] == [
        (str(media_id), "allow", "gallery_member"),
        (str(media_id), "deny", "none"),
    ]
