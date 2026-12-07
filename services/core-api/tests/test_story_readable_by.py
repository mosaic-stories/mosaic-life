"""``story_readable_by`` agrees with ``require_story_read_access`` case by case.

Favorites and activity re-check many stories in one query with the SQL form of
the read rule; this test keeps that form in step with the per-story gate for
every visibility, status, membership role and link-share arrangement.
"""

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.legacy_link import LegacyLink, LegacyLinkShare
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.services.story_access import require_story_read_access, story_readable_by


async def _user(db: AsyncSession, label: str) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        email=f"{label}-{suffix}@example.com",
        google_id=f"google-{label}-{suffix}",
        provider="google",
        provider_id=f"google-{label}-{suffix}",
        name=label,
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
    return legacy


async def _link(
    db: AsyncSession,
    requester: Legacy,
    target: Legacy,
    by: User,
    *,
    status: str = "active",
    requester_share_mode: str = "selective",
    target_share_mode: str = "selective",
) -> LegacyLink:
    link = LegacyLink(
        person_id=requester.person_id,
        requester_legacy_id=requester.id,
        target_legacy_id=target.id,
        requested_by=by.id,
        status=status,
        requester_share_mode=requester_share_mode,
        target_share_mode=target_share_mode,
    )
    db.add(link)
    await db.flush()
    return link


async def _gate_allows(db: AsyncSession, story: Story, user: User) -> bool:
    try:
        await require_story_read_access(
            db, story.id, user.id, load_legacy_associations=False
        )
    except HTTPException:
        return False
    return True


@pytest.mark.asyncio
async def test_sql_rule_matches_the_read_gate(db_session: AsyncSession) -> None:
    db = db_session
    author = await _user(db, "author")
    home_creator = await _user(db, "home-creator")
    home = await _legacy(db, "Home", home_creator)
    db.add(LegacyMember(legacy_id=home.id, user_id=author.id, role="advocate"))

    viewers = {
        "author": author,
        "creator": home_creator,
        "admin": await _user(db, "admin"),
        "admirer": await _user(db, "admirer"),
        "pending": await _user(db, "pending"),
        "outsider": await _user(db, "outsider"),
    }
    for label, role in (("admin", "admin"), ("admirer", "admirer")):
        db.add(LegacyMember(legacy_id=home.id, user_id=viewers[label].id, role=role))
    db.add(
        LegacyMember(legacy_id=home.id, user_id=viewers["pending"].id, role="pending")
    )

    # Linked legacies, each with its own creator as the viewer under test.
    for label in ("all", "reverse-all", "selective", "revoked", "pending-link"):
        viewers[f"link-{label}"] = await _user(db, f"link-{label}")
    linked = {
        label: await _legacy(db, f"Linked {label}", viewers[f"link-{label}"])
        for label in ("all", "reverse-all", "selective", "revoked", "pending-link")
    }
    # Home's side shares everything with these two (home as target, then as
    # requester), so their members read home's private stories.
    await _link(db, linked["all"], home, home_creator, target_share_mode="all")
    await _link(
        db, home, linked["reverse-all"], home_creator, requester_share_mode="all"
    )
    selective = await _link(db, linked["selective"], home, home_creator)
    await _link(
        db,
        linked["revoked"],
        home,
        home_creator,
        status="revoked",
        target_share_mode="all",
    )
    await _link(
        db,
        linked["pending-link"],
        home,
        home_creator,
        status="pending",
        target_share_mode="all",
    )

    stories: list[Story] = []
    for visibility in ("public", "private", "personal"):
        for status in ("published", "draft"):
            story = Story(
                author_id=author.id,
                title=f"{visibility} {status}",
                content="Words.",
                visibility=visibility,
                status=status,
            )
            db.add(story)
            await db.flush()
            db.add(
                StoryLegacy(
                    story_id=story.id, legacy_id=home.id, role="primary", position=0
                )
            )
            stories.append(story)
    # One private story shared selectively, and one with no legacy at all.
    shared = Story(
        author_id=home_creator.id,
        title="shared selectively",
        content="Words.",
        visibility="private",
        status="published",
    )
    orphan = Story(
        author_id=author.id,
        title="no legacy",
        content="Words.",
        visibility="private",
        status="published",
    )
    db.add_all([shared, orphan])
    await db.flush()
    db.add(
        StoryLegacy(story_id=shared.id, legacy_id=home.id, role="primary", position=0)
    )
    db.add(
        LegacyLinkShare(
            legacy_link_id=selective.id,
            source_legacy_id=home.id,
            resource_type="story",
            resource_id=shared.id,
            shared_by=home_creator.id,
        )
    )
    stories += [shared, orphan]
    await db.commit()

    story_ids = [story.id for story in stories]
    mismatches: list[tuple[str, str, bool]] = []
    readable_somewhere = False
    for label, viewer in viewers.items():
        rows = await db.execute(
            select(Story.id).where(
                Story.id.in_(story_ids), story_readable_by(viewer.id)
            )
        )
        by_sql: set[UUID] = set(rows.scalars().all())
        for story in stories:
            expected = await _gate_allows(db, story, viewer)
            readable_somewhere = readable_somewhere or (
                expected and label.startswith("link-")
            )
            if (story.id in by_sql) is not expected:
                mismatches.append((label, story.title, expected))

    assert mismatches == []
    # The link cases are not vacuous: some linked viewer reads a private story.
    assert readable_somewhere


@pytest.mark.asyncio
async def test_anonymous_reads_published_public_stories_only(
    db_session: AsyncSession, test_user: User
) -> None:
    ids = []
    for visibility in ("public", "private", "personal"):
        for status in ("published", "draft"):
            story = Story(
                author_id=test_user.id,
                title=f"{visibility} {status}",
                content="Words.",
                visibility=visibility,
                status=status,
            )
            db_session.add(story)
            await db_session.flush()
            ids.append(story.id)
    await db_session.commit()

    rows = await db_session.execute(
        select(Story.title).where(Story.id.in_(ids), story_readable_by(None))
    )
    assert list(rows.scalars().all()) == ["public published"]
