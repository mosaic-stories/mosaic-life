"""Service for member relationship profiles."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.legacy import LegacyMember
from ..models.relationship import Relationship
from ..schemas.member_profile import MemberProfileResponse, MemberProfileUpdate

logger = logging.getLogger(__name__)


async def _get_member(db: AsyncSession, legacy_id: UUID, user_id: UUID) -> LegacyMember:
    """Get a legacy member, raising 403 if not found or pending."""
    result = await db.execute(
        select(LegacyMember)
        .options(selectinload(LegacyMember.legacy))
        .where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()

    if not member or member.role == "pending":
        raise HTTPException(status_code=403, detail="Not a member of this legacy")

    return member


async def _get_relationship(
    db: AsyncSession, legacy_id: UUID, user_id: UUID
) -> Relationship | None:
    """Get the relationship record for a legacy membership."""
    result = await db.execute(
        select(Relationship).where(
            Relationship.owner_user_id == user_id,
            Relationship.legacy_member_legacy_id == legacy_id,
            Relationship.legacy_member_user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def get_profile(
    db: AsyncSession, legacy_id: UUID, user_id: UUID
) -> MemberProfileResponse | None:
    """Get a member's relationship profile."""
    await _get_member(db, legacy_id, user_id)
    rel = await _get_relationship(db, legacy_id, user_id)

    if rel is None:
        return None

    return MemberProfileResponse(
        relationship_type=rel.relationship_type,
        nicknames=rel.nicknames,
        who_they_are_to_me=rel.who_they_are_to_me,
        who_i_am_to_them=rel.who_i_am_to_them,
        character_traits=rel.character_traits,
    )


async def update_profile(
    db: AsyncSession, legacy_id: UUID, user_id: UUID, data: MemberProfileUpdate
) -> MemberProfileResponse:
    """Create or update a member's relationship profile."""
    await _get_member(db, legacy_id, user_id)
    rel = await _get_relationship(db, legacy_id, user_id)

    if rel is None:
        rel = Relationship(
            owner_user_id=user_id,
            legacy_member_legacy_id=legacy_id,
            legacy_member_user_id=user_id,
        )
        db.add(rel)

    # Merge: update only explicitly provided fields
    for key in data.model_fields_set:
        setattr(rel, key, getattr(data, key))

    await db.commit()
    await db.refresh(rel)

    logger.info(
        "member_profile.updated",
        extra={"legacy_id": str(legacy_id), "user_id": str(user_id)},
    )

    return MemberProfileResponse(
        relationship_type=rel.relationship_type,
        nicknames=rel.nicknames,
        who_they_are_to_me=rel.who_they_are_to_me,
        who_i_am_to_them=rel.who_i_am_to_them,
        character_traits=rel.character_traits,
    )
