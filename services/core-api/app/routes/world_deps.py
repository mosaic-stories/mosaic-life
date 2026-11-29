"""Shared access dependency for World API routes.

Every World operation resolves the caller's session, legacy membership and role
through :func:`world_access`, so there is one access decision. Credentials other
than the session cookie (bearer tokens) attach here later.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import require_auth
from ..database import get_db
from ..services import knowledge_read as knowledge_read_service
from ..services.knowledge_read import KnowledgeAccess

# Declared on every World router so the contract lists the shared refusals.
WORLD_ACCESS_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Not signed in"},
    403: {"description": "Not a member of the legacy, or no such legacy"},
}


async def world_access(
    legacy_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> KnowledgeAccess:
    """Return the caller's standing for ``legacy_id``.

    Raises 401 without a session, and 403 for a non-member or a legacy that does
    not exist (indistinguishable by design).
    """
    session = require_auth(request)
    return await knowledge_read_service.require_knowledge_access(
        db, legacy_id=legacy_id, user_id=session.user_id
    )
