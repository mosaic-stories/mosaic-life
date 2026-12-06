"""Media delivery checks current grants and issues short-lived links.

story-attachments design D1 (owner decision, 2026-12-05) and the media-access
requirement "Withdrawal bounds new downloads": every request that delivers
media or issues a link to it is authorized against current grants, every new
download URL expires within 300 seconds of issuance, and responses carrying a
link are private and never stored. The clock is controlled: botocore's SigV4
clock and the local signer's clock both read ``Clock.now``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import botocore.auth
import pytest
from httpx import AsyncClient, Response
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import storage
from app.adapters.storage import (
    MEDIA_DOWNLOAD_URL_TTL_SECONDS,
    LocalStorageAdapter,
    get_storage_adapter,
    verify_local_download_url,
)
from app.config import get_settings
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from tests.conftest import create_auth_headers_for_user
from tests.test_media_access import _attach, _legacy, _media, _member, _story, _user

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
TTL = timedelta(seconds=MEDIA_DOWNLOAD_URL_TTL_SECONDS)
PRIVATE_NO_STORE = "private, no-store"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()

    def botocore_now(remove_tzinfo: bool = True) -> datetime:
        return c.now.replace(tzinfo=None) if remove_tzinfo else c.now

    monkeypatch.setattr(botocore.auth, "get_current_datetime", botocore_now)
    monkeypatch.setattr(storage, "_now", lambda: c.now.timestamp())
    return c


@pytest.fixture
def s3_backend(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Sign real SigV4 URLs offline. The configured lifetimes exceed the cap."""
    settings = get_settings()
    for name, value in {
        "storage_backend": "s3",
        "s3_media_bucket": "test-media-bucket",
        "aws_region": "us-east-1",
        "s3_endpoint_url": None,
        "s3_internal_endpoint_url": None,
        "s3_access_key_id": "AKIDTESTONLY",
        "s3_secret_access_key": "test-secret",
        "download_url_expiry_seconds": 900,
        "upload_url_expiry_seconds": 600,
    }.items():
        monkeypatch.setattr(settings, name, value)
    yield


def _issued_and_expiry(url: str) -> tuple[datetime, datetime]:
    """Issuance and expiry of an S3 presigned or local signed URL."""
    query = parse_qs(urlsplit(url).query)
    if "X-Amz-Date" in query:
        issued = datetime.strptime(query["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ")
        issued = issued.replace(tzinfo=UTC)
        return issued, issued + timedelta(seconds=int(query["X-Amz-Expires"][0]))
    expires = datetime.fromtimestamp(int(query["expires"][0]), tz=UTC)
    return expires - TTL, expires


def _assert_fresh(url: str | None, clock: Clock) -> None:
    """The URL was issued now and expires no later than 300 seconds from now."""
    assert url
    issued, expiry = _issued_and_expiry(url)
    assert issued == clock.now
    assert expiry <= clock.now + TTL


def _assert_private(response: Response) -> None:
    assert response.headers["cache-control"] == PRIVATE_NO_STORE


async def _content(
    client: AsyncClient, media: Media, headers: dict[str, str], **extra: str
) -> Response:
    return await client.get(
        f"/api/media/{media.id}/content",
        headers={**headers, **extra},
        follow_redirects=False,
    )


# ---------------------------------------------------------------------------
# Signers
# ---------------------------------------------------------------------------


async def test_s3_signer_caps_download_urls_at_300_seconds(
    clock: Clock, s3_backend: None
) -> None:
    adapter = get_storage_adapter()
    url = adapter.generate_download_url("users/a/photo.jpg")
    _assert_fresh(url, clock)
    assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == ["300"]

    # Upload lifetimes are independent of the download cap.
    upload = adapter.generate_upload_url("users/a/photo.jpg", "image/jpeg")
    assert parse_qs(urlsplit(upload).query)["X-Amz-Expires"] == ["600"]


async def test_local_link_is_valid_only_until_its_expiry(
    clock: Clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "download_url_expiry_seconds", 3600)
    adapter = LocalStorageAdapter(str(tmp_path), "", secret_key="k")
    url = adapter.generate_download_url("users/a/photo.jpg")
    _assert_fresh(url, clock)
    query = parse_qs(urlsplit(url).query)
    expires, signature = int(query["expires"][0]), query["signature"][0]

    def valid(path: str = "users/a/photo.jpg", sig: str | None = signature) -> bool:
        return verify_local_download_url("k", path, expires, sig)

    assert valid()
    clock.advance(MEDIA_DOWNLOAD_URL_TTL_SECONDS - 1)
    assert valid()
    clock.advance(1)  # issued + 300s: expired; using it never extended it
    assert not valid()

    clock.now = T0
    assert not valid(sig="0" * len(signature))
    assert not valid(sig=None)
    assert not valid(path="users/b/other.jpg")
    assert not verify_local_download_url(
        "other-key", "users/a/photo.jpg", expires, signature
    )


# ---------------------------------------------------------------------------
# Content route: thumbnails, inline images and resumed playback
# ---------------------------------------------------------------------------


async def _revoke_gallery(
    db: AsyncSession, legacy: Legacy, reader: User, _s: Story
) -> None:
    await db.execute(
        delete(LegacyMember).where(
            LegacyMember.legacy_id == legacy.id, LegacyMember.user_id == reader.id
        )
    )


async def _revoke_story_personal(
    db: AsyncSession, _legacy: Legacy, _reader: User, story: Story
) -> None:
    story.visibility = "personal"


async def _revoke_attachment(
    db: AsyncSession, _legacy: Legacy, _reader: User, story: Story
) -> None:
    await db.execute(
        delete(StoryAttachment).where(StoryAttachment.story_id == story.id)
    )


@pytest.mark.parametrize(
    ("via_gallery", "revoke"),
    [
        (True, _revoke_gallery),
        (False, _revoke_story_personal),
        (False, _revoke_attachment),
    ],
    ids=["gallery_membership_withdrawn", "story_turned_personal", "attachment_removed"],
)
async def test_next_content_request_after_revocation_is_404(
    client: AsyncClient,
    db_session: AsyncSession,
    clock: Clock,
    s3_backend: None,
    via_gallery: bool,
    revoke: object,
) -> None:
    """Thumbnails and resumed (range) playback re-authorize on every request."""
    creator = await _user(db_session, "creator")
    legacy = await _legacy(db_session, "Delivery", creator)
    owner = await _user(db_session, "owner")
    reader = await _user(db_session, "reader")
    await _member(db_session, legacy, owner, "advocate")
    await _member(db_session, legacy, reader, "admirer")
    media = await _media(db_session, owner, galleries=(legacy,) if via_gallery else ())
    story = await _story(db_session, author=owner, legacy=legacy)
    if not via_gallery:
        await _attach(db_session, story, media, added_by=owner)
    await db_session.commit()

    headers = create_auth_headers_for_user(reader)
    first = await _content(client, media, headers)
    assert first.status_code == 307
    _assert_private(first)
    _assert_fresh(first.headers["location"], clock)

    # Resuming playback goes back through the route and gets a new link.
    clock.advance(120)
    resumed = await _content(client, media, headers, Range="bytes=1024-")
    assert resumed.status_code == 307
    _assert_fresh(resumed.headers["location"], clock)

    assert callable(revoke)
    await revoke(db_session, legacy, reader, story)
    await db_session.commit()

    for extra in ({}, {"Range": "bytes=2048-"}):
        denied = await _content(client, media, headers, **extra)
        assert denied.status_code == 404
        assert "location" not in denied.headers

    # The owner is unaffected.
    owned = await _content(client, media, create_auth_headers_for_user(owner))
    assert owned.status_code == 307


# ---------------------------------------------------------------------------
# Responses that embed links
# ---------------------------------------------------------------------------


async def test_gallery_list_and_detail_links_are_short_lived_and_private(
    client: AsyncClient, db_session: AsyncSession, clock: Clock, s3_backend: None
) -> None:
    creator = await _user(db_session, "creator")
    legacy = await _legacy(db_session, "Gallery", creator)
    reader = await _user(db_session, "reader")
    await _member(db_session, legacy, reader, "admirer")
    media = await _media(db_session, creator, galleries=(legacy,))
    await db_session.commit()

    headers = create_auth_headers_for_user(reader)
    listed = await client.get(
        "/api/media/", params={"legacy_id": str(legacy.id)}, headers=headers
    )
    assert listed.status_code == 200
    _assert_private(listed)
    [item] = listed.json()
    _assert_fresh(item["download_url"], clock)

    detail = await client.get(f"/api/media/{media.id}", headers=headers)
    assert detail.status_code == 200
    _assert_private(detail)
    _assert_fresh(detail.json()["download_url"], clock)


async def test_legacy_artwork_links_follow_the_legacy(
    client: AsyncClient, db_session: AsyncSession, clock: Clock, s3_backend: None
) -> None:
    creator = await _user(db_session, "creator")
    legacy = await _legacy(db_session, "Artwork", creator)
    reader = await _user(db_session, "reader")
    await _member(db_session, legacy, reader, "admirer")
    photo = await _media(db_session, creator, galleries=(legacy,))
    legacy.profile_image_id = photo.id
    legacy.background_image_id = photo.id
    # The reader wrote about this legacy, so it is among their top legacies.
    await _story(db_session, author=reader, legacy=legacy)
    await db_session.commit()

    headers = create_auth_headers_for_user(reader)
    detail = await client.get(f"/api/legacies/{legacy.id}", headers=headers)
    assert detail.status_code == 200
    _assert_private(detail)
    _assert_fresh(detail.json()["profile_image_url"], clock)
    _assert_fresh(detail.json()["background_image_url"], clock)

    top = await client.get("/api/stories/top-legacies", headers=headers)
    assert top.status_code == 200
    _assert_private(top)
    _assert_fresh(top.json()[0]["profile_image_url"], clock)

    # The reader leaves the private legacy: no new artwork link anywhere.
    await db_session.execute(
        delete(LegacyMember).where(
            LegacyMember.legacy_id == legacy.id, LegacyMember.user_id == reader.id
        )
    )
    await db_session.commit()

    assert (
        await client.get(f"/api/legacies/{legacy.id}", headers=headers)
    ).status_code == 403
    top = await client.get("/api/stories/top-legacies", headers=headers)
    assert top.status_code == 200
    assert top.json()[0]["profile_image_url"] is None


async def test_activity_and_favorites_follow_the_media_read_rule(
    client: AsyncClient, db_session: AsyncSession, clock: Clock, s3_backend: None
) -> None:
    creator = await _user(db_session, "creator")
    legacy = await _legacy(db_session, "Activity", creator)
    legacy.visibility = "public"
    reader = await _user(db_session, "reader")
    await _member(db_session, legacy, reader, "admirer")
    photo = await _media(db_session, creator, galleries=(legacy,))
    legacy.profile_image_id = photo.id
    await db_session.commit()

    headers = create_auth_headers_for_user(reader)
    # Viewing records activity for the media item and the legacy.
    assert (
        await client.get(f"/api/media/{photo.id}", headers=headers)
    ).status_code == 200
    assert (
        await client.get(f"/api/legacies/{legacy.id}", headers=headers)
    ).status_code == 200
    toggled = await client.post(
        "/api/favorites",
        headers=headers,
        json={"entity_type": "media", "entity_id": str(photo.id)},
    )
    assert toggled.status_code == 200

    def entities(response: Response) -> dict[str, object]:
        return {
            item["entity_type"]: item["entity"] for item in response.json()["items"]
        }

    recent = await client.get("/api/activity/recent/enriched", headers=headers)
    assert recent.status_code == 200
    _assert_private(recent)
    seen = entities(recent)
    assert seen["media"] is not None
    legacy_entity = seen["legacy"]
    assert isinstance(legacy_entity, dict)
    _assert_fresh(legacy_entity["profile_image_url"], clock)

    # The reader leaves; the legacy stays public.
    await db_session.execute(
        delete(LegacyMember).where(
            LegacyMember.legacy_id == legacy.id, LegacyMember.user_id == reader.id
        )
    )
    await db_session.commit()

    recent = await client.get("/api/activity/recent/enriched", headers=headers)
    seen = entities(recent)
    assert seen["media"] is None  # no longer readable: omitted like a deleted item
    legacy_entity = seen["legacy"]
    assert isinstance(legacy_entity, dict)
    _assert_fresh(legacy_entity["profile_image_url"], clock)  # public legacy

    favorites = await client.get("/api/favorites", headers=headers)
    assert favorites.status_code == 200
    assert favorites.json()["items"] == []
    refused = await client.post(
        "/api/favorites",
        headers=headers,
        json={"entity_type": "media", "entity_id": str(photo.id)},
    )
    assert refused.status_code == 404


async def test_export_embeds_no_signed_urls(
    client: AsyncClient, db_session: AsyncSession, clock: Clock, s3_backend: None
) -> None:
    """The export link lives an hour; media in it go through the content route."""
    owner = await _user(db_session, "owner")
    legacy = await _legacy(db_session, "Export", owner)
    photo = await _media(db_session, owner, galleries=(legacy,))
    legacy.profile_image_id = photo.id
    await db_session.commit()

    headers = create_auth_headers_for_user(owner)
    requested = await client.post("/api/users/me/export", headers=headers)
    assert requested.status_code == 200
    token = requested.json()["download_url"].rstrip("/").split("/")[-1]
    exported = await client.get(f"/api/users/me/export/{token}", headers=headers)
    assert exported.status_code == 200
    assert "X-Amz-" not in exported.text
    assert "signature=" not in exported.text


# ---------------------------------------------------------------------------
# Local development serve route
# ---------------------------------------------------------------------------


async def test_local_serve_route_serves_only_live_signed_links(
    client: AsyncClient, db_session: AsyncSession, clock: Clock
) -> None:
    creator = await _user(db_session, "creator")
    legacy = await _legacy(db_session, "Local", creator)
    reader = await _user(db_session, "reader")
    await _member(db_session, legacy, reader, "admirer")
    outsider = await _user(db_session, "outsider")
    media = await _media(db_session, creator, galleries=(legacy,))
    await db_session.commit()

    file_path = Path(get_settings().local_media_path) / media.storage_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(b"jpeg-bytes")

    headers = create_auth_headers_for_user(reader)
    redirect = await _content(client, media, headers)
    assert redirect.status_code == 307
    link = redirect.headers["location"]
    assert link.startswith(f"/media/{media.storage_path}?")
    _assert_fresh(link, clock)

    served = await client.get(link, headers=headers)
    assert served.status_code == 200
    assert served.content == b"jpeg-bytes"
    _assert_private(served)

    # An outsider cannot get a link, and a bare path is not a link.
    outsider_headers = create_auth_headers_for_user(outsider)
    assert (await _content(client, media, outsider_headers)).status_code == 404
    bare = await client.get(f"/media/{media.storage_path}", headers=outsider_headers)
    assert bare.status_code == 404
    tampered = link.replace("signature=", "signature=0")
    assert (await client.get(tampered, headers=headers)).status_code == 404

    # The issued link stops working 300 seconds after issuance.
    clock.advance(MEDIA_DOWNLOAD_URL_TTL_SECONDS)
    assert (await client.get(link, headers=headers)).status_code == 404
