"""Tests for media service."""

from pathlib import Path
import pytest
from prometheus_client import REGISTRY
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.storage import LocalStorageAdapter
from app.models.associations import MediaLegacy, MediaPerson, MediaTag
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.person import Person
from app.models.tag import Tag
from app.models.user import User
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.media import UploadUrlRequest
from app.services import media as media_service

# Gallery writes must note a world change (see tests/world_tripwire.py).
pytestmark = pytest.mark.usefixtures("media_tripwire")


class TestValidateUploadRequest:
    """Tests for upload request validation."""

    def test_size_exceeded(self):
        """Test validation rejects oversized files."""
        data = UploadUrlRequest(
            filename="large.jpg",
            content_type="image/jpeg",
            size_bytes=20 * 1024 * 1024,  # 20 MB
        )
        with pytest.raises(HTTPException) as exc:
            media_service.validate_upload_request(data)
        assert exc.value.status_code == 400
        assert "exceeds maximum" in exc.value.detail

    def test_invalid_content_type(self):
        """Test validation rejects invalid content types."""
        data = UploadUrlRequest(
            filename="doc.pdf",
            content_type="application/pdf",
            size_bytes=1024,
        )
        with pytest.raises(HTTPException) as exc:
            media_service.validate_upload_request(data)
        assert exc.value.status_code == 400
        assert "not allowed" in exc.value.detail

    def test_valid_request_passes(self):
        """Test validation passes for valid request."""
        data = UploadUrlRequest(
            filename="photo.jpg",
            content_type="image/jpeg",
            size_bytes=1024,
        )
        # Should not raise
        media_service.validate_upload_request(data)

    def test_all_allowed_types(self):
        """Test validation accepts all allowed content types."""
        allowed_types = ["image/jpeg", "image/png", "image/gif", "image/webp"]
        for content_type in allowed_types:
            data = UploadUrlRequest(
                filename="photo.ext",
                content_type=content_type,
                size_bytes=1024,
            )
            # Should not raise
            media_service.validate_upload_request(data)


class TestGetFileExtension:
    """Tests for file extension extraction."""

    def test_standard_extension(self):
        """Test standard file extension."""
        assert media_service.get_file_extension("photo.jpg") == ".jpg"

    def test_uppercase_extension(self):
        """Test uppercase extension is normalized to lowercase."""
        assert media_service.get_file_extension("photo.JPEG") == ".jpeg"

    def test_no_extension(self):
        """Test file without extension."""
        assert media_service.get_file_extension("no-extension") == ""

    def test_multiple_dots(self):
        """Test file with multiple dots."""
        assert media_service.get_file_extension("my.photo.jpg") == ".jpg"

    def test_hidden_file(self):
        """Test hidden file (starts with dot)."""
        assert media_service.get_file_extension(".gitignore") == ""

    def test_empty_string(self):
        """Test empty filename."""
        assert media_service.get_file_extension("") == ""


class TestGenerateStoragePath:
    """Tests for user-scoped storage path generation."""

    def test_uses_owner_prefix(
        self,
        test_user: User,
    ):
        """Storage path should be scoped to `users/{owner_id}`."""
        media_id = uuid4()
        path = media_service.generate_storage_path(test_user.id, media_id, ".jpg")

        assert path.startswith(f"users/{test_user.id}/")
        assert path.endswith(".jpg")


class TestLocalStorageAdapter:
    """Tests for local storage URL generation."""

    def test_uses_relative_urls_for_local_dev(self, tmp_path: Path):
        """Local media URLs should stay same-origin via the dev proxy."""
        adapter = LocalStorageAdapter(
            str(tmp_path), "http://beelink.projecthewitt.info:8080"
        )

        assert (
            adapter.generate_upload_url("users/test/file.jpg", "image/jpeg")
            == "/media/users/test/file.jpg"
        )
        # Download links are signed and expire (see test_media_delivery.py).
        assert adapter.generate_download_url("users/test/file.jpg").startswith(
            "/media/users/test/file.jpg?expires="
        )


class TestRequestUploadUrlAssociations:
    """Tests for upload URL request with owner and legacy associations."""

    @pytest.mark.asyncio
    async def test_creates_owner_scoped_media_and_associations(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Request upload persists owner_id and legacy association rows."""

        class DummyStorage:
            def generate_upload_url(self, storage_path: str, content_type: str) -> str:
                return f"https://example.test/upload/{storage_path}?type={content_type}"

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        data = UploadUrlRequest(
            filename="family-photo.jpg",
            content_type="image/jpeg",
            size_bytes=1024,
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id,
                    role="primary",
                    position=0,
                )
            ],
        )

        result = await media_service.request_upload_url(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )

        media_result = await db_session.execute(
            select(Media).where(Media.id == result.media_id)
        )
        media = media_result.scalar_one()
        assert media.owner_id == test_user.id
        assert media.storage_path.startswith(f"users/{test_user.id}/")

        associations_result = await db_session.execute(
            select(MediaLegacy).where(MediaLegacy.media_id == result.media_id)
        )
        associations = associations_result.scalars().all()
        assert len(associations) == 1
        assert associations[0].legacy_id == test_legacy.id
        assert associations[0].role == "primary"


class TestGetMediaDetail:
    """Tests for full media detail assembly."""

    @pytest.mark.asyncio
    async def test_includes_metadata_tags_and_people(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        class DummyStorage:
            def generate_download_url(self, storage_path: str) -> str:
                return f"https://example.test/download/{storage_path}"

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        person = Person(canonical_name="Service Tagged Person")
        tag = Tag(name="service-tag", legacy_id=test_legacy.id, created_by=test_user.id)
        db_session.add_all([person, tag])
        await db_session.flush()

        test_media.caption = "Service caption"
        test_media.date_taken = "1958"
        test_media.location = "Detroit"
        test_media.era = "1950s"
        db_session.add(MediaTag(media_id=test_media.id, tag_id=tag.id))
        db_session.add(
            MediaPerson(
                media_id=test_media.id,
                person_id=person.id,
                role="family",
            )
        )
        await db_session.commit()

        detail = await media_service.get_media_detail(
            db=db_session,
            user_id=test_user.id,
            media_id=test_media.id,
        )

        assert detail.caption == "Service caption"
        assert detail.date_taken == "1958"
        assert detail.location == "Detroit"
        assert detail.era == "1950s"
        assert len(detail.tags) == 1
        assert detail.tags[0].id == tag.id
        assert detail.tags[0].name == "service-tag"
        assert detail.people[0].person_id == person.id
        assert detail.people[0].person_name == "Service Tagged Person"
        assert detail.people[0].role == "family"


class TestAddMediaTag:
    """Tests for add_media_tag legacy enforcement."""

    @pytest.mark.asyncio
    async def test_rejects_legacy_not_associated_with_media(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy_2: Legacy,
        test_media: Media,
    ):
        with pytest.raises(HTTPException) as exc:
            await media_service.add_media_tag(
                db=db_session,
                user_id=test_user.id,
                media_id=test_media.id,
                legacy_id=test_legacy_2.id,
                tag_name="invalid-scope",
            )

        assert exc.value.status_code == 400
        assert "associated with this media" in exc.value.detail


class TestMediaLegacyAssociation:
    """Tests for attaching owned media to additional legacies."""

    @pytest.mark.asyncio
    async def test_add_media_legacy_association_creates_new_row(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        test_legacy_2: Legacy,
        monkeypatch: pytest.MonkeyPatch,
    ):
        class DummyStorage:
            def generate_download_url(self, storage_path: str) -> str:
                return f"https://example.test/download/{storage_path}"

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        detail = await media_service.add_media_legacy_association(
            db=db_session,
            user_id=test_user.id,
            media_id=test_media.id,
            data=media_service.AddMediaLegacyAssociationRequest(
                legacy_id=test_legacy_2.id,
                role="secondary",
                position=2,
            ),
        )

        assoc_result = await db_session.execute(
            select(MediaLegacy).where(
                MediaLegacy.media_id == test_media.id,
                MediaLegacy.legacy_id == test_legacy_2.id,
            )
        )
        association = assoc_result.scalar_one_or_none()
        assert association is not None
        assert association.role == "secondary"
        assert association.position == 2
        assert len(detail.legacies) == 2


class TestClearLegacyImages:
    """Tests for clearing legacy profile and background images."""

    @pytest.mark.asyncio
    async def test_clear_profile_and_background_image(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
    ):
        test_legacy.profile_image_id = test_media.id
        test_legacy.background_image_id = test_media.id
        await db_session.commit()

        await media_service.clear_profile_image(
            db=db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
        )
        await media_service.clear_background_image(
            db=db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
        )

        legacy_result = await db_session.execute(
            select(Legacy).where(Legacy.id == test_legacy.id)
        )
        refreshed_legacy = legacy_result.scalar_one()
        assert refreshed_legacy.profile_image_id is None
        assert refreshed_legacy.background_image_id is None


def _rejected(reason: str) -> float:
    """Current value of core_api_media_confirm_rejected_total for a reason."""
    value = REGISTRY.get_sample_value(
        "core_api_media_confirm_rejected_total", {"reason": reason}
    )
    return value or 0.0


def _rejected_total() -> float:
    return sum(_rejected(r) for r in ("oversize", "size_mismatch", "missing"))


class TestConfirmUpload:
    """Tests for confirm_upload's storage-verified size enforcement (12c).

    confirm_upload must not trust the client-declared size_bytes on the
    Media record — it has to check the actual object size in storage and
    reject (and clean up) anything over the configured maximum.
    """

    @pytest.mark.asyncio
    async def test_oversized_upload_rejected_and_deleted_from_storage(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """An object larger than the max upload size is rejected and purged."""
        deleted_paths: list[str] = []
        before = _rejected("oversize")

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return True

            def get_file_size(self, path: str) -> int | None:
                return 20 * 1024 * 1024  # 20 MB > default 10 MB max

            def delete_file(self, path: str) -> None:
                deleted_paths.append(path)

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        with pytest.raises(HTTPException) as exc:
            await media_service.confirm_upload(
                db=db_session,
                user_id=test_user.id,
                media_id=test_media.id,
            )

        assert exc.value.status_code == 400
        assert "exceeds maximum" in exc.value.detail
        assert deleted_paths == [test_media.storage_path]
        assert _rejected("oversize") == before + 1

        # The record must not be left confirmed with the bad size.
        media_result = await db_session.execute(
            select(Media).where(Media.id == test_media.id)
        )
        media = media_result.scalar_one()
        assert media.size_bytes == 1024  # unchanged from fixture default

    @pytest.mark.asyncio
    async def test_missing_object_rejected_and_deleted_from_storage(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """A file_exists() True but get_file_size() None race is treated as invalid."""
        deleted_paths: list[str] = []
        before = _rejected("missing")

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return True

            def get_file_size(self, path: str) -> int | None:
                return None

            def delete_file(self, path: str) -> None:
                deleted_paths.append(path)

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        with pytest.raises(HTTPException) as exc:
            await media_service.confirm_upload(
                db=db_session,
                user_id=test_user.id,
                media_id=test_media.id,
            )

        assert exc.value.status_code == 400
        assert "could not be verified" in exc.value.detail
        assert "exceeds maximum" not in exc.value.detail
        assert deleted_paths == [test_media.storage_path]
        assert _rejected("missing") == before + 1

    @pytest.mark.asyncio
    async def test_absent_object_rejected_and_counted(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """An object that was never uploaded is rejected and counted as missing."""
        test_media.confirmed_at = None
        await db_session.commit()
        before = _rejected("missing")

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return False

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        with pytest.raises(HTTPException) as exc:
            await media_service.confirm_upload(
                db=db_session, user_id=test_user.id, media_id=test_media.id
            )

        assert exc.value.status_code == 400
        assert "not found in storage" in exc.value.detail
        assert _rejected("missing") == before + 1
        await db_session.refresh(test_media)
        assert test_media.confirmed_at is None

    @pytest.mark.asyncio
    async def test_in_limit_upload_persists_storage_verified_size(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """A within-limit, matching-size confirm succeeds, persists the size read
        from storage and sets confirmed_at once."""
        actual_size = 1024  # equals test_media fixture's declared size
        rejected_before = _rejected_total()

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return True

            def get_file_size(self, path: str) -> int | None:
                return actual_size

            def delete_file(self, path: str) -> None:
                raise AssertionError(
                    "delete_file should not be called for an in-limit upload"
                )

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        result = await media_service.confirm_upload(
            db=db_session,
            user_id=test_user.id,
            media_id=test_media.id,
        )

        assert result.size_bytes == actual_size

        media_result = await db_session.execute(
            select(Media).where(Media.id == test_media.id)
        )
        media = media_result.scalar_one()
        assert media.size_bytes == actual_size
        assert media.confirmed_at is not None
        assert _rejected_total() == rejected_before

    @pytest.mark.asyncio
    async def test_size_mismatch_rejected_deleted_and_not_confirmed(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ):
        """An in-limit object whose size differs from the declared size is
        rejected, deleted, counted and logged without file name or caption."""
        deleted_paths: list[str] = []
        test_media.confirmed_at = None
        await db_session.commit()
        before = _rejected("size_mismatch")

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return True

            def get_file_size(self, path: str) -> int | None:
                return 2048  # declared 1024, under the 10 MB maximum

            def delete_file(self, path: str) -> None:
                deleted_paths.append(path)

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        with caplog.at_level("WARNING", logger=media_service.logger.name):
            with pytest.raises(HTTPException) as exc:
                await media_service.confirm_upload(
                    db=db_session,
                    user_id=test_user.id,
                    media_id=test_media.id,
                )

        assert exc.value.status_code == 400
        assert "does not match" in exc.value.detail
        assert deleted_paths == [test_media.storage_path]
        assert _rejected("size_mismatch") == before + 1

        record = next(
            r for r in caplog.records if r.getMessage() == "media.upload_size_mismatch"
        )
        assert test_media.filename not in repr(record.__dict__)

        media = (
            await db_session.execute(select(Media).where(Media.id == test_media.id))
        ).scalar_one()
        assert media.confirmed_at is None
        assert media.size_bytes == 1024

    @pytest.mark.asyncio
    async def test_confirm_keeps_first_confirmation_time(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_media: Media,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Confirming again does not move confirmed_at."""
        first = test_media.confirmed_at
        assert first is not None

        class DummyStorage:
            def file_exists(self, path: str) -> bool:
                return True

            def get_file_size(self, path: str) -> int | None:
                return 1024

            def delete_file(self, path: str) -> None:
                raise AssertionError("delete_file should not be called")

        monkeypatch.setattr(
            media_service, "get_storage_adapter", lambda: DummyStorage()
        )

        await media_service.confirm_upload(
            db=db_session, user_id=test_user.id, media_id=test_media.id
        )
        await db_session.refresh(test_media)
        assert test_media.confirmed_at == first
