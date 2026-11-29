"""World change log for story boundaries (world-api-foundation, task group 4).

Evolution sessions (accept, discard) and version boundaries (restore, approve
draft) note their story changes; the commit that follows carries them.
"""

from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.associations import StoryLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.story_version import StoryVersion
from app.models.user import User
from app.models.world import WorldChange
from app.services import story_evolution
from app.services.world_changes import NotedChange, noted_changes

# Fixture used by the route tests below.
from tests.test_story_version_api import versioned_story  # noqa: F401

pytestmark = pytest.mark.usefixtures("story_tripwire")


async def _log(db: AsyncSession, legacy: Legacy) -> list[tuple[str, UUID | None]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_id)
        .where(WorldChange.legacy_id == legacy.id)
        .order_by(WorldChange.id)
    )
    return [(kind, ref_id) for kind, ref_id in rows.all()]


async def _evidenced_claim(
    db: AsyncSession, legacy: Legacy, story: Story
) -> tuple[KgClaim, KgNode]:
    """A claim about one entity, evidenced by *story*."""
    node = KgNode(legacy_id=legacy.id, type="person", name="Rose", name_key="rose")
    db.add(node)
    await db.flush()
    claim = KgClaim(
        legacy_id=legacy.id,
        subject_node_id=node.id,
        predicate="is_a",
        object_value="gardener",
        source_kind="extraction",
        claim_key=f"k-{uuid4()}",
    )
    db.add(claim)
    await db.flush()
    db.add(KgClaimEvidence(claim_id=claim.id, story_id=story.id, role="about"))
    await db.commit()
    return claim, node


async def _story_with_session(
    db: AsyncSession,
    user: User,
    legacy: Legacy,
    *,
    status: str,
    draft: bool = False,
) -> tuple[Story, StoryEvolutionSession]:
    story = Story(
        author_id=user.id,
        title="Rose",
        content="Original words.",
        visibility="private",
        status=status,
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    v1 = StoryVersion(
        story_id=story.id,
        version_number=1,
        title="Rose",
        content="Original words.",
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=user.id,
    )
    db.add(v1)
    await db.flush()
    story.active_version_id = v1.id
    conversation = AIConversation(user_id=user.id, persona_id="biographer")
    db.add(conversation)
    await db.flush()
    session = StoryEvolutionSession(
        story_id=story.id,
        base_version_number=1,
        conversation_id=conversation.id,
        phase="review" if draft else "elicitation",
        created_by=user.id,
    )
    db.add(session)
    await db.flush()
    if draft:
        version = StoryVersion(
            story_id=story.id,
            version_number=2,
            title="Rose, rewritten",
            content="New words.",
            status="draft",
            source="story_evolution",
            created_by=user.id,
        )
        db.add(version)
        await db.flush()
        session.draft_version_id = version.id
    await db.commit()
    return story, session


class TestEvolutionSession:
    @pytest.mark.asyncio
    async def test_accept_notes_story_updated_with_fanout(
        self,
        story_tripwire,  # noqa: ANN001
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        with story_tripwire.paused():
            story, session = await _story_with_session(
                db_session, test_user, test_legacy, status="draft", draft=True
            )
            claim, node = await _evidenced_claim(db_session, test_legacy, story)
        story_id, claim_id, node_id = story.id, claim.id, node.id

        await story_evolution.accept_session(
            db_session,
            session.id,
            story_id,
            test_user.id,
            BackgroundTasks(),
            visibility="shared",
        )

        assert await _log(db_session, test_legacy) == [
            ("story.updated", story_id),
            ("claim.updated", claim_id),
            ("node.updated", node_id),
        ]

    @pytest.mark.asyncio
    async def test_discarding_a_draft_story_notes_its_removal(
        self,
        story_tripwire,  # noqa: ANN001
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        with story_tripwire.paused():
            story, _ = await _story_with_session(
                db_session, test_user, test_legacy, status="draft"
            )
            claim, node = await _evidenced_claim(db_session, test_legacy, story)
        story_id, claim_id, node_id = story.id, claim.id, node.id

        result = await story_evolution.discard_active_session(
            db_session, story_id, test_user.id
        )

        assert result is not None and result.story_deleted
        log = await _log(db_session, test_legacy)
        assert ("story.removed", story_id) in log
        assert ("claim.updated", claim_id) in log
        assert ("node.updated", node_id) in log

    @pytest.mark.asyncio
    async def test_discarding_a_published_story_session_removes_nothing(
        self,
        story_tripwire,  # noqa: ANN001
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        with story_tripwire.paused():
            story, _ = await _story_with_session(
                db_session, test_user, test_legacy, status="published"
            )

        result = await story_evolution.discard_active_session(
            db_session, story.id, test_user.id
        )

        assert result is not None and not result.story_deleted
        assert all(
            kind != "story.removed" for kind, _ in await _log(db_session, test_legacy)
        )


class TestVersionBoundaries:
    @pytest.mark.asyncio
    async def test_restore_notes_story_updated_on_the_route_commit(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        versioned_story: Story,  # noqa: F811
        db_session: AsyncSession,
        test_legacy: Legacy,
    ) -> None:
        resp = await client.post(
            f"/api/stories/{versioned_story.id}/versions/1/activate",
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert noted_changes(db_session) == []
        assert await _log(db_session, test_legacy) == [
            ("story.updated", versioned_story.id)
        ]

    @pytest.mark.asyncio
    async def test_restoring_identical_text_notes_nothing(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        versioned_story: Story,  # noqa: F811
        db_session: AsyncSession,
        test_legacy: Legacy,
    ) -> None:
        # Version 2 is the live text, so restoring it changes nothing.
        resp = await client.post(
            f"/api/stories/{versioned_story.id}/versions/2/activate",
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert await _log(db_session, test_legacy) == []

    @pytest.mark.asyncio
    async def test_approve_draft_notes_story_updated_on_the_route_commit(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        versioned_story: Story,  # noqa: F811
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            StoryVersion(
                story_id=versioned_story.id,
                version_number=3,
                title="Draft Title",
                content="Draft content.",
                status="draft",
                source="ai_enhancement",
                created_by=test_user.id,
            )
        )
        await db_session.commit()

        resp = await client.post(
            f"/api/stories/{versioned_story.id}/versions/draft/approve",
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert await _log(db_session, test_legacy) == [
            ("story.updated", versioned_story.id)
        ]

    @pytest.mark.asyncio
    async def test_service_notes_before_the_commit(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        versioned_story: Story,  # noqa: F811
    ) -> None:
        from app.services import story_version

        await story_version.restore_version(
            db_session, versioned_story.id, 1, test_user.id, BackgroundTasks()
        )
        assert noted_changes(db_session) == [
            NotedChange(test_legacy.id, "story.updated", "story", versioned_story.id)
        ]
        await db_session.rollback()
        assert noted_changes(db_session) == []
