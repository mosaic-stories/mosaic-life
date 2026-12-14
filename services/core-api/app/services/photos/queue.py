"""Queueing the ``photo.details`` job (photo-intake design D4, D5).

Kept apart from the handler (``details_job``) so ``services/media.py`` can
queue the job without importing the handler, which itself uses the media
service's change-log helpers. The handler module registers the kind; it is
imported from ``app/main.py``.
"""

from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...jobs import enqueue
from ...models.job import Job
from ...models.media import Media

PHOTO_DETAILS_KIND = "photo.details"


class PhotoDetailsPayload(BaseModel):
    """The image whose file the job reads and cleans."""

    media_id: UUID


def photo_details_dedupe_key(media_id: UUID) -> str:
    """One ``photo.details`` job per image, for as long as its row is kept."""
    return f"{PHOTO_DETAILS_KIND}:{media_id}"


def is_image(content_type: str | None) -> bool:
    """Whether a media item is an image, which is held back until prepared."""
    return bool(content_type) and str(content_type).lower().startswith("image/")


async def queue_photo_details(db: AsyncSession, media: Media) -> Job:
    """Queue ``photo.details`` for ``media`` in the caller's transaction.

    Never commits. With the dedupe key, an existing job for the image is
    returned unchanged.
    """
    return await enqueue(
        db,
        PHOTO_DETAILS_KIND,
        PhotoDetailsPayload(media_id=media.id),
        user_id=media.owner_id,
        dedupe_key=photo_details_dedupe_key(media.id),
    )
