"""Experimental World API event stream.

``GET /api/world/v1/legacies/{legacy_id}/events``. See the ``world-events`` spec
of the ``world-api-foundation`` change.

Refusal order: sign-in (401), membership (403), the ``WORLD_EVENTS_ENABLED`` flag
(503), then the stream limits (429). Access is decided first so a caller who is
not a member never learns whether streams are switched on. Nothing is written to
the response body before the last of those has passed.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from ..config import get_settings
from ..database import get_db
from ..observability.metrics import WORLD_STREAM_REFUSALS
from ..services import world_events as world_events_service
from ..services.knowledge_read import KnowledgeAccess
from ..services.world_events import StreamConfig, StreamSession, Subscriber
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-events", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

_EXPERIMENTAL = {"x-experimental": True}


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "An event stream. Each event's `id` is the position to send "
        "back as `Last-Event-ID` when reconnecting.",
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    },
    429: {"description": "The caller or the service has too many open streams."},
    503: {"description": "Event streams are turned off."},
}


@router.get(
    "/events",
    operation_id="streamEvents",
    response_class=EventStreamResponse,
    responses=_RESPONSES,
    summary="Stream a legacy's changes (experimental)",
    description=(
        "**Experimental.** A Server-Sent Events stream telling a member that "
        "what they can see of one legacy changed. Sends a keep-alive comment "
        "every 25 seconds and ends after at most 10 minutes with a hint to "
        "reconnect; reconnect with `Last-Event-ID` to resume. Members only. "
        "Answers 429 when the caller or the service has too many streams open "
        "and 503 when streams are turned off."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def stream_events(
    request: Request,
    last_event_id: str | None = Header(
        None,
        alias="Last-Event-ID",
        description="The `id` of the last event received, sent by `EventSource` "
        "when it reconnects.",
    ),
    include: Literal["disputed"] | None = Query(
        None,
        description="`disputed` makes the stream follow the view of a snapshot "
        "requested with `include=disputed` (honored for `advocate` and above).",
    ),
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    # The access check is done. Give the connection back now: yield-dependency
    # sessions otherwise live until the response ends, and a stream lasts minutes.
    await db.close()

    settings = get_settings()
    if not settings.world_events_enabled:
        WORLD_STREAM_REFUSALS.labels(reason="disabled").inc()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Event streams are turned off",
        )

    watcher = world_events_service.get_watcher()
    per_user = settings.world_events_max_streams_per_user
    per_process = settings.world_events_max_streams_per_process

    def too_many(reason: str) -> HTTPException:
        WORLD_STREAM_REFUSALS.labels(reason=reason).inc()
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many open event streams",
            headers={"Retry-After": "30"},
        )

    refusal = watcher.refusal_reason(
        access.user_id, per_user=per_user, per_process=per_process
    )
    if refusal:
        raise too_many(refusal)

    # The baseline is read before registering so a change committed in between
    # still wakes this stream. Nothing awaits between the check and the add.
    subscriber = Subscriber(
        user_id=access.user_id,
        legacy_id=access.legacy_id,
        role=access.role,
        can_review=access.can_review,
        last_event_id=last_event_id,
        observed_version=await watcher.read_head(access.legacy_id),
        include_disputed=include == "disputed",
    )
    if last_event_id is None:
        # Resumes are settled by the first on_wake; a first connection needs the
        # view its first change is compared with.
        await world_events_service.establish_baseline(subscriber)
    refusal = watcher.refusal_reason(
        access.user_id, per_user=per_user, per_process=per_process
    )
    if refusal:
        raise too_many(refusal)
    watcher.subscribe(subscriber)
    stream = StreamSession(watcher, subscriber)

    config = StreamConfig(
        heartbeat_seconds=settings.world_events_heartbeat_seconds,
        lifetime_seconds=settings.world_events_lifetime_seconds,
    )
    return EventStreamResponse(
        world_events_service.stream_events(stream, config, request.is_disconnected),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        # Releases the slot if the body generator never got to start.
        background=BackgroundTask(stream.close, "disconnected"),
    )
