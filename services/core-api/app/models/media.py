"""Media model for uploaded files."""

from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    false,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from ..database import Base

if TYPE_CHECKING:
    from .associations import MediaLegacy, MediaPerson, MediaTag
    from .user import User


class Media(Base):
    """Media model for uploaded files."""

    __tablename__ = "media"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    owner_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)

    duration_ms: Mapped[int | None] = mapped_column(Integer)
    consent: Mapped[dict[str, str | int] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )

    favorite_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    date_taken: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    era: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ai_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_insights: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
        index=True,
    )
    # Set when the upload is confirmed; null while it is pending. Rows that
    # predate the column were backfilled to created_at.
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Readable by non-owners from this time. Images are held back until the
    # photo.details job sets it; recordings get it at confirm. Rows that
    # predate the column were backfilled to created_at (photo-intake D4/D5).
    prepared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When the file was read and cleaned of location. Null until then.
    details_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # What the file says, shown only to the uploader until used or dismissed.
    suggested_taken_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    suggested_place: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The legacy a World upload was created for. It grants no reads; it only
    # lets confirmation check the upload's origin. Null for older media, which
    # keeps the existing confirmation path, and cleared when the legacy is
    # deleted so the owner keeps the file. use_alter breaks the cycle with
    # legacies.profile_image_id / background_image_id.
    upload_legacy_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "legacies.id",
            ondelete="SET NULL",
            name="fk_media_upload_legacy_id",
            use_alter=True,
        ),
        nullable=True,
        index=True,
    )
    # Capture provenance: set when capture intake accepts the item as a page
    # (and again by the draft). Never cleared, so the capture sharing policy
    # survives detachment and capture deletion (page-to-story D9).
    from_capture: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # Relationships
    owner: Mapped["User"] = relationship("User", foreign_keys=[owner_id])
    legacy_associations: Mapped[list["MediaLegacy"]] = relationship(
        "MediaLegacy",
        cascade="all, delete-orphan",
        order_by="MediaLegacy.position",
    )
    tag_associations: Mapped[list["MediaTag"]] = relationship(
        "MediaTag", cascade="all, delete-orphan"
    )
    person_associations: Mapped[list["MediaPerson"]] = relationship(
        "MediaPerson", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Media(id={self.id}, filename={self.filename})>"


class MediaUpload(Base):
    """An unfinished multipart upload. Storage tracks the individual parts."""

    __tablename__ = "media_uploads"

    media_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("media.id", ondelete="CASCADE"),
        primary_key=True,
    )
    upload_id: Mapped[str] = mapped_column(Text)
    part_size: Mapped[int] = mapped_column(BigInteger)
    part_count: Mapped[int] = mapped_column(Integer)
    declared_size: Mapped[int] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
