"""Daily cleanup for abandoned single and multipart uploads."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...adapters.storage import get_storage_adapter
from ...config import get_settings
from ...jobs import EmptyPayload, JobContext, periodic_job
from ...models.media import Media, MediaUpload


async def sweep(db: AsyncSession, now: datetime) -> None:
    storage = get_storage_adapter()
    cutoff = now - timedelta(seconds=get_settings().upload_url_expiry_seconds)
    while True:
        row = (
            await db.execute(
                select(Media, MediaUpload)
                .outerjoin(MediaUpload)
                .where(
                    Media.confirmed_at.is_(None),
                    or_(
                        MediaUpload.expires_at <= now,
                        and_(MediaUpload.media_id.is_(None), Media.created_at < cutoff),
                    ),
                )
                .limit(1)
                .with_for_update(of=Media, skip_locked=True)
            )
        ).first()
        if not row:
            return
        media, upload = row
        if upload:
            await asyncio.to_thread(
                storage.abort_multipart, media.storage_path, upload.upload_id
            )
            await db.delete(upload)
        await asyncio.to_thread(storage.delete_file, media.storage_path)
        await db.delete(media)
        await db.commit()


@periodic_job("media.sweep_unfinished", every=timedelta(days=1))
async def cleanup(ctx: JobContext, payload: EmptyPayload) -> None:
    async with ctx.session_factory() as db:
        await sweep(db, datetime.now(UTC))
