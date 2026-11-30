"""World waiting read: what waits for one member in one legacy.

Implements design D2 and D3 of the ``overview-waiting-card`` change. A detail is
waiting when it is an entity of the legacy, other than the legacy's subject,
whose identity claim is visible to the caller and still ``proposed``: the set
the legacy page labels "Suggested". The predicate is assembled from the
knowledge read helpers the snapshot uses, so the two cannot drift apart.

Only reviewers are told anything. For a caller who cannot review the read
answers zero without querying claims. The read writes nothing (no change-log
entry), and its answer depends only on what the caller can see now.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import cast

from opentelemetry import trace
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models.knowledge_graph import KgClaim, KgNode
from ..observability.metrics import WORLD_WAITING_DURATION
from ..schemas.knowledge import NodeType
from ..schemas.world import (
    MemberRole,
    WorldViewer,
    WorldWaiting,
    WorldWaitingDetail,
    WorldWaitingDetails,
)
from .knowledge import IDENTITY_PREDICATE
from .knowledge_read import (
    KnowledgeAccess,
    _listable_nodes_where,
    _visible_claims_where,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world")

SAMPLE_SIZE = 3


def _waiting_where(access: KnowledgeAccess) -> list[ColumnElement[bool]]:
    """Conditions on ``KgNode`` joined to its identity ``KgClaim`` (one row each)."""
    return [
        *_listable_nodes_where(access),
        KgClaim.predicate == IDENTITY_PREDICATE,
        *_visible_claims_where(access, ["proposed"]),
    ]


async def read_waiting(db: AsyncSession, access: KnowledgeAccess) -> WorldWaiting:
    """The caller's waiting details for the legacy in ``access``."""
    started = time.perf_counter()
    with tracer.start_as_current_span("world.waiting.read") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("can_review", access.can_review)
        count = 0
        newest_at: datetime | None = None
        sample: list[WorldWaitingDetail] = []
        if access.can_review:
            where = _waiting_where(access)
            joined = KgClaim.subject_node_id == KgNode.id
            count, newest_at = (
                await db.execute(
                    select(func.count(KgNode.id), func.max(KgClaim.created_at))
                    .select_from(KgNode)
                    .join(KgClaim, joined)
                    .where(*where)
                )
            ).one()
            if count:
                rows = await db.execute(
                    select(KgNode.id, KgNode.type, KgNode.name)
                    .select_from(KgNode)
                    .join(KgClaim, joined)
                    .where(*where)
                    .order_by(KgClaim.created_at.desc(), KgNode.name_key, KgNode.id)
                    .limit(SAMPLE_SIZE)
                )
                sample = [
                    WorldWaitingDetail(
                        id=node_id, type=cast(NodeType, node_type), name=name
                    )
                    for node_id, node_type, name in rows.all()
                ]
        result = WorldWaiting(
            viewer=WorldViewer(
                role=cast(MemberRole, access.role), can_review=access.can_review
            ),
            details=WorldWaitingDetails(
                count=count, newest_at=newest_at, sample=sample
            ),
        )
        span.set_attribute("count", count)
        WORLD_WAITING_DURATION.observe(time.perf_counter() - started)
        # Detail names are never logged.
        logger.info(
            "world.waiting.served",
            extra={
                "legacy_id": str(access.legacy_id),
                "user_id": str(access.user_id),
                "can_review": access.can_review,
                "count": count,
            },
        )
    return result
