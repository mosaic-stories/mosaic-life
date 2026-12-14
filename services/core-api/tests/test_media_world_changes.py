"""World change log for media writes (story-attachments D6, tasks 4.2 and 4.3).

The ``media_tripwire`` fixture fails any commit that changes a field
``WorldMedia`` carries, deletes media, or adds or removes a gallery association
or a story attachment, without noting a change for the affected legacy.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.media import (
    AddMediaLegacyAssociationRequest,
    MediaPersonCreate,
    MediaUpdate,
    UploadUrlRequest,
)
from app.schemas.associations import LegacyAssociationCreate
from app.services import media as media_service
from app.services.world_changes import note_change
from tests.photo_details_support import run_photo_details, use_photo_storage
from tests.test_media_access import _attach, _legacy, _media, _member, _story, _user
from tests.world_tripwire import WorldChangeNotNoted, WorldTripwire

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("media_tripwire")]


async def _log(db: AsyncSession, legacy: Legacy) -> list[tuple[str, UUID | None]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_id)
        .where(WorldChange.legacy_id == legacy.id, WorldChange.ref_type == "media")
        .order_by(WorldChange.id)
    )
    return [(kind, ref_id) for kind, ref_id in rows.all()]


async def _scene(db: AsyncSession) -> tuple[User, Legacy, Legacy]:
    """An owner who is an advocate of two legacies."""
    creator = await _user(db, "creator")
    owner = await _user(db, "owner")
    first = await _legacy(db, "First", creator)
    second = await _legacy(db, "Second", creator)
    await _member(db, first, owner, "advocate")
    await _member(db, second, owner, "advocate")
    await db.commit()
    return owner, first, second


class _Storage:
    """Storage that finds the object at its declared size."""

    def file_exists(self, path: str) -> bool:
        return True

    def get_file_size(self, path: str) -> int | None:
        return 1024

    def delete_file(self, path: str) -> None:
        return None

    def generate_upload_url(self, path: str, content_type: str) -> str:
        return f"/media/{path}"

    def generate_download_url(self, path: str, *args: object, **kwargs: object) -> str:
        return f"/media/{path}"


@pytest.fixture(autouse=True)
def _storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_service, "get_storage_adapter", lambda: _Storage())


class TestTripwire:
    async def test_unnoted_caption_change_fails(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        # The session holds the item's gallery rows, as the media service does.
        held = (await db_session.execute(select(MediaLegacy))).scalars().all()
        assert held

        media.caption = "Changed"
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()

        media_tripwire.violations.clear()
        await db_session.rollback()

    async def test_noted_caption_change_passes(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        held = (await db_session.execute(select(MediaLegacy))).scalars().all()
        assert held

        media.caption = "Changed"
        note_change(db_session, first.id, "media.updated", "media", media.id)
        await db_session.commit()

    async def test_fields_the_snapshot_omits_are_not_tracked(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        held = (await db_session.execute(select(MediaLegacy))).scalars().all()
        assert held

        media.ai_description = "A photo of a lake"
        media.favorite_count = 3
        await db_session.commit()

    async def test_unconfirmed_upload_is_not_tracked(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
        await _media(db_session, owner, galleries=(first,), confirmed=False)
        await db_session.commit()

    async def test_unnoted_attachment_fails(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner)
            story = await _story(db_session, author=owner, legacy=first)
            await db_session.commit()
        held = (await db_session.execute(select(StoryLegacy))).scalars().all()
        assert held

        await _attach(db_session, story, media, added_by=owner)
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()

        media_tripwire.violations.clear()
        await db_session.rollback()

    async def test_unnoted_delete_fails(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        held = (await db_session.execute(select(MediaLegacy))).scalars().all()
        assert held

        await db_session.delete(media)
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()

        media_tripwire.violations.clear()
        await db_session.rollback()


class TestGalleryWritesNoteChanges:
    async def test_request_upload_notes_nothing(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)

        await media_service.request_upload_url(
            db_session,
            owner.id,
            UploadUrlRequest(
                filename="a.jpg",
                content_type="image/jpeg",
                size_bytes=1024,
                legacies=[
                    LegacyAssociationCreate(
                        legacy_id=first.id, role="primary", position=0
                    )
                ],
            ),
        )

        assert await _log(db_session, first) == []

    async def test_preparing_a_photo_notes_created_in_each_gallery_once(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An image is announced when photo.details releases it, not at confirm
        (photo-intake D4)."""
        storage = use_photo_storage(monkeypatch)
        with media_tripwire.paused():
            owner, first, second = await _scene(db_session)
            media = await _media(
                db_session, owner, galleries=(first, second), confirmed=False
            )
            media.size_bytes = storage.default_size
            await db_session.commit()
        media_id = media.id

        await media_service.confirm_upload(db_session, owner.id, media_id)
        assert await _log(db_session, first) == []
        assert await _log(db_session, second) == []

        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1
        assert await _log(db_session, first) == [("media.created", media_id)]
        assert await _log(db_session, second) == [("media.created", media_id)]

        # Confirming again, or running the job again, changes nothing for anyone.
        await media_service.confirm_upload(db_session, owner.id, media_id)
        assert await run_photo_details(db_engine, refresh=db_session) == []
        assert await _log(db_session, first) == [("media.created", media_id)]

    async def test_confirm_notes_created_for_a_file_that_is_not_an_image(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,), confirmed=False)
            media.content_type = "application/pdf"
            await db_session.commit()
        media_id = media.id

        await media_service.confirm_upload(db_session, owner.id, media_id)
        assert await _log(db_session, first) == [("media.created", media_id)]
        await db_session.refresh(media)
        assert media.prepared_at == media.confirmed_at

    async def test_confirm_without_a_gallery_notes_nothing(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, confirmed=False)
            await db_session.commit()

        await media_service.confirm_upload(db_session, owner.id, media.id)
        assert await _log(db_session, first) == []

    async def test_update_notes_every_gallery_and_attached_story_legacy(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, second = await _scene(db_session)
            third = await _legacy(db_session, "Third", owner)
            media = await _media(db_session, owner, galleries=(first,))
            story = await _story(db_session, author=owner, legacy=second)
            await _attach(db_session, story, media, added_by=owner)
            await db_session.commit()
        media_id = media.id

        await media_service.update_media(
            db_session, owner.id, media_id, MediaUpdate(caption="A lake")
        )

        expected = [("media.updated", media_id)]
        assert await _log(db_session, first) == expected
        assert await _log(db_session, second) == expected
        assert await _log(db_session, third) == []

    async def test_update_of_a_pending_upload_notes_nothing(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,), confirmed=False)
            await db_session.commit()

        await media_service.update_media(
            db_session, owner.id, media.id, MediaUpdate(caption="Draft")
        )
        assert await _log(db_session, first) == []

    async def test_tags_and_people_note_updated(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, _ = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        media_id = media.id

        tag = await media_service.add_media_tag(
            db_session, owner.id, media_id, first.id, "family"
        )
        assert len(await _log(db_session, first)) == 1
        await media_service.remove_media_tag(db_session, owner.id, media_id, tag.id)
        person = await media_service.tag_person(
            db_session, owner.id, media_id, MediaPersonCreate(name="Grandma")
        )
        await media_service.untag_person(
            db_session, owner.id, media_id, person.person_id
        )

        # Noting the same change twice in one transaction records it once, but
        # each write here is its own transaction.
        assert await _log(db_session, first) == [("media.updated", media_id)] * 4

    async def test_association_with_a_new_legacy_notes_created_there(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, second = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            await db_session.commit()
        media_id = media.id

        await media_service.add_media_legacy_association(
            db_session,
            owner.id,
            media_id,
            AddMediaLegacyAssociationRequest(
                legacy_id=second.id, role="secondary", position=1
            ),
        )
        assert await _log(db_session, second) == [("media.created", media_id)]
        assert await _log(db_session, first) == []

        # Repeating it for a legacy that has the item updates the association.
        await media_service.add_media_legacy_association(
            db_session,
            owner.id,
            media_id,
            AddMediaLegacyAssociationRequest(
                legacy_id=second.id, role="primary", position=0
            ),
        )
        assert await _log(db_session, second) == [
            ("media.created", media_id),
            ("media.updated", media_id),
        ]

    async def test_delete_notes_removed_with_legacies_resolved_first(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            owner, first, second = await _scene(db_session)
            media = await _media(db_session, owner, galleries=(first,))
            story = await _story(db_session, author=owner, legacy=second)
            await _attach(db_session, story, media, added_by=owner)
            await db_session.commit()
        media_id = media.id

        await media_service.delete_media(db_session, owner.id, media_id)

        assert await _log(db_session, first) == [("media.removed", media_id)]
        assert await _log(db_session, second) == [("media.removed", media_id)]
        remaining = (
            await db_session.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none()
        assert remaining is None
