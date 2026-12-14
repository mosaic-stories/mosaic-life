"""Shared test fixtures and configuration."""

import asyncio
import os
import tempfile
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import object_session
from sqlalchemy.orm.util import identity_key

# Set up test environment BEFORE importing app modules that use get_settings
_test_media_dir = tempfile.mkdtemp(prefix="mosaic_test_media_")
os.environ["LOCAL_MEDIA_PATH"] = _test_media_dir
os.environ["STORAGE_BACKEND"] = "local"
# No background job worker in tests; job tests build their own JobWorker.
os.environ["JOBS_WORKER_ENABLED"] = "false"

from app.adapters.knowledge_graph import PostgresKnowledgeGraph  # noqa: E402
from app.auth.middleware import create_session_cookie  # noqa: E402
from app.auth.models import SessionData  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.ai import AIConversation  # noqa: E402
from app.models.associations import MediaLegacy, StoryLegacy  # noqa: E402
from app.models.knowledge_graph import (  # noqa: E402
    KgClaim,
    KgClaimEvidence,
    KgClaimVote,
    KgNode,
)
from app.models.legacy import Legacy, LegacyMember  # noqa: E402
from app.models.person import Person  # noqa: E402
from app.models.media import Media  # noqa: E402
from app.models.story import Story  # noqa: E402
from app.models.story_evolution import StoryEvolutionSession  # noqa: E402
from app.models.story_version import StoryVersion  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.change_summary import fallback_summary  # noqa: E402
from tests.kg_support import World, kg_edges_view_sql, seed_world  # noqa: E402
from tests.world_tripwire import (  # noqa: E402
    WorldTripwire,
    track_media_models,
    track_story_models,
)

# Clear the lru_cache on get_settings to pick up test env vars
get_settings.cache_clear()


# Test database URL (in-memory SQLite for speed). Set TEST_DATABASE_URL to a
# throwaway PostgreSQL database to run suites such as the knowledge-graph
# contract tests against the real thing.
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")


@pytest.fixture(scope="session", autouse=True)
def setup_test_environment():
    """Set up test environment cleanup after all tests run."""
    yield

    # Cleanup after all tests
    import shutil

    shutil.rmtree(_test_media_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def event_loop():
    """Create an instance of the default event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
def _no_usage_ledger_writes(request: pytest.FixtureRequest):
    """Keep usage scopes from opening a real database session.

    Code under test may open ``usage_scope``; its exit writes the ledger through
    ``get_db_for_background``. By default that writes nowhere. The ``client``
    fixture and the ``ledger`` fixtures patch it to the test database.
    """
    from unittest.mock import patch

    async def nowhere():
        return
        yield  # pragma: no cover - makes this an async generator

    with patch("app.services.ai_usage.get_db_for_background", nowhere):
        yield


@pytest_asyncio.fixture
async def db_engine():
    """Create a test database engine."""
    engine = create_async_engine(
        TEST_DB_URL,
        echo=False,
    )

    # Create all tables
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            await conn.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
            await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Drop all tables
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            # Foreign keys between ai_conversations and stories form a cycle
            # that drop_all cannot order on PostgreSQL.
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
        else:
            await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a test database session."""
    async_session = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    async with async_session() as session:
        yield session
        await session.rollback()


@pytest.fixture
def world_tripwire():
    """Opt-in tripwire: fail when a commit touches a tracked model unnoted.

    Call ``world_tripwire.track(Model, resolver)`` to enable it per model; see
    ``tests/world_tripwire.py``.
    """
    tripwire = WorldTripwire()
    tripwire.install()
    try:
        yield tripwire
    finally:
        tripwire.uninstall()
    assert not tripwire.violations, tripwire.violations


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item: pytest.Item) -> None:
    """Arm a tripwire that was installed disarmed, once fixture setup is done."""
    tripwire = getattr(item, "_world_tripwire_to_arm", None)
    if tripwire is not None:
        tripwire.armed = True


@pytest.fixture
def story_tripwire(
    world_tripwire: WorldTripwire, request: pytest.FixtureRequest
) -> WorldTripwire:
    """Track ``Story`` and ``StoryLegacy``: a commit that changes a story's title,
    visibility, status or legacies, or adds or removes one, must note a change.

    Fixtures seed stories directly, so the wire is armed only when the test body
    starts; seed inline inside ``with story_tripwire.paused():``. Use with
    ``pytestmark = pytest.mark.usefixtures("story_tripwire")``.
    """
    world_tripwire.armed = False
    request.node._world_tripwire_to_arm = world_tripwire  # type: ignore[attr-defined]
    track_story_models(world_tripwire)
    return world_tripwire


@pytest.fixture
def media_tripwire(
    world_tripwire: WorldTripwire, request: pytest.FixtureRequest
) -> WorldTripwire:
    """Track ``Media``, ``MediaLegacy`` and ``StoryAttachment``: a commit that
    changes a field ``WorldMedia`` carries, deletes media, or adds or removes a
    gallery association or an attachment must note a change.

    Legacies come from rows the session already holds (never the database), so
    a write path loads the item's gallery rows and attachments first, as
    ``media_world_legacy_ids`` in the media service does. Fixtures seed rows
    directly, so the wire is armed only when the test body starts; seed inline
    inside ``with media_tripwire.paused():``. Use with
    ``pytestmark = pytest.mark.usefixtures("media_tripwire")``.
    """
    world_tripwire.armed = False
    request.node._world_tripwire_to_arm = world_tripwire  # type: ignore[attr-defined]
    track_media_models(world_tripwire)
    return world_tripwire


@pytest.fixture
def knowledge_tripwire(world_tripwire: WorldTripwire) -> WorldTripwire:
    """Track the ``kg_*`` models: a commit that touches them must note a change.

    ``KgNode`` and ``KgClaim`` carry ``legacy_id``. Evidence rows and marks
    reach it through their claim, read from the session's identity map (never
    the database, which a listener cannot await); every write path loads the
    claim first. Use with ``pytestmark = pytest.mark.usefixtures(...)``.
    """

    def via_claim(instance: Any) -> list[UUID | None]:
        session = object_session(instance)
        if session is None:
            return []
        claim = session.identity_map.get(identity_key(KgClaim, instance.claim_id))
        return [claim.legacy_id if claim is not None else None]

    world_tripwire.track(KgNode)
    world_tripwire.track(KgClaim)
    world_tripwire.track(KgClaimEvidence, via_claim)
    world_tripwire.track(KgClaimVote, via_claim)
    return world_tripwire


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create a test client with database override."""
    from unittest.mock import AsyncMock, patch

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    # Mock both get_db_for_background and index_story_chunks to avoid background task issues in tests.
    # Boundary mints (app.services.story_version, e.g. approve_draft/restore_version/
    # accept_session/start_session) also schedule their own post-commit
    # get_db_for_background/index_story_chunks/generate_change_summary work --
    # mocked here too so route-level tests never make a real DB connection,
    # search index call, or LLM call from a background task.
    with (
        patch("app.routes.story.get_db_for_background") as mock_get_db_bg,
        patch("app.routes.story.index_story_chunks", new_callable=AsyncMock),
        patch("app.services.story_version.get_db_for_background") as mock_get_db_bg2,
        # Usage scopes write the AI usage ledger in a fresh background session;
        # point it at the test session so route tests record rows in the test DB.
        patch("app.services.ai_usage.get_db_for_background") as mock_get_db_usage,
        patch("app.services.story_version.index_story_chunks", new_callable=AsyncMock),
        patch(
            "app.services.story_version.generate_change_summary",
            new_callable=AsyncMock,
        ) as mock_generate_change_summary,
    ):
        # Make get_db_for_background return the test session
        async def mock_bg_db():
            yield db_session

        # `_finalize_mint()` schedules two independent background closures
        # (reindex + change-summary upgrade) that each call
        # `get_db_for_background()` separately -- a `side_effect` factory
        # (rather than a single pre-materialized `return_value` generator)
        # ensures the second call gets a fresh, un-exhausted generator.
        async def mock_bg_db2():
            yield db_session

        mock_get_db_bg.return_value = mock_bg_db()
        mock_get_db_bg2.side_effect = mock_bg_db2

        # Usage writes get their own sessions on the test engine: scopes for
        # intent analysis and embeddings exit concurrently, and one shared
        # session cannot flush two writers at once.
        usage_session_factory = async_sessionmaker(
            bind=db_session.bind, class_=AsyncSession, expire_on_commit=False
        )

        async def mock_usage_db():
            async with usage_session_factory() as usage_db:
                yield usage_db

        mock_get_db_usage.side_effect = mock_usage_db

        # Real change-summary generation calls out to an LLM provider;
        # short-circuit it to the deterministic fallback text so background
        # summary upgrades never depend on a reachable provider in tests.
        mock_generate_change_summary.side_effect = (
            lambda *, old_content, new_content, user_id, source, source_version=None, **_: (
                fallback_summary(source, source_version)
            )
        )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> User:
    """Create a test user."""
    user = User(
        email="test@example.com",
        google_id="google_test_123",
        provider="google",
        provider_id="google_test_123",
        name="Test User",
        username="test-user-0001",
        avatar_url="https://example.com/avatar.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_user_2(db_session: AsyncSession) -> User:
    """Create a second test user."""
    user = User(
        email="test2@example.com",
        google_id="google_test_456",
        provider="google",
        provider_id="google_test_456",
        name="Test User 2",
        username="test-user-2-0002",
        avatar_url="https://example.com/avatar2.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_user_3(db_session: AsyncSession) -> User:
    """Create a third test user."""
    user = User(
        email="test3@example.com",
        google_id="google_test_789",
        provider="google",
        provider_id="google_test_789",
        name="Test User 3",
        username="test-user-3-0003",
        avatar_url="https://example.com/avatar3.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_user_4(db_session: AsyncSession) -> User:
    """Create a fourth test user."""
    user = User(
        email="test4@example.com",
        google_id="google_test_012",
        provider="google",
        provider_id="google_test_012",
        name="Test User 4",
        username="test-user-4-0004",
        avatar_url="https://example.com/avatar4.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


def create_auth_headers_for_user(user: User) -> dict[str, str]:
    """Create authentication headers for a specific user."""
    settings = get_settings()

    now = datetime.now(timezone.utc)
    session_data = SessionData(
        user_id=user.id,
        provider=user.provider,
        provider_id=user.provider_id,
        email=user.email,
        name=user.name,
        username=user.username,
        avatar_url=user.avatar_url,
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )

    cookie_name, cookie_value = create_session_cookie(settings, session_data)
    return {"Cookie": f"{cookie_name}={cookie_value}"}


@pytest.fixture
def auth_headers(test_user: User) -> dict[str, str]:
    """Create authentication headers for test user."""
    return create_auth_headers_for_user(test_user)


@pytest_asyncio.fixture
async def test_person(db_session: AsyncSession) -> Person:
    """Create a test person."""
    person = Person(canonical_name="Test Legacy")
    db_session.add(person)
    await db_session.commit()
    await db_session.refresh(person)
    return person


@pytest_asyncio.fixture
async def test_legacy(
    db_session: AsyncSession, test_user: User, test_person: Person
) -> Legacy:
    """Create a test legacy with creator membership.

    Note: Created as public for backwards compatibility with tests
    that don't pass user_id to search functions.
    """
    legacy = Legacy(
        name="Test Legacy",
        birth_date=None,
        death_date=None,
        biography="Test biography",
        created_by=test_user.id,
        visibility="public",
        person_id=test_person.id,
    )
    db_session.add(legacy)
    await db_session.flush()

    # Add creator as member
    member = LegacyMember(
        legacy_id=legacy.id,
        user_id=test_user.id,
        role="creator",
    )
    db_session.add(member)
    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


@pytest_asyncio.fixture
async def test_legacy_with_pending(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
) -> Legacy:
    """Create a test legacy with a pending join request."""
    person = Person(canonical_name="Legacy with Pending")
    db_session.add(person)
    await db_session.flush()

    legacy = Legacy(
        name="Legacy with Pending",
        birth_date=None,
        death_date=None,
        biography="Test biography",
        created_by=test_user.id,
        person_id=person.id,
    )
    db_session.add(legacy)
    await db_session.flush()

    # Add creator as member
    creator_member = LegacyMember(
        legacy_id=legacy.id,
        user_id=test_user.id,
        role="creator",
    )
    db_session.add(creator_member)

    # Add pending member
    pending_member = LegacyMember(
        legacy_id=legacy.id,
        user_id=test_user_2.id,
        role="pending",
    )
    db_session.add(pending_member)

    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


@pytest_asyncio.fixture
async def test_legacy_2(db_session: AsyncSession, test_user: User) -> Legacy:
    """Create a second test legacy for multi-legacy scenarios."""
    person = Person(canonical_name="Second Legacy")
    db_session.add(person)
    await db_session.flush()

    legacy = Legacy(
        name="Second Legacy",
        created_by=test_user.id,
        visibility="private",
        person_id=person.id,
    )
    db_session.add(legacy)
    await db_session.flush()

    member = LegacyMember(
        legacy_id=legacy.id,
        user_id=test_user.id,
        role="creator",
    )
    db_session.add(member)
    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


@pytest_asyncio.fixture
async def test_story(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Story:
    """Create a test story with private visibility."""
    story = Story(
        author_id=test_user.id,
        title="Test Story",
        content="This is test story content.",
        visibility="private",
    )
    db_session.add(story)
    await db_session.flush()

    # Create association with legacy
    story_legacy = StoryLegacy(
        story_id=story.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(story_legacy)

    # Create v1 version
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=story.author_id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id

    await db_session.commit()
    await db_session.refresh(story)
    return story


@pytest_asyncio.fixture
async def test_story_public(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Story:
    """Create a test story with public visibility."""
    story = Story(
        author_id=test_user.id,
        title="Public Test Story",
        content="This is a public test story content in markdown.",
        visibility="public",
    )
    db_session.add(story)
    await db_session.flush()

    # Create association with legacy
    story_legacy = StoryLegacy(
        story_id=story.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(story_legacy)

    # Create v1 version
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=story.author_id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id

    await db_session.commit()
    await db_session.refresh(story)
    return story


@pytest_asyncio.fixture
async def test_story_private(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Story:
    """Create a test story with private visibility."""
    story = Story(
        author_id=test_user.id,
        title="Private Test Story",
        content="This is a private test story content.",
        visibility="private",
    )
    db_session.add(story)
    await db_session.flush()

    # Create association with legacy
    story_legacy = StoryLegacy(
        story_id=story.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(story_legacy)

    # Create v1 version
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=story.author_id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id

    await db_session.commit()
    await db_session.refresh(story)
    return story


@pytest_asyncio.fixture
async def test_story_personal(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Story:
    """Create a test story with personal visibility."""
    story = Story(
        author_id=test_user.id,
        title="Personal Test Story",
        content="This is a personal test story content.",
        visibility="personal",
    )
    db_session.add(story)
    await db_session.flush()

    # Create association with legacy
    story_legacy = StoryLegacy(
        story_id=story.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(story_legacy)

    # Create v1 version
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=story.author_id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id

    await db_session.commit()
    await db_session.refresh(story)
    return story


@pytest_asyncio.fixture
async def test_story_with_evolution(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Story:
    """Create a test story with an active evolution session."""
    story = Story(
        author_id=test_user.id,
        title="Story With Evolution",
        content="This is a story with an active evolution session.",
        visibility="private",
    )
    db_session.add(story)
    await db_session.flush()

    # Create association with legacy
    story_legacy = StoryLegacy(
        story_id=story.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(story_legacy)

    # Create v1 version
    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=story.author_id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id

    # Create an AI conversation for the session
    conversation = AIConversation(
        user_id=test_user.id,
        persona_id="biographer",
    )
    db_session.add(conversation)
    await db_session.flush()

    # Create an active evolution session
    evo_session = StoryEvolutionSession(
        story_id=story.id,
        base_version_number=1,
        conversation_id=conversation.id,
        phase="elicitation",
        created_by=test_user.id,
    )
    db_session.add(evo_session)

    await db_session.commit()
    await db_session.refresh(story)
    return story


@pytest_asyncio.fixture
async def test_media(
    db_session: AsyncSession,
    test_user: User,
    test_legacy: Legacy,
) -> Media:
    """Create a test media item."""
    media = Media(
        owner_id=test_user.id,
        filename="test-image.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"user/{test_user.id}/test-media-id.jpg",
        confirmed_at=datetime.now(timezone.utc),
        prepared_at=datetime.now(timezone.utc),
    )
    db_session.add(media)
    await db_session.flush()

    # Create association with legacy
    media_legacy = MediaLegacy(
        media_id=media.id,
        legacy_id=test_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(media_legacy)
    await db_session.commit()
    await db_session.refresh(media)
    return media


@pytest_asyncio.fixture
async def knowledge_graph(db_engine) -> AsyncGenerator[PostgresKnowledgeGraph, None]:
    """A PostgresKnowledgeGraph over the test database's ``kg_edges`` view."""
    async with db_engine.begin() as conn:
        await conn.exec_driver_sql(kg_edges_view_sql(db_engine.dialect.name))

    yield PostgresKnowledgeGraph(
        async_sessionmaker(bind=db_engine, class_=AsyncSession, expire_on_commit=False)
    )

    async with db_engine.begin() as conn:
        await conn.exec_driver_sql("DROP VIEW IF EXISTS kg_edges")


@pytest_asyncio.fixture
async def kg_world(
    db_session: AsyncSession,
    knowledge_graph: PostgresKnowledgeGraph,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
    test_legacy_2: Legacy,
) -> World:
    """Seeded knowledge world (see tests/kg_support.py)."""
    return await seed_world(
        db_session, test_user, test_user_2, test_legacy, test_legacy_2
    )
