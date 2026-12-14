"""The data export lists the member's media and story attachments (story-attachments 8.2)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services import settings as settings_service

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


async def _export(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    token, _ = settings_service._create_export_token(user_id)
    return await settings_service.get_user_data_export(db, user_id, token)


async def _media(
    db: AsyncSession, owner: User, name: str, *, confirmed: bool = True
) -> Media:
    media = Media(
        owner_id=owner.id,
        filename=name,
        content_type="image/jpeg",
        size_bytes=10,
        storage_path=f"user/{owner.id}/{name}",
        caption=f"caption of {name}",
        date_taken="1974-06",
        location="Lake Erie",
        era="1970s",
        confirmed_at=NOW if confirmed else None,
        prepared_at=NOW if confirmed else None,
    )
    db.add(media)
    await db.flush()
    return media


async def _story(db: AsyncSession, author: User, title: str) -> Story:
    story = Story(
        author_id=author.id, title=title, content="Body", visibility="private"
    )
    db.add(story)
    await db.flush()
    return story


class TestExportMedia:
    async def test_export_with_an_attached_photo(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        photo = await _media(db_session, test_user, "own.jpg")
        second = await _media(db_session, test_user, "second.jpg")
        story = await _story(db_session, test_user, "Mine")
        db_session.add_all(
            [
                StoryAttachment(
                    story_id=story.id,
                    media_id=second.id,
                    role="illustration",
                    position=1,
                    range=None,
                    added_by=test_user.id,
                ),
                StoryAttachment(
                    story_id=story.id,
                    media_id=photo.id,
                    role="source",
                    position=0,
                    range={"page": 3},
                    added_by=test_user.id,
                ),
            ]
        )
        # Another member's photo and story are not in this export.
        other_photo = await _media(db_session, test_user_2, "theirs.jpg")
        other_story = await _story(db_session, test_user_2, "Theirs")
        db_session.add(
            StoryAttachment(
                story_id=other_story.id,
                media_id=other_photo.id,
                role="source",
                position=0,
                added_by=test_user_2.id,
            )
        )
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        base = get_settings().api_url.rstrip("/")
        by_id = {row["id"]: row for row in data["media"]}
        assert set(by_id) == {str(photo.id), str(second.id)}
        exported = by_id[str(photo.id)]
        assert exported["caption"] == "caption of own.jpg"
        assert exported["date_taken"] == "1974-06"
        assert exported["location"] == "Lake Erie"
        assert exported["era"] == "1970s"
        assert exported["confirmed_at"].startswith("2026-12-01T09:00:00")
        assert exported["content_url"] == f"{base}/api/media/{photo.id}/content"
        assert exported["content_url"].startswith(("http://", "https://"))
        assert "X-Amz-" not in exported["content_url"]

        assert data["story_attachments"] == [
            {
                "story_id": str(story.id),
                "media_id": str(photo.id),
                "role": "source",
                "position": 0,
                "range": {"page": 3},
                "added_by": str(test_user.id),
                "owned_by_other": False,
            },
            {
                "story_id": str(story.id),
                "media_id": str(second.id),
                "role": "illustration",
                "position": 1,
                "range": None,
                "added_by": str(test_user.id),
                "owned_by_other": False,
            },
        ]

    async def test_another_members_gallery_photo_is_listed_by_reference_only(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        """photo-intake D7: the author's export names the photo, not its file."""
        own = await _media(db_session, test_user, "own.jpg")
        theirs = await _media(db_session, test_user_2, "theirs.jpg")
        story = await _story(db_session, test_user, "Mine")
        db_session.add_all(
            [
                StoryAttachment(
                    story_id=story.id,
                    media_id=own.id,
                    role="illustration",
                    position=0,
                    added_by=test_user.id,
                ),
                StoryAttachment(
                    story_id=story.id,
                    media_id=theirs.id,
                    role="illustration",
                    position=1,
                    added_by=test_user.id,
                ),
            ]
        )
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        assert [row["id"] for row in data["media"]] == [str(own.id)]
        assert "theirs.jpg" not in str(data["media"])
        assert data["summary"]["media_count"] == 1
        by_media = {row["media_id"]: row for row in data["story_attachments"]}
        assert set(by_media) == {str(own.id), str(theirs.id)}
        assert by_media[str(own.id)]["owned_by_other"] is False
        assert by_media[str(theirs.id)]["owned_by_other"] is True
        assert by_media[str(theirs.id)]["story_id"] == str(story.id)
        assert str(theirs.storage_path) not in str(data)

    async def test_unconfirmed_upload_is_excluded(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        await _media(db_session, test_user, "pending.jpg", confirmed=False)
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        assert data["media"] == []

    async def test_recording_includes_consent(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        media = await _media(db_session, test_user, "source.mp3")
        media.content_type = "audio/mpeg"
        media.duration_ms = 21000
        media.consent = {
            "basis": "knows",
            "version": 1,
            "confirmed_by": str(test_user.id),
            "confirmed_at": NOW.isoformat(),
        }
        await db_session.commit()
        data = await _export(db_session, test_user.id)
        assert data["media"][0]["consent"] == media.consent
        assert data["media"][0]["duration_ms"] == 21000

    async def test_export_without_attachments_has_an_empty_section(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        data = await _export(db_session, test_user.id)
        assert data["story_attachments"] == []
        assert data["media"] == []
