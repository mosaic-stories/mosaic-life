"""One letter through publication (14.3) or export and deletion (14.6)."""

import os
from operator import itemgetter
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.capture import Capture
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.user import User
from tests.kg_support import World
from tests.routes.test_ai_usage_routes import (
    _chat_patches,
    _create_conversation,
    _usage_rows,
)
from tests.services.test_capture_page_read import (
    BODY,
    PAGES,
    Sessions,
    _claim_and_run,
    _image,
    no_indexing,  # noqa: F401
    reader,  # noqa: F401
    reading_on,  # noqa: F401
    sessions,  # noqa: F401
)
from tests.test_world_captures_routes import _create, _h
from tests.test_world_derived_texts import _assert_same_refusal, _get, _missing
from tests.test_world_media_routes import _base, _confirm
from tests.test_world_media_routes import _create as _start_upload

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("reader", "media_tripwire", "story_tripwire"),
]


async def _letter(
    client: AsyncClient, factory: Sessions, author: User, legacy: Legacy
) -> tuple[Capture, list[str]]:
    pages = []
    for i in range(3):
        image = _image(i)
        response = await _start_upload(
            client,
            author,
            legacy,
            size=len(image),
            content_type="image/png",
            filename=f"{i}.png",
        )
        assert response.status_code == 201
        upload = response.json()
        put = await client.put(
            upload["upload_url"],
            content=image,
            headers={**_h(author), **upload["upload_headers"]},
        )
        assert put.status_code == 200
        confirmed = await _confirm(client, author, legacy, upload["media_id"])
        assert confirmed.status_code == 200
        pages.append(upload["media_id"])

    created = await _create(client, author, legacy, pages)
    assert created.status_code == 202
    queued = created.json()
    assert queued["status"] == "pending"
    assert [p["media_id"] for p in queued["pages"]] == pages
    async with factory() as db:
        if os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"):
            assert db.get_bind().dialect.name == "postgresql"
        capture = await db.get(Capture, UUID(queued["id"]))
        assert capture is not None and capture.job_id is not None
        await _claim_and_run(factory, capture.job_id)
        await db.refresh(capture)

    poll = await client.get(
        f"{_base(legacy)}/captures/{capture.id}", headers=_h(author)
    )
    assert poll.status_code == 200
    assert poll.json()["status"] == "ready"
    assert capture.story_id and poll.json()["story_id"] == str(capture.story_id)
    return capture, pages


async def test_private_capture_publication(
    client: AsyncClient,
    sessions: Sessions,  # noqa: F811
    kg_world: World,
) -> None:
    author, observer, legacy = kg_world.member, kg_world.owner, kg_world.legacy
    mine, theirs = _h(author), _h(observer)
    base = _base(legacy)
    before = await client.get(f"{base}/world", headers=theirs)
    assert before.status_code == 200
    conditional = {**theirs, "If-None-Match": before.headers["etag"]}

    capture, pages = await _letter(client, sessions, author, legacy)
    story_id = str(capture.story_id)
    unchanged = await client.get(f"{base}/world", headers=conditional)
    assert unchanged.status_code == 304
    assert unchanged.headers["etag"] == before.headers["etag"]
    listed = await client.get(f"/api/stories/?legacy_id={legacy.id}", headers=theirs)
    assert listed.status_code == 200
    ids = {story["id"] for story in listed.json()}
    assert str(kg_world.chicago_story.id) in ids and story_id not in ids
    missing = await _missing(client, observer, legacy)
    for page in pages:
        _assert_same_refusal(await _get(client, observer, legacy, UUID(page)), missing)
        denied = await client.get(f"{base}/media/{page}/content", headers=theirs)
        assert denied.status_code == 404

    story_url = f"/api/stories/{story_id}"
    draft = await client.get(story_url, headers=mine)
    assert draft.status_code == 200
    assert draft.json()["status"] == "draft" and draft.json()["content"] == BODY
    evolve = f"{story_url}/evolution"
    start = await client.post(evolve, json={"persona_id": "biographer"}, headers=mine)
    assert start.status_code == 201
    saved = await client.post(
        f"{evolve}/save-draft",
        json={"title": "Letter", "content": draft.json()["content"]},
        headers=mine,
    )
    assert saved.status_code == 200
    audience = await client.get(f"{base}/stories/{story_id}/audience", headers=mine)
    assert audience.status_code == 200
    publish = await client.post(
        f"{evolve}/{start.json()['id']}/accept",
        json={
            "visibility": "private",
            "confirmed_audience": audience.json()["audience_version"],
        },
        headers=mine,
    )
    assert publish.status_code == 200
    changed = await client.get(f"{base}/world", headers=conditional)
    assert changed.status_code == 200
    assert changed.headers["etag"] != before.headers["etag"]
    story = next(s for s in changed.json()["stories"] if s["id"] == story_id)
    assert story["status"] == "published" and story["visibility"] == "private"
    assert [
        a["media_id"] for a in story["attachments"] if a["role"] == "source"
    ] == pages
    published = await client.get(story_url, headers=theirs)
    assert published.status_code == 200 and published.json()["content"] == BODY
    for i, page in enumerate(pages):
        link = await client.get(f"{base}/media/{page}/content", headers=theirs)
        assert link.status_code == 307
        image = await client.get(link.headers["location"], headers=theirs)
        assert image.status_code == 200 and image.content == _image(i)
        texts = await _get(client, observer, legacy, UUID(page))
        assert texts.status_code == 200
        [text] = texts.json()
        assert text["kind"] == "transcription" and text["text"] == PAGES[i]


async def test_capture_export_and_draft_deletion(
    client: AsyncClient,
    db_session: AsyncSession,
    sessions: Sessions,  # noqa: F811
    kg_world: World,
) -> None:
    author, legacy = kg_world.member, kg_world.legacy
    mine = _h(author)
    capture, pages = await _letter(client, sessions, author, legacy)
    conversation = await _create_conversation(client, mine, legacy)
    registry, context, memory = _chat_patches()
    with registry, context, memory:
        reply = await client.post(
            f"/api/ai/conversations/{conversation}/messages",
            json={"content": "Tell me about her."},
            headers=mine,
        )
    assert reply.status_code == 200 and '"type":"done"' in reply.text
    rows = await _usage_rows(db_session)
    for row in rows:
        assert row.user_id == author.id and row.legacy_id == legacy.id
        assert row.provider == "fake" and row.key_source == "instance"
        if row.operation == "page.read":
            assert row.job_id == capture.job_id
    expected = [
        ("chat.message", "chat-model", 40, 17, None),
        *(("page.read", "fake-sonnet", 1000 + i, 50 + i, 1) for i in range(3)),
    ]
    assert (
        sorted(
            (r.operation, r.model, r.input_tokens, r.output_tokens, r.images)
            for r in rows
        )
        == expected
    )

    # Same legacy, different owner's records in all three sections.
    await _letter(client, sessions, kg_world.owner, legacy)
    with patch("app.services.settings.send_data_export_email"):
        request = await client.post("/api/users/me/export", headers=mine)
    assert request.status_code == 200
    download = await client.get(
        urlsplit(request.json()["download_url"]).path, headers=mine
    )
    assert download.status_code == 200
    data = download.json()
    [record] = data["captures"]
    assert record["id"] == str(capture.id)
    assert record["kind"] == "page" and record["status"] == "ready"
    assert record["story_id"] == str(capture.story_id)
    assert record["pages"] == [
        {"media_id": page, "position": i} for i, page in enumerate(pages)
    ]
    texts = data["derived_texts"]
    assert sorted((t["media_id"], t["text"]) for t in texts) == sorted(
        zip(pages, PAGES, strict=True)
    )
    assert all(
        t["kind"] == "transcription"
        and t["language"] == "en"
        and t["model"] == "fake-sonnet"
        for t in texts
    )
    usage = data["ai_usage"]
    assert all(
        r["legacy_id"] == str(legacy.id)
        and r["key_source"] == "instance"
        and r["provider"] == "fake"
        for r in usage
    )
    units = itemgetter("operation", "model", "input_tokens", "output_tokens", "images")
    assert sorted(units(r) for r in usage) == expected

    deleted = await client.delete(f"/api/stories/{capture.story_id}", headers=mine)
    assert deleted.status_code == 204
    async with sessions() as db:
        assert await db.get(Story, capture.story_id) is None
        retained = await db.get(Capture, capture.id)
        assert retained and retained.story_id is None and retained.user_id == author.id
        for i, page in enumerate(pages):
            media = await db.get(Media, UUID(page))
            assert media and media.owner_id == author.id
            assert (
                Path(get_settings().local_media_path) / media.storage_path
            ).read_bytes() == _image(i)
            result = await _get(client, author, legacy, UUID(page))
            assert result.status_code == 200
            [text] = result.json()
            assert text["text"] == PAGES[i]
    after = await client.get(f"{_base(legacy)}/captures/{capture.id}", headers=mine)
    assert after.status_code == 200 and after.json()["story_id"] is None
    assert [p["media_id"] for p in after.json()["pages"]] == pages
