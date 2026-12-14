"""Inline story images that can become attachments (photo-intake D10, task 7.1).

``extract_media_ids`` finds the media named by Markdown image links in a story
body; ``eligible_inline_media`` keeps the ones the story's author could attach
as an illustration, within the per-story cap. Nothing here writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services.attachments import MAX_ATTACHMENTS_PER_STORY
from app.services.photos.inline import eligible_inline_media, extract_media_ids
from app.services.story import normalize_media_urls_for_story_content
from tests.test_media_access import _legacy, _media, _member, _story, _user


def _api(media_id: UUID | str) -> str:
    return f"/api/media/{media_id}/content"


def _absolute_api(media_id: UUID | str) -> str:
    return f"https://mosaiclife.me/api/media/{media_id}/content"


def _storage(media_id: UUID | str, user_id: UUID | str | None = None) -> str:
    return (
        "https://mosaic-media.s3.us-east-1.amazonaws.com/users/"
        f"{user_id or uuid4()}/{media_id}.jpg"
    )


def _img(url: str, alt: str = "photo") -> str:
    return f"![{alt}]({url})"


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


class TestExtractMediaIds:
    def test_relative_api_url(self) -> None:
        media_id = uuid4()
        assert extract_media_ids(f"Hi\n\n{_img(_api(media_id))}\n") == [media_id]

    def test_absolute_api_url(self) -> None:
        media_id = uuid4()
        assert extract_media_ids(_img(_absolute_api(media_id))) == [media_id]

    def test_api_url_with_query_and_title(self) -> None:
        media_id = uuid4()
        content = f'![a]({_api(media_id)}?w=640 "At the lake")'
        assert extract_media_ids(content) == [media_id]

    def test_direct_storage_url(self) -> None:
        media_id = uuid4()
        assert extract_media_ids(_img(_storage(media_id))) == [media_id]

    def test_uppercase_id_is_normalised(self) -> None:
        media_id = uuid4()
        content = _img(_api(str(media_id).upper()))
        assert extract_media_ids(content) == [media_id]

    @pytest.mark.parametrize(
        "content",
        [
            "",
            "No images at all.",
            # A plain link, not an image.
            f"[see this]({_api(uuid4())})",
            # Not the content route.
            _img(f"/api/media/{uuid4()}"),
            _img(f"/api/media/{uuid4()}/thumbnail"),
            # Not a valid UUID, though 36 characters long.
            _img(_api("-" * 36)),
            # The storage form counts only as an absolute http(s) URL, as in
            # the read-time rewrite.
            _img(f"/users/{uuid4()}/{uuid4()}.jpg"),
            _img(f"ftp://host/users/{uuid4()}/{uuid4()}.jpg"),
            # Some other site's image.
            _img("https://example.com/cat.png"),
        ],
    )
    def test_ignores_other_links(self, content: str) -> None:
        assert extract_media_ids(content) == []

    def test_none_content(self) -> None:
        assert extract_media_ids(None) == []

    def test_document_order_and_duplicates(self) -> None:
        first, second, third = uuid4(), uuid4(), uuid4()
        content = "\n\n".join(
            [
                _img(_api(second)),
                "Some text " + _img(_storage(first)) + " inline.",
                # The same item again, in another URL form.
                _img(_absolute_api(second)),
                _img(_api(third)),
                _img(_api(first)),
            ]
        )
        assert extract_media_ids(content) == [second, first, third]

    def test_agrees_with_read_time_rewrite(self) -> None:
        ids = [uuid4(), uuid4()]
        content = f"{_img(_storage(ids[0]))} and {_img(_api(ids[1]))}"
        rewritten = normalize_media_urls_for_story_content(content)
        assert extract_media_ids(rewritten) == extract_media_ids(content) == ids


class TestNormalizeUnchanged:
    """The shared regex keeps the read-time rewrite's behaviour."""

    def test_rewrites_storage_url_keeping_alt_and_title(self) -> None:
        media_id = uuid4()
        content = f'Before ![Mum, 1962]({_storage(media_id)} "Lake") after'
        assert normalize_media_urls_for_story_content(content) == (
            f'Before ![Mum, 1962]({_api(media_id)} "Lake") after'
        )

    @pytest.mark.parametrize(
        "content",
        [
            _img(_api(uuid4())),
            _img(f"/users/{uuid4()}/{uuid4()}.jpg"),
            _img("https://example.com/users/x/not-an-id.jpg"),
            f"[link]({_storage(uuid4())})",
            "plain text",
        ],
    )
    def test_leaves_other_content_alone(self, content: str) -> None:
        assert normalize_media_urls_for_story_content(content) == content


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


@dataclass
class Scene:
    legacy: Legacy
    author: User  # advocate, writes the story
    other: User  # advocate, owns photos the author did not upload
    story: Story


async def _scene(db: AsyncSession) -> Scene:
    creator = await _user(db, "creator")
    legacy = await _legacy(db, "Inline", creator)
    author = await _user(db, "author")
    other = await _user(db, "other")
    for user in (author, other):
        await _member(db, legacy, user, "advocate")
    story = await _story(db, author=author, legacy=legacy)
    return Scene(legacy, author, other, story)


async def _audio(
    db: AsyncSession, owner: User, *, galleries: tuple[Legacy, ...] = ()
) -> Media:
    media = await _media(db, owner, galleries=galleries)
    media.content_type = "audio/mpeg"
    media.filename = "voice.mp3"
    await db.flush()
    return media


async def _attach_row(
    db: AsyncSession, story: Story, media: Media, *, position: int
) -> None:
    db.add(
        StoryAttachment(
            story_id=story.id,
            media_id=media.id,
            role="illustration",
            position=position,
            added_by=story.author_id,
        )
    )
    await db.flush()


async def _with_body(db: AsyncSession, story: Story, *urls: str) -> Story:
    story.content = "Once upon a time.\n\n" + "\n\n".join(_img(u) for u in urls)
    await db.flush()
    return story


def _ids(media: list[Media]) -> list[UUID]:
    return [m.id for m in media]


@pytest.mark.asyncio
class TestEligibleInlineMedia:
    async def test_no_images(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        assert await eligible_inline_media(db_session, scene.story) == ([], 0)

    async def test_authors_own_image_in_each_url_form(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        relative, absolute, stored = (
            await _media(db_session, scene.author),
            await _media(db_session, scene.author),
            await _media(db_session, scene.author),
        )
        await _with_body(
            db_session,
            scene.story,
            _api(relative.id),
            _absolute_api(absolute.id),
            _storage(stored.id, scene.author.id),
        )

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        assert _ids(eligible) == [relative.id, absolute.id, stored.id]
        assert skipped == 0

    async def test_other_members_gallery_photo(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        photo = await _media(db_session, scene.other, galleries=(scene.legacy,))
        await _with_body(db_session, scene.story, _api(photo.id))

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        assert (_ids(eligible), skipped) == ([photo.id], 0)

    async def test_other_members_private_photo_is_skipped(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        private = await _media(db_session, scene.other)
        await _with_body(db_session, scene.story, _api(private.id))

        assert await eligible_inline_media(db_session, scene.story) == ([], 1)

    async def test_photo_in_another_legacys_gallery_is_skipped(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        elsewhere = await _legacy(db_session, "Elsewhere", scene.other)
        await _member(db_session, elsewhere, scene.author, "advocate")
        photo = await _media(db_session, scene.other, galleries=(elsewhere,))
        await _with_body(db_session, scene.story, _api(photo.id))

        assert await eligible_inline_media(db_session, scene.story) == ([], 1)

    async def test_audio_is_skipped(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        own_audio = await _audio(db_session, scene.author)
        gallery_audio = await _audio(db_session, scene.other, galleries=(scene.legacy,))
        await _with_body(
            db_session, scene.story, _api(own_audio.id), _api(gallery_audio.id)
        )

        assert await eligible_inline_media(db_session, scene.story) == ([], 2)

    async def test_recording_is_skipped(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        recording = await _audio(db_session, scene.author)
        recording.consent = {"version": 1, "text": "ok"}
        await db_session.flush()
        await _with_body(db_session, scene.story, _api(recording.id))

        assert await eligible_inline_media(db_session, scene.story) == ([], 1)

    async def test_unconfirmed_own_upload_is_skipped(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        pending = await _media(db_session, scene.author, confirmed=False)
        await _with_body(db_session, scene.story, _api(pending.id))

        assert await eligible_inline_media(db_session, scene.story) == ([], 1)

    async def test_missing_id_is_skipped(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        own = await _media(db_session, scene.author)
        await _with_body(db_session, scene.story, _api(uuid4()), _api(own.id))

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        assert (_ids(eligible), skipped) == ([own.id], 1)

    async def test_already_attached_is_neither_eligible_nor_skipped(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        attached = await _media(db_session, scene.author)
        fresh = await _media(db_session, scene.author)
        await _attach_row(db_session, scene.story, attached, position=0)
        await _with_body(db_session, scene.story, _api(attached.id), _api(fresh.id))

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        assert (_ids(eligible), skipped) == ([fresh.id], 0)

    async def test_duplicates_and_order(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        first = await _media(db_session, scene.author)
        second = await _media(db_session, scene.other, galleries=(scene.legacy,))
        third = await _media(db_session, scene.author)
        await _with_body(
            db_session,
            scene.story,
            _api(second.id),
            _storage(first.id, scene.author.id),
            _absolute_api(second.id),
            _api(third.id),
            _api(first.id),
        )

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        # Document order of first appearance, each once; repeats are not
        # counted as skipped.
        assert (_ids(eligible), skipped) == ([second.id, first.id, third.id], 0)

    async def test_attachment_cap(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        for position in range(MAX_ATTACHMENTS_PER_STORY - 2):
            existing = await _media(db_session, scene.author)
            await _attach_row(db_session, scene.story, existing, position=position)
        inline = [await _media(db_session, scene.author) for _ in range(3)]
        await _with_body(db_session, scene.story, *(_api(m.id) for m in inline))

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        # Two places left: the first two in document order, the third skipped.
        assert (_ids(eligible), skipped) == ([inline[0].id, inline[1].id], 1)

    async def test_full_story_attaches_nothing(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        for position in range(MAX_ATTACHMENTS_PER_STORY):
            existing = await _media(db_session, scene.author)
            await _attach_row(db_session, scene.story, existing, position=position)
        own = await _media(db_session, scene.author)
        await _with_body(db_session, scene.story, _api(own.id))

        assert await eligible_inline_media(db_session, scene.story) == ([], 1)

    async def test_ineligible_items_do_not_use_cap_places(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        for position in range(MAX_ATTACHMENTS_PER_STORY - 1):
            existing = await _media(db_session, scene.author)
            await _attach_row(db_session, scene.story, existing, position=position)
        private = await _media(db_session, scene.other)
        own = await _media(db_session, scene.author)
        await _with_body(db_session, scene.story, _api(private.id), _api(own.id))

        eligible, skipped = await eligible_inline_media(db_session, scene.story)

        assert (_ids(eligible), skipped) == ([own.id], 1)

    async def test_judged_for_the_given_author(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        own = await _media(db_session, scene.author)
        await _with_body(db_session, scene.story, _api(own.id))

        # The author's private photo is not the other member's to attach.
        assert await eligible_inline_media(db_session, scene.story, scene.other.id) == (
            [],
            1,
        )
        eligible, _ = await eligible_inline_media(
            db_session, scene.story, scene.author.id
        )
        assert _ids(eligible) == [own.id]
