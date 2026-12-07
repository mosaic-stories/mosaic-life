"""Removing captures when what they belong to goes.

Account and legacy deletion remove captures explicitly, with their page rows,
so the result does not depend on the database enforcing the foreign-key
cascade (SQLite does not by default; PostgreSQL does). See the
``page-to-story`` OpenSpec change (design D7).
"""

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.capture import Capture, CaptureMedia


async def delete_captures(db: AsyncSession, condition: ColumnElement[bool]) -> None:
    """Delete the captures matching ``condition`` and their page rows.

    The pages' media and derived text stay with their owner.
    """
    doomed = select(Capture.id).where(condition)
    await db.execute(delete(CaptureMedia).where(CaptureMedia.capture_id.in_(doomed)))
    await db.execute(delete(Capture).where(condition))
