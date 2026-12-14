"""Capture visibility guarantees (page-to-story task 8.4).

``story-capture`` spec: a capture is private to its member and creating,
reading or progressing it changes nothing another member can observe; a read
capture becomes an author-only draft whose pages stay hidden until it is
published. ``derived-text`` spec: derived text is never a knowledge source.

The capture routes (task 9.1) do not exist yet, so captures are driven at the
service level: rows are inserted, ``page.read`` is enqueued and run through the
real worker path (``claim_next`` and ``JobWorker.run_job``) with a fake
provider and the local storage adapter, and "write it myself" calls
``draft_by_hand``. The observer reads through the real World snapshot route and
the story list route.
"""

from __future__ import annotations

import ast
import io
import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.adapters.ai import (
    AIProviderError,
    GenerateMessage,
    GenerateResult,
    Usage,
)
from app.config import get_settings
from app.jobs import claim_next, enqueue
from app.jobs.worker import JobWorker
from app.models.capture import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_READY,
    STATUS_WAITING,
    Capture,
    CaptureMedia,
)
from app.models.job import Job
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.user import User
from app.services import world_snapshot as ws
from app.services.capture import draft as draft_module, page_read
from app.services.capture.draft import draft_by_hand
from app.services.media_access import can_read_media
from app.services.story_version import story_legacy_ids
from app.services.world_changes import note_story_fanout
from tests.conftest import create_auth_headers_for_user
from tests.test_media_access import _legacy, _member, _story, _user
from tests.world_tripwire import WorldTripwire

# The capture tests run under both tripwires: every write the capture path
# makes (the draft's story, its source attachments) must note its World change.
capture_test = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]

Sessions = async_sessionmaker[AsyncSession]

T0 = datetime(2020, 1, 1, tzinfo=UTC)
WORKER = "host:1:aaaaaaaa"
PAGE_TEXT = "Dear Ruth,\nUncle Albert came home today."


class FakeReader:
    """An LLM provider that reads every page as ``PAGE_TEXT``, or fails."""

    supports_images = True

    def __init__(self) -> None:
        self.calls = 0
        self.fail: BaseException | None = None

    async def generate(
        self,
        messages: list[GenerateMessage],
        system_prompt: str,
        model_id: str,
        max_tokens: int = 1024,
    ) -> GenerateResult:
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        return GenerateResult(
            text=f"en\n{PAGE_TEXT}\n",
            usage=Usage(input_tokens=1000, output_tokens=50),
            provider="fake",
            model="fake-sonnet",
        )


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )


@pytest.fixture(autouse=True)
def no_indexing() -> Iterator[AsyncMock]:
    """Indexing after the draft commits, without a background session."""

    async def _no_db() -> AsyncIterator[object]:
        yield object()

    with (
        patch.object(draft_module, "get_db_for_background", _no_db),
        patch.object(
            draft_module, "index_story_chunks", new_callable=AsyncMock
        ) as index,
    ):
        yield index


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> FakeReader:
    fake = FakeReader()
    registry = SimpleNamespace(get_llm_provider=lambda region=None: fake)
    monkeypatch.setattr(page_read, "get_provider_registry", lambda: registry)
    monkeypatch.setattr(get_settings(), "page_reading_enabled", True)
    return fake


# --------------------------------------------------------------------------
# Scene and capture life-cycle helpers
# --------------------------------------------------------------------------


class Scene:
    def __init__(
        self, legacy: Legacy, creator: User, author: User, observer: User
    ) -> None:
        self.legacy = legacy
        self.creator = creator  # wrote the one published story
        self.author = author  # advocate; makes the captures
        self.observer = observer  # advocate; another member of the legacy


async def _scene(sessions: Sessions, tripwire: WorldTripwire) -> Scene:
    """A legacy with a published story, its capturing member and an observer."""
    with tripwire.paused():
        async with sessions() as db:
            creator = await _user(db, "creator")
            legacy = await _legacy(db, "Capture Visibility Legacy", creator)
            author = await _user(db, "author")
            observer = await _user(db, "observer")
            await _member(db, legacy, author, "advocate")
            await _member(db, legacy, observer, "advocate")
            # Something the observer can see, so the snapshot is not empty.
            await _story(db, author=creator, legacy=legacy, visibility="private")
            await db.commit()
    return Scene(legacy, creator, author, observer)


def _image() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (120, 60), "white").save(out, format="PNG")
    return out.getvalue()


async def _capture(
    sessions: Sessions, tripwire: WorldTripwire, scene: Scene, *, pages: int = 2
) -> tuple[Capture, list[Media], Job]:
    """The author's capture of private page uploads, with ``page.read`` queued.

    Mirrors what ``createCapture`` (task 9.1) will write: confirmed private
    uploads with the legacy as their origin and no gallery row, the capture
    and its pages, and the job in the same transaction.
    """
    root = Path(get_settings().local_media_path)
    with tripwire.paused():
        async with sessions() as db:
            media: list[Media] = []
            for page in range(pages):
                path = f"user/{scene.author.id}/{uuid4()}.png"
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(_image())
                item = Media(
                    owner_id=scene.author.id,
                    filename=f"page-{page}.png",
                    content_type="image/png",
                    size_bytes=1024,
                    storage_path=path,
                    confirmed_at=datetime.now(UTC),
                    prepared_at=datetime.now(UTC),
                    upload_legacy_id=scene.legacy.id,
                )
                db.add(item)
                await db.flush()
                media.append(item)
            capture = Capture(
                legacy_id=scene.legacy.id,
                user_id=scene.author.id,
                kind="page",
                status=STATUS_PENDING,
            )
            db.add(capture)
            await db.flush()
            for position, item in enumerate(media):
                db.add(
                    CaptureMedia(
                        capture_id=capture.id, media_id=item.id, position=position
                    )
                )
            job = await enqueue(
                db,
                "page.read",
                {"capture_id": str(capture.id)},
                user_id=scene.author.id,
                legacy_id=scene.legacy.id,
                dedupe_key=f"capture:{capture.id}",
                run_after=T0,
            )
            capture.job_id = job.id
            await db.commit()
    return capture, media, job


async def _run_next(sessions: Sessions, job_id: UUID) -> None:
    worker = JobWorker(
        session_factory=sessions,
        idle_sleep_seconds=0.01,
        heartbeat_seconds=60,
        grace_seconds=0.05,
        concurrency=1,
        worker_id=WORKER,
    )
    job = await claim_next(worker.worker_id, session_factory=sessions)
    assert job is not None and job.id == job_id
    await worker.run_job(job)


async def _capture_row(sessions: Sessions, capture_id: UUID) -> Capture:
    async with sessions() as db:
        row = await db.get(Capture, capture_id)
        assert row is not None
        return row


async def _head(sessions: Sessions, legacy: Legacy) -> int:
    async with sessions() as db:
        return await ws.read_head(db, legacy.id)


# --------------------------------------------------------------------------
# Observer reads
# --------------------------------------------------------------------------


async def _snapshot(
    client: AsyncClient,
    db_session: AsyncSession,
    user: User,
    legacy: Legacy,
    *,
    etag: str | None = None,
) -> Response:
    # The route's session must not answer from rows it loaded earlier.
    db_session.expire_all()
    headers = create_auth_headers_for_user(user)
    if etag:
        headers["If-None-Match"] = etag
    return await client.get(
        f"/api/world/v1/legacies/{legacy.id}/world", headers=headers
    )


async def _story_list_ids(
    client: AsyncClient, db_session: AsyncSession, user: User, legacy: Legacy
) -> set[str]:
    db_session.expire_all()
    response = await client.get(
        "/api/stories/",
        params={"legacy_id": str(legacy.id)},
        headers=create_auth_headers_for_user(user),
    )
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()}


async def _can_read(sessions: Sessions, media: Media, user: User) -> bool:
    async with sessions() as db:
        row = await db.get(Media, media.id)
        assert row is not None
        allowed, _reason = await can_read_media(db, row, user.id)
        return allowed


def _ids(body: dict[str, Any], collection: str) -> set[str]:
    return {item["id"] for item in body[collection]}


# --------------------------------------------------------------------------
# 1. Another member's snapshot ETag is unchanged across a capture's life
# --------------------------------------------------------------------------


class TestObserverSnapshotUnchanged:
    pytestmark = capture_test

    async def test_capture_life_answers_304_to_another_member(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        sessions: Sessions,
        reader: FakeReader,
        story_tripwire: WorldTripwire,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        scene = await _scene(sessions, story_tripwire)
        first = await _snapshot(client, db_session, scene.observer, scene.legacy)
        assert first.status_code == 200, first.text
        etag = first.headers["etag"]
        author_first = await _snapshot(client, db_session, scene.author, scene.legacy)
        head_before = await _head(sessions, scene.legacy)

        async def still_304(step: str) -> None:
            again = await _snapshot(
                client, db_session, scene.observer, scene.legacy, etag=etag
            )
            assert again.status_code == 304, f"{step}: {again.status_code}"
            assert again.headers["etag"] == etag, step

        # A. Created and queued.
        ready, ready_pages, ready_job = await _capture(sessions, story_tripwire, scene)
        await still_304("capture created")

        # A. Read to a ready draft.
        await _run_next(sessions, ready_job.id)
        assert (await _capture_row(sessions, ready.id)).status == STATUS_READY
        assert reader.calls == len(ready_pages)
        await still_304("page.read made the draft")

        # B. Reading fails for good.
        failed, _, failed_job = await _capture(sessions, story_tripwire, scene)
        reader.fail = AIProviderError(
            "unreadable", retryable=False, code="invalid_request", provider="fake"
        )
        await _run_next(sessions, failed_job.id)
        assert (await _capture_row(sessions, failed.id)).status == STATUS_FAILED
        await still_304("page.read failed")

        # B. "Write it myself" from failed.
        async with sessions() as db:
            await draft_by_hand(db, await _capture_row(sessions, failed.id))
        assert (await _capture_row(sessions, failed.id)).status == STATUS_READY
        await still_304("drafted by hand from failed")

        # C. Reading off: waiting, then "write it myself".
        reader.fail = None
        waiting, _, waiting_job = await _capture(sessions, story_tripwire, scene)
        monkeypatch.setattr(get_settings(), "page_reading_enabled", False)
        await _run_next(sessions, waiting_job.id)
        assert (await _capture_row(sessions, waiting.id)).status == STATUS_WAITING
        await still_304("page.read waiting")

        async with sessions() as db:
            await draft_by_hand(db, await _capture_row(sessions, waiting.id))
        assert (await _capture_row(sessions, waiting.id)).status == STATUS_READY
        await still_304("drafted by hand from waiting")

        # The drafts were written and noted in the log (so something did
        # happen), and the author's own view changed: the 304s are not
        # because nothing changed.
        assert await _head(sessions, scene.legacy) > head_before
        author_now = await _snapshot(
            client,
            db_session,
            scene.author,
            scene.legacy,
            etag=author_first.headers["etag"],
        )
        assert author_now.status_code == 200


# --------------------------------------------------------------------------
# 2. The draft and its pages are hidden from another member until published
# --------------------------------------------------------------------------


class TestDraftHiddenUntilPublished:
    pytestmark = capture_test

    async def test_draft_and_pages_absent_for_another_member(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        sessions: Sessions,
        reader: FakeReader,
        story_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(sessions, story_tripwire)
        capture, pages, job = await _capture(sessions, story_tripwire, scene)
        await _run_next(sessions, job.id)
        story_id = (await _capture_row(sessions, capture.id)).story_id
        assert story_id is not None
        page_ids = {str(p.id) for p in pages}

        # The author sees their draft and its pages in the snapshot.
        mine = await _snapshot(client, db_session, scene.author, scene.legacy)
        assert mine.status_code == 200, mine.text
        assert str(story_id) in _ids(mine.json(), "stories")
        assert page_ids <= _ids(mine.json(), "media")
        for page in pages:
            assert await _can_read(sessions, page, scene.author)

        # Another member sees neither, in the story list or the snapshot,
        # and cannot read the pages.
        listed = await _story_list_ids(client, db_session, scene.observer, scene.legacy)
        assert str(story_id) not in listed
        theirs = await _snapshot(client, db_session, scene.observer, scene.legacy)
        assert theirs.status_code == 200, theirs.text
        body = theirs.json()
        assert str(story_id) not in _ids(body, "stories")
        assert not page_ids & _ids(body, "media")
        assert str(capture.id) not in theirs.text
        for story in body["stories"]:
            assert not page_ids & {a["media_id"] for a in story.get("attachments", [])}
        for page in pages:
            assert not await _can_read(sessions, page, scene.observer)
        # TODO(9.2): add the route-level test that the observer's
        # listDerivedTexts (GET .../media/{media_id}/derived-texts) for these
        # pages answers 404, the same as for a media id that does not exist.

        # Published (as the evolve path does: status and a story fan-out), the
        # draft and its pages reach the other member: the hiding above was the
        # draft status, not a test that could never see them.
        async with sessions() as db:
            story = await db.get(Story, story_id)
            assert story is not None and story.visibility == "private"
            story.status = "published"
            await note_story_fanout(
                db, story_id, await story_legacy_ids(db, story_id), "story.updated"
            )
            await db.commit()

        listed = await _story_list_ids(client, db_session, scene.observer, scene.legacy)
        assert str(story_id) in listed
        published = await _snapshot(
            client,
            db_session,
            scene.observer,
            scene.legacy,
            etag=theirs.headers["etag"],
        )
        assert published.status_code == 200
        assert str(story_id) in _ids(published.json(), "stories")
        assert page_ids <= _ids(published.json(), "media")
        for page in pages:
            assert await _can_read(sessions, page, scene.observer)


# --------------------------------------------------------------------------
# 3. Derived text is never a knowledge source (static scan)
# --------------------------------------------------------------------------

APP = Path(__file__).resolve().parents[1] / "app"

# Knowledge gathering, retrieval, graph and AI-context modules, and the World
# reads of the knowledge layer. None may read derived text. Listed by hand: a
# new module on these paths must be added here consciously.
KNOWLEDGE_MODULES = (
    # gathering (ingestion, chunking, extraction, the knowledge write layer)
    "services/ingestion.py",
    "services/chunking.py",
    "services/entity_extraction.py",
    "services/knowledge.py",
    "services/knowledge_backfill.py",
    "services/graph_sync.py",
    "services/context_extractor.py",
    # retrieval and the knowledge read layer
    "services/retrieval.py",
    "services/knowledge_read.py",
    "adapters/knowledge_graph.py",
    "adapters/search.py",
    # graph and AI conversation context
    "services/graph_context.py",
    "services/graph_traversal.py",
    "services/graph_access_filter.py",
    "services/intent_analyzer.py",
    "services/relationship_context.py",
    "services/memory.py",
    "services/ai.py",
    "services/story_writer.py",
    "services/story_evolution.py",
    "services/change_summary.py",
    "adapters/storytelling.py",
    "config/personas.py",
    "routes/ai.py",
    "routes/graph_context.py",
    "routes/story_context.py",
    "routes/rewrite.py",
    "routes/story_evolution.py",
    # World reads of the knowledge layer
    "services/world_snapshot.py",
    "services/world_waiting.py",
    "services/questions/catalog.py",
    "services/questions/ids.py",
    "services/questions/rank.py",
    "services/questions/read.py",
    "services/questions/respond.py",
    "services/questions/responses.py",
    "services/questions/rules.py",
    "routes/world_snapshot.py",
    "routes/world_knowledge.py",
    "routes/world_questions.py",
    "routes/world_waiting.py",
)

# Every module under app/ that may touch derived text. A new importer must be
# reviewed against the derived-text spec (never a knowledge source; read only
# under ``can_read_media``) and added here.
DERIVED_TEXT_MODULES = frozenset(
    {
        "models/__init__.py",  # registry export
        "models/derived_text.py",  # the model
        "services/capture/recording.py",  # owner-scoped transcript and draft only
        "services/capture/page_read.py",  # writes transcriptions
        "services/capture/draft.py",  # reads them into the member's draft
        "services/media.py",  # deletes them with their source
        "services/settings.py",  # account deletion and data export
        "services/derived_text.py",  # listDerivedTexts, under can_read_media (9.2)
        "routes/world_derived_texts.py",  # listDerivedTexts route (9.2)
        "services/world_media.py",  # description status and removal; never a knowledge source (photo-intake D6)
        "services/photos/describe.py",  # writes a requested photo description; never read by a model (photo-intake D6)
    }
)

DERIVED_NAMES = frozenset({"DerivedText", "derived_texts", "derived_text"})
DERIVED_MODULE = "derived_text"
DERIVED_STRING = re.compile(r"derived_?texts?", re.IGNORECASE)
TABLE_STRING = re.compile(r"\bderived_texts\b", re.IGNORECASE)


def _docstrings(tree: ast.Module) -> set[int]:
    nodes: list[ast.AST] = [tree]
    nodes += [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    found: set[int] = set()
    for node in nodes:
        body = getattr(node, "body", [])
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            found.add(id(body[0].value))
    return found


def _imports_derived_module(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        if node.module and DERIVED_MODULE in node.module.split("."):
            return True
        return any(alias.name == DERIVED_MODULE for alias in node.names)
    if isinstance(node, ast.Import):
        return any(DERIVED_MODULE in alias.name.split(".") for alias in node.names)
    return False


def _knowledge_hits(path: Path) -> list[str]:
    """Every reference to derived text: names, attributes, keywords, imports
    and string literals (raw SQL included). Docstrings are prose."""
    tree = ast.parse(path.read_text(), filename=str(path))
    docstrings = _docstrings(tree)
    hits: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if _imports_derived_module(node):
            hits.append(f"{line}: imports {DERIVED_MODULE}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            hits += [
                f"{line}: imports {a.name}"
                for a in node.names
                if a.name in DERIVED_NAMES
            ]
        elif isinstance(node, ast.Name) and node.id in DERIVED_NAMES:
            hits.append(f"{line}: name {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in DERIVED_NAMES:
            hits.append(f"{line}: attribute .{node.attr}")
        elif isinstance(node, ast.keyword) and node.arg in DERIVED_NAMES:
            hits.append(f"{line}: keyword {node.arg}=")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and DERIVED_STRING.search(node.value)
        ):
            hits.append(f"{line}: string {node.value[:60]!r}")
    return hits


def _touches_derived_text(path: Path) -> bool:
    """Whether a module uses the model or the table: imports the module, names
    ``DerivedText`` or a ``.derived_texts`` relationship, or has the table
    name in a string (raw SQL)."""
    tree = ast.parse(path.read_text(), filename=str(path))
    docstrings = _docstrings(tree)
    for node in ast.walk(tree):
        if _imports_derived_module(node):
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
            a.name == "DerivedText" for a in node.names
        ):
            return True
        if isinstance(node, ast.Name) and node.id == "DerivedText":
            return True
        if isinstance(node, ast.Attribute) and node.attr in (
            "DerivedText",
            "derived_texts",
        ):
            return True
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and (TABLE_STRING.search(node.value) or node.value == "DerivedText")
        ):
            return True
    return False


class TestDerivedTextIsNeverAKnowledgeSource:
    def test_knowledge_modules_exist(self) -> None:
        missing = [m for m in KNOWLEDGE_MODULES if not (APP / m).is_file()]
        assert not missing, f"renamed or removed; update this list: {missing}"

    @pytest.mark.parametrize("module", KNOWLEDGE_MODULES)
    def test_knowledge_module_never_references_derived_text(self, module: str) -> None:
        hits = _knowledge_hits(APP / module)
        assert not hits, (
            f"app/{module} references derived text, which must never reach "
            f"knowledge gathering, retrieval or AI context (derived-text "
            f"spec): {hits}"
        )

    def test_only_reviewed_modules_touch_derived_text(self) -> None:
        touching = {
            path.relative_to(APP).as_posix()
            for path in APP.rglob("*.py")
            if _touches_derived_text(path)
        }
        unreviewed = touching - DERIVED_TEXT_MODULES
        assert not unreviewed, (
            f"new modules touch derived text: {sorted(unreviewed)}. Review them "
            "against the derived-text spec (never a knowledge source; read "
            "only under can_read_media) and add them to DERIVED_TEXT_MODULES."
        )
        assert not set(KNOWLEDGE_MODULES) & DERIVED_TEXT_MODULES

    def test_scanner_catches_each_kind_of_reference(self, tmp_path: Path) -> None:
        samples = {
            "from ..models.derived_text import DerivedText": True,
            "from ..models import DerivedText": True,
            "from app.models import derived_text": True,
            "import app.models.derived_text": True,
            "x = models.DerivedText": True,
            "rows = media.derived_texts": True,
            "q = text('select text from derived_texts where media_id = :m')": True,
            "q = text('SELECT * FROM Derived_Texts')": True,
            "x = 'story_chunks'": False,
            '"""Never reads derived_texts."""': False,
        }
        for source, expected in samples.items():
            path = tmp_path / "sample.py"
            path.write_text(source + "\n")
            assert bool(_knowledge_hits(path)) is expected, source
            assert _touches_derived_text(path) is expected, source
