"""Inline images become attachments on every story content write (photo-intake D10, task 7.2).

``sync_inline_attachments`` runs in the writer's transaction after each of the
six content writes: ``add_story``, ``update_story``, ``create_version``,
``restore_version``, ``promote_draft_at_boundary`` and
``story_evolution._restore_base_version``. It adds illustrations for the story's
author, never detaches, skips what is ineligible and notes ``story.updated``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.story_evolution import StoryEvolutionSession
from app.models.story_version import StoryVersion
from app.models.world import WorldChange
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import story as story_service
from app.services import story_evolution, story_version
from app.services.photos import inline
from app.services.photos.inline import InlineSync, sync_inline_attachments
from app.services.world_changes import noted_changes
from tests.test_inline_images import Scene, _api, _img, _media, _scene
from tests.world_tripwire import track_media_models

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("story_tripwire")]


@pytest.fixture(autouse=True)
def _track_attachments(story_tripwire) -> None:  # noqa: ANN001
    """Story and attachment writes must both note a change before a commit."""
    track_media_models(story_tripwire)


def _body(*media: Media) -> str:
    return "Once upon a time.\n\n" + "\n\n".join(_img(_api(m.id)) for m in media)


async def _attached(db: AsyncSession, story_id: UUID) -> list[UUID]:
    rows = await db.execute(
        select(StoryAttachment.media_id)
        .where(StoryAttachment.story_id == story_id)
        .order_by(StoryAttachment.position)
    )
    return list(rows.scalars())


async def _roles(db: AsyncSession, story_id: UUID) -> set[tuple[str, UUID | None]]:
    rows = await db.execute(
        select(StoryAttachment.role, StoryAttachment.added_by).where(
            StoryAttachment.story_id == story_id
        )
    )
    return {(role, added_by) for role, added_by in rows.all()}


async def _updated_noted(db: AsyncSession, scene: Scene, story_id: UUID) -> bool:
    """story.updated is on the change log (after commit) for the story's legacy."""
    rows = await db.execute(
        select(WorldChange.kind).where(
            WorldChange.legacy_id == scene.legacy.id,
            WorldChange.ref_id == story_id,
        )
    )
    return "story.updated" in set(rows.scalars())


async def _versioned(db: AsyncSession, scene: Scene, *, content: str) -> Story:
    """The scene's story with an active v1 holding *content* (and story.content)."""
    story = scene.story
    story.content = content
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=scene.author.id,
    )
    db.add(version)
    await db.flush()
    story.active_version_id = version.id
    await db.flush()
    return story


async def _seed(
    db: AsyncSession,
    story_tripwire,  # noqa: ANN001
    build: Callable[[], Awaitable[Scene]],
) -> Scene:
    with story_tripwire.paused():
        scene = await build()
        await db.commit()
    return scene


# ---------------------------------------------------------------------------
# The six content writes
# ---------------------------------------------------------------------------


class TestSixPaths:
    async def test_add_story(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            await db_session.commit()
        author_id = scene.author.id
        data = StoryCreate(
            content=_body(photo),
            legacies=[LegacyAssociationCreate(legacy_id=scene.legacy.id)],
        )

        added = await story_service.add_story(db_session, author_id, data)
        story_id = added.story.id

        assert await _attached(db_session, story_id) == [photo.id]
        assert await _roles(db_session, story_id) == {("illustration", author_id)}
        kinds = {c.kind for c in noted_changes(db_session)}
        assert {"story.created", "story.updated"} <= kinds
        await db_session.commit()  # the tripwire passes
        assert await _updated_noted(db_session, scene, story_id)

    async def test_update_story(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            await db_session.commit()
        story_id, author_id = scene.story.id, scene.author.id

        await story_service.update_story(
            db_session,
            author_id,
            story_id,
            StoryUpdate(content=_body(photo)),
            BackgroundTasks(),
        )

        assert await _attached(db_session, story_id) == [photo.id]
        assert await _updated_noted(db_session, scene, story_id)

    async def test_update_story_with_changed_legacies_uses_the_new_ones(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            # Another member's photo, in the gallery of a legacy the story is
            # only moved into by this very save.
            from tests.test_media_access import _legacy, _member

            second = await _legacy(db_session, "Second", scene.author)
            await _member(db_session, second, scene.other, "advocate")
            photo = await _media(db_session, scene.other, galleries=(second,))
            await db_session.commit()
        story_id, author_id = scene.story.id, scene.author.id

        await story_service.update_story(
            db_session,
            author_id,
            story_id,
            StoryUpdate(
                content=_body(photo),
                legacies=[LegacyAssociationCreate(legacy_id=second.id)],
            ),
            BackgroundTasks(),
        )

        assert await _attached(db_session, story_id) == [photo.id]
        # Gallery photo: attached by the author, so it grants no read access.
        assert await _roles(db_session, story_id) == {("illustration", author_id)}

    async def test_create_version(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            await _versioned(db_session, scene, content="Old words.")
            await db_session.commit()
        story = scene.story

        await story_version.create_version(
            db_session,
            story,
            story.title,
            _body(photo),
            "manual_edit",
            scene.author.id,
        )

        assert await _attached(db_session, story.id) == [photo.id]
        await db_session.commit()  # the tripwire passes
        assert await _updated_noted(db_session, scene, story.id)

    async def test_restore_version(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            story = await _versioned(db_session, scene, content=_body(photo))
            # v2 is live and has no photo; v1 (restored below) shows it.
            v2 = StoryVersion(
                story_id=story.id,
                version_number=2,
                title=story.title,
                content="No photo now.",
                status="active",
                source="manual_edit",
                created_by=scene.author.id,
            )
            v1 = (
                await db_session.execute(
                    select(StoryVersion).where(StoryVersion.version_number == 1)
                )
            ).scalar_one()
            v1.status = "inactive"
            db_session.add(v2)
            story.content = "No photo now."
            await db_session.flush()
            story.active_version_id = v2.id
            await db_session.commit()
        story_id = story.id

        await story_version.restore_version(
            db_session, story_id, 1, scene.author.id, BackgroundTasks()
        )

        assert await _attached(db_session, story_id) == [photo.id]
        await db_session.commit()  # the tripwire passes
        assert await _updated_noted(db_session, scene, story_id)

    async def test_promote_draft_at_boundary(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            story = await _versioned(db_session, scene, content="Plain words.")
            draft = StoryVersion(
                story_id=story.id,
                version_number=2,
                title=story.title,
                content=_body(photo),
                status="draft",
                source="ai_enhancement",
                created_by=scene.author.id,
            )
            db_session.add(draft)
            await db_session.commit()
        story_id = story.id

        await story_version.approve_draft(
            db_session, story_id, scene.author.id, BackgroundTasks()
        )

        assert await _attached(db_session, story_id) == [photo.id]
        await db_session.commit()  # the tripwire passes
        assert await _updated_noted(db_session, scene, story_id)

    async def test_restore_base_version(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            story = await _versioned(db_session, scene, content=_body(photo))
            conversation = AIConversation(
                user_id=scene.author.id, persona_id="biographer"
            )
            db_session.add(conversation)
            await db_session.flush()
            session = StoryEvolutionSession(
                story_id=story.id,
                base_version_number=1,
                conversation_id=conversation.id,
                phase="elicitation",
                created_by=scene.author.id,
            )
            db_session.add(session)
            # The session's work left different text behind.
            story.content = "Rewritten, no photo."
            await db_session.commit()
        story_id = story.id

        await story_evolution.discard_active_session(
            db_session, story_id, scene.author.id
        )

        assert await _attached(db_session, story_id) == [photo.id]
        assert await _updated_noted(db_session, scene, story_id)


# ---------------------------------------------------------------------------
# Behaviour of the sync itself
# ---------------------------------------------------------------------------


class TestSyncRules:
    async def test_removed_inline_image_stays_attached(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            await db_session.commit()
        story_id, author_id = scene.story.id, scene.author.id
        await story_service.update_story(
            db_session,
            author_id,
            story_id,
            StoryUpdate(content=_body(photo)),
            BackgroundTasks(),
        )
        assert await _attached(db_session, story_id) == [photo.id]

        await story_service.update_story(
            db_session,
            author_id,
            story_id,
            StoryUpdate(content="The photo is gone from the words."),
            BackgroundTasks(),
        )

        assert await _attached(db_session, story_id) == [photo.id]

    async def test_ineligible_image_is_skipped_and_the_save_succeeds(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            mine = await _media(db_session, scene.author)
            private = await _media(
                db_session, scene.other
            )  # another member's, ungalleried
            await db_session.commit()
        story_id, author_id = scene.story.id, scene.author.id
        body = _body(private, mine) + "\n\n" + _img(_api(uuid4()))

        with caplog.at_level(logging.INFO, logger=inline.logger.name):
            response = await story_service.update_story(
                db_session,
                author_id,
                story_id,
                StoryUpdate(content=body),
                BackgroundTasks(),
            )

        assert response.id == story_id
        assert await _attached(db_session, story_id) == [mine.id]
        record = next(r for r in caplog.records if r.message == "story.inline_synced")
        assert (record.attached, record.skipped) == (1, 2)  # type: ignore[attr-defined]
        # Counts only: no id or content is logged.
        assert str(mine.id) not in caplog.text and str(private.id) not in caplog.text

    async def test_a_refused_attach_does_not_abort_the_save(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            first = await _media(db_session, scene.author)
            second = await _media(db_session, scene.author)
            await db_session.commit()
        story_id, author_id = scene.story.id, scene.author.id
        real_attach = inline.attach

        async def flaky(db, story, media, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            if media.id == first.id:
                raise HTTPException(status_code=422, detail="refused")
            return await real_attach(db, story, media, *args, **kwargs)

        monkeypatch.setattr(inline, "attach", flaky)

        await story_service.update_story(
            db_session,
            author_id,
            story_id,
            StoryUpdate(content=_body(first, second)),
            BackgroundTasks(),
        )

        assert await _attached(db_session, story_id) == [second.id]
        stored = (
            await db_session.execute(select(Story.content).where(Story.id == story_id))
        ).scalar_one()
        assert stored == _body(first, second)

    async def test_returns_counts(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            mine = await _media(db_session, scene.author)
            private = await _media(db_session, scene.other)
            scene.story.content = _body(mine, private)
            await db_session.commit()

        assert await sync_inline_attachments(db_session, scene.story) == InlineSync(
            1, 1
        )
        # A second run adds nothing: the attached one is neither eligible nor skipped.
        assert await sync_inline_attachments(db_session, scene.story) == InlineSync(
            0, 1
        )
        await db_session.commit()

    async def test_a_body_without_media_does_no_work(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))

        async def boom(*args, **kwargs):  # noqa: ANN002, ANN003
            raise AssertionError("no query expected")

        monkeypatch.setattr(inline, "eligible_inline_media", boom)
        scene.story.content = "Only words, and [a link](/api/media/x/content)."

        assert await sync_inline_attachments(db_session, scene.story) == InlineSync(
            0, 0
        )

    async def test_unchanged_content_does_not_sync(
        self,
        db_session: AsyncSession,
        story_tripwire,  # noqa: ANN001
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        scene = await _seed(db_session, story_tripwire, lambda: _scene(db_session))
        with story_tripwire.paused():
            photo = await _media(db_session, scene.author)
            story = await _versioned(db_session, scene, content=_body(photo))
            await db_session.commit()
        calls: list[UUID] = []
        real = story_service.sync_inline_attachments

        async def counting(db, story):  # noqa: ANN001
            calls.append(story.id)
            return await real(db, story)

        monkeypatch.setattr(story_service, "sync_inline_attachments", counting)
        monkeypatch.setattr(story_version, "sync_inline_attachments", counting)

        # A title-only save and a version minted from the story's own text.
        await story_service.update_story(
            db_session,
            scene.author.id,
            story.id,
            StoryUpdate(title="A new title"),
            BackgroundTasks(),
        )
        await story_version.create_version(
            db_session,
            story,
            story.title,
            story.content,
            "manual_edit",
            scene.author.id,
        )
        await db_session.commit()

        assert calls == []
