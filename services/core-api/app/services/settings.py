"""Service layer for user settings operations."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import get_storage_adapter
from ..config import get_settings
from ..models.ai import AIConversation
from ..models.ai_usage import AIUsageEvent
from ..models.app_state import AppState
from ..models.associations import MediaLegacy, StoryLegacy
from ..models.capture import Capture, CaptureMedia
from ..models.derived_text import DerivedText
from ..models.favorite import UserFavorite
from ..models.job import Job
from ..models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from ..models.legacy_link import LegacyLink
from ..models.legacy import Legacy, LegacyMember
from ..models.media import Media
from ..models.notification import Notification
from ..models.person import Person
from ..models.question_response import QuestionResponse
from ..models.story import Story
from ..models.story_attachment import StoryAttachment
from ..models.support_request import SupportRequest
from ..models.user import User
from ..models.user_session import UserSession
from ..schemas.account import DeleteAccountRequest
from ..schemas.preferences import (
    PreferencesResponse,
    PreferencesUpdateRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    UserPreferences,
)
from ..schemas.session import SessionListResponse, SessionResponse
from ..schemas.stats import UserStatsResponse
from .activity import clear_user_activity
from .capture.removal import delete_captures
from .email import send_data_export_email
from .knowledge import ClaimNotFound, recalculate_claim_status, remove_story_knowledge
from .media import world_legacies_by_media
from .media_storage_cleanup import attempt_storage_cleanup, enqueue_storage_cleanup
from .profile import note_user_updated
from .teller import (
    account_person_uses,
    remove_account_person,
    remove_unused_person,
    teller_views,
)
from .world_changes import discard_noted_changes, note_change, note_story_fanout

logger = logging.getLogger(__name__)

# Default preferences
DEFAULT_PREFERENCES = UserPreferences()

DELETE_TOKEN_MAX_AGE_SECONDS = 600
EXPORT_TOKEN_MAX_AGE_SECONDS = 3600


def _get_serializer(salt: str) -> URLSafeTimedSerializer:
    settings = get_settings()
    return URLSafeTimedSerializer(settings.session_secret_key, salt=salt)


async def get_user_preferences(db: AsyncSession, user_id: UUID) -> PreferencesResponse:
    """Get user preferences."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise ValueError(f"User {user_id} not found")

    prefs = user.preferences or {}
    defaults = DEFAULT_PREFERENCES.model_dump()

    return PreferencesResponse(
        theme=prefs.get("theme", defaults["theme"]),
        default_model=prefs.get("default_model", defaults["default_model"]),
        hidden_personas=prefs.get("hidden_personas", defaults["hidden_personas"]),
        activity_tracking_enabled=prefs.get(
            "activity_tracking_enabled", defaults["activity_tracking_enabled"]
        ),
    )


async def update_user_preferences(
    db: AsyncSession, user_id: UUID, data: PreferencesUpdateRequest
) -> PreferencesResponse:
    """Update user preferences."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise ValueError(f"User {user_id} not found")

    # Merge with existing preferences
    # Create a NEW dict to ensure SQLAlchemy detects the change
    current_prefs = dict(user.preferences or {})
    updates = data.model_dump(exclude_none=True)

    for key, value in updates.items():
        current_prefs[key] = value

    # Assign the new dict to trigger SQLAlchemy change detection
    user.preferences = current_prefs

    # If activity tracking was just disabled, purge existing activity data
    if (
        "activity_tracking_enabled" in updates
        and not updates["activity_tracking_enabled"]
    ):
        await clear_user_activity(db, user_id)
        logger.info(
            "user.activity_tracking.disabled_and_purged",
            extra={"user_id": str(user_id)},
        )

    await db.commit()
    await db.refresh(user)

    logger.info(
        "user.preferences.updated",
        extra={"user_id": str(user_id), "updated_fields": list(updates.keys())},
    )

    defaults = DEFAULT_PREFERENCES.model_dump()
    return PreferencesResponse(
        theme=current_prefs.get("theme", defaults["theme"]),
        default_model=current_prefs.get("default_model", defaults["default_model"]),
        hidden_personas=current_prefs.get(
            "hidden_personas", defaults["hidden_personas"]
        ),
        activity_tracking_enabled=current_prefs.get(
            "activity_tracking_enabled", defaults["activity_tracking_enabled"]
        ),
    )


async def get_user_profile(db: AsyncSession, user_id: UUID) -> ProfileResponse:
    """Get user profile."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise ValueError(f"User {user_id} not found")

    return ProfileResponse(
        id=str(user.id),
        email=user.email,
        name=user.name,
        bio=user.bio,
        gender=user.gender,
        avatar_url=user.avatar_url,
        created_at=user.created_at.isoformat(),
    )


async def update_user_profile(
    db: AsyncSession, user_id: UUID, data: ProfileUpdateRequest
) -> ProfileResponse:
    """Update user profile."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise ValueError(f"User {user_id} not found")

    if data.name is not None:
        if data.name != user.name:
            await note_user_updated(db, user_id)
        user.name = data.name
    if "bio" in data.model_fields_set:
        user.bio = data.bio
    if "gender" in data.model_fields_set:
        user.gender = data.gender

    await db.commit()
    await db.refresh(user)

    logger.info("user.profile.updated", extra={"user_id": str(user_id)})

    return ProfileResponse(
        id=str(user.id),
        email=user.email,
        name=user.name,
        bio=user.bio,
        gender=user.gender,
        avatar_url=user.avatar_url,
        created_at=user.created_at.isoformat(),
    )


async def get_user_stats(db: AsyncSession, user_id: UUID) -> UserStatsResponse:
    """Get user statistics."""
    # Get user for member_since
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()

    if not user:
        raise ValueError(f"User {user_id} not found")

    # Count legacies owned by user
    legacies_result = await db.execute(
        select(func.count(Legacy.id)).where(Legacy.created_by == user_id)
    )
    legacies_count = legacies_result.scalar() or 0

    # Count stories across user's legacies
    stories_result = await db.execute(
        select(func.count(Story.id.distinct()))
        .join(StoryLegacy, Story.id == StoryLegacy.story_id)
        .join(Legacy, StoryLegacy.legacy_id == Legacy.id)
        .where(Legacy.created_by == user_id)
    )
    stories_count = stories_result.scalar() or 0

    # Count media items across user's legacies
    media_result = await db.execute(
        select(func.count(Media.id.distinct()))
        .join(MediaLegacy, Media.id == MediaLegacy.media_id)
        .join(Legacy, MediaLegacy.legacy_id == Legacy.id)
        .where(Legacy.created_by == user_id)
    )
    media_count = media_result.scalar() or 0

    # Calculate storage used (sum of media file sizes)
    # Note: Media can be associated with multiple legacies, so we need distinct
    storage_result = await db.execute(
        select(func.coalesce(func.sum(Media.size_bytes.distinct()), 0))
        .join(MediaLegacy, Media.id == MediaLegacy.media_id)
        .join(Legacy, MediaLegacy.legacy_id == Legacy.id)
        .where(Legacy.created_by == user_id)
    )
    storage_used = storage_result.scalar() or 0

    # Count unique collaborators (users who are members of user's legacies)
    collaborators_result = await db.execute(
        select(func.count(func.distinct(LegacyMember.user_id)))
        .join(Legacy, LegacyMember.legacy_id == Legacy.id)
        .where(Legacy.created_by == user_id)
        .where(LegacyMember.user_id != user_id)
    )
    collaborators_count = collaborators_result.scalar() or 0

    # Count active legacy links accessible to user
    links_result = await db.execute(
        select(func.count(LegacyLink.id)).where(
            LegacyLink.status == "active",
            or_(
                LegacyLink.requester_legacy_id.in_(
                    select(Legacy.id).where(Legacy.created_by == user_id)
                ),
                LegacyLink.target_legacy_id.in_(
                    select(Legacy.id).where(Legacy.created_by == user_id)
                ),
            ),
        )
    )
    legacy_links_count = links_result.scalar() or 0

    # Count user's favorites
    favorites_result = await db.execute(
        select(func.count(UserFavorite.id)).where(
            UserFavorite.user_id == user_id,
        )
    )
    favorites_count = favorites_result.scalar() or 0

    # TODO: Add chat_sessions_count when AI chat tracking is implemented
    # TODO: Add legacy_views_total when view tracking is implemented

    return UserStatsResponse(
        member_since=user.created_at,
        legacies_count=legacies_count,
        stories_count=stories_count,
        media_count=media_count,
        storage_used_bytes=storage_used,
        chat_sessions_count=0,  # Placeholder
        legacy_views_total=0,  # Placeholder
        collaborators_count=collaborators_count,
        legacy_links_count=legacy_links_count,
        favorites_count=favorites_count,
    )


def _session_expiry_cutoff() -> datetime:
    """Timestamp before which a session's cookie can no longer authenticate.

    Session cookies are signed with a fixed max-age at login and never
    refreshed (see auth/router.py::_build_and_set_session) — so a
    UserSession row older than this is inert even if nothing ever set
    revoked_at on it.
    """
    settings = get_settings()
    return datetime.now(timezone.utc) - timedelta(
        seconds=settings.session_cookie_max_age
    )


async def expire_stale_sessions(db: AsyncSession, user_id: UUID) -> None:
    """Mark a user's sessions past the cookie's absolute max age as revoked.

    Does not commit — leaves the transaction boundary to the caller, since
    every current call site persists this alongside other writes of its own.
    """
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.created_at < _session_expiry_cutoff(),
        )
        .values(revoked_at=datetime.now(timezone.utc))
        # "fetch" re-selects matched PKs in SQL and syncs the ORM session
        # from that, rather than the default "evaluate" strategy which
        # re-checks the WHERE clause against in-memory objects — SQLite
        # hands back naive datetimes for DateTime(timezone=True) columns,
        # which blows up comparing against our tz-aware cutoff there (see
        # the same caveat in auth/middleware.py).
        .execution_options(synchronize_session="fetch")
    )


async def upsert_user_session(
    db: AsyncSession,
    user_id: UUID,
    session_token_hash: str,
    device_info: str | None,
    ip_address: str | None,
) -> None:
    """Ensure a live user session exists for the provided token hash."""
    await expire_stale_sessions(db, user_id)

    result = await db.execute(
        select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.session_token == session_token_hash,
        )
    )
    existing_session = result.scalar_one_or_none()

    now = datetime.now(timezone.utc)
    if existing_session:
        if existing_session.revoked_at is not None:
            existing_session.revoked_at = None
        existing_session.last_active_at = now
        if device_info:
            existing_session.device_info = device_info
        if ip_address:
            existing_session.ip_address = ip_address
        await db.commit()
        return

    session = UserSession(
        user_id=user_id,
        session_token=session_token_hash,
        device_info=device_info,
        ip_address=ip_address,
        location=None,
        last_active_at=now,
    )
    db.add(session)
    await db.commit()


async def get_user_sessions(
    db: AsyncSession,
    user_id: UUID,
    current_session_token_hash: str | None,
) -> SessionListResponse:
    """Get active sessions for a user."""
    result = await db.execute(
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.created_at >= _session_expiry_cutoff(),
        )
        .order_by(UserSession.last_active_at.desc())
    )
    sessions = list(result.scalars().all())

    session_items = [
        SessionResponse(
            id=session.id,
            device_info=session.device_info,
            location=session.location,
            last_active_at=session.last_active_at,
            created_at=session.created_at,
            is_current=(
                current_session_token_hash is not None
                and session.session_token == current_session_token_hash
            ),
        )
        for session in sessions
    ]

    return SessionListResponse(sessions=session_items)


async def revoke_user_session(
    db: AsyncSession,
    user_id: UUID,
    session_id: UUID,
    current_session_token_hash: str | None,
) -> None:
    """Revoke a non-current active session."""
    result = await db.execute(
        select(UserSession).where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise ValueError("Session not found")

    if (
        current_session_token_hash is not None
        and session.session_token == current_session_token_hash
    ):
        raise PermissionError("Cannot revoke current session")

    session.revoked_at = datetime.now(timezone.utc)
    await db.commit()


def create_account_deletion_token(user_id: UUID) -> tuple[str, datetime]:
    """Create short-lived account deletion confirmation token."""
    serializer = _get_serializer("account-delete")
    token = serializer.dumps({"user_id": str(user_id)})
    expires_at = datetime.now(timezone.utc) + timedelta(
        seconds=DELETE_TOKEN_MAX_AGE_SECONDS
    )
    return token, expires_at


async def delete_user_account(
    db: AsyncSession,
    user_id: UUID,
    request: DeleteAccountRequest,
) -> None:
    """Delete current user account after token and confirmation validation."""
    if request.confirmation_text.strip().upper() != "DELETE":
        raise ValueError("Invalid confirmation text")

    serializer = _get_serializer("account-delete")
    try:
        payload = serializer.loads(
            request.confirmation_token,
            max_age=DELETE_TOKEN_MAX_AGE_SECONDS,
        )
    except SignatureExpired as exc:
        raise ValueError("Confirmation token expired") from exc
    except BadSignature as exc:
        raise ValueError("Invalid confirmation token") from exc

    if payload.get("user_id") != str(user_id):
        raise ValueError("Invalid confirmation token")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise ValueError("User not found")

    # Knowledge review marks go with the account (design D4). The statuses of
    # the claims they touched are recalculated in this same transaction, so
    # collect the claim ids before the marks disappear. Marks and provenance
    # are cleared explicitly so the result does not depend on the database
    # enforcing the foreign-key cascade / SET NULL (SQLite does not by default).
    try:
        marked_claim_ids = list(
            (
                await db.execute(
                    select(KgClaimVote.claim_id).where(KgClaimVote.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )
        await db.execute(delete(KgClaimVote).where(KgClaimVote.user_id == user_id))
        # App state: private documents go, shared ones stay without naming the
        # account (explicit for the same reason as the marks above).
        await db.execute(delete(AppState).where(AppState.user_id == user_id))
        # Question responses are the member's own; they go with the account.
        await db.execute(
            delete(QuestionResponse).where(QuestionResponse.user_id == user_id)
        )
        await db.execute(
            update(AppState)
            .where(AppState.updated_by_user_id == user_id)
            .values(updated_by_user_id=None)
        )
        # Captures, jobs and usage records are the member's own and go with the
        # account; derived text they asked for stays with its source's owner
        # without naming them (page-to-story D5, D7, D8). Explicit, like the
        # rows above, so SQLite matches PostgreSQL's cascade and SET NULL.
        await delete_captures(db, Capture.user_id == user_id)
        await db.execute(delete(Job).where(Job.user_id == user_id))
        await db.execute(delete(AIUsageEvent).where(AIUsageEvent.user_id == user_id))
        await db.execute(
            update(DerivedText)
            .where(DerivedText.requested_by_user_id == user_id)
            .values(requested_by_user_id=None)
        )
        # Claims the account asserted lose their asserting user (a visible change).
        for claim_id, claim_legacy_id in (
            await db.execute(
                select(KgClaim.id, KgClaim.legacy_id).where(
                    KgClaim.asserted_by_user_id == user_id
                )
            )
        ).all():
            note_change(db, claim_legacy_id, "claim.updated", "claim", claim_id)
        await db.execute(
            update(KgClaim)
            .where(KgClaim.asserted_by_user_id == user_id)
            .values(asserted_by_user_id=None)
        )

        story_ids = (
            (await db.execute(select(Story.id).where(Story.author_id == user_id)))
            .scalars()
            .all()
        )

        # Note the removals before the user row goes. No member.changed is
        # noted for the departing member: it is addressed to them alone, no one
        # could read it, and its audience row is gone by commit time (foreign
        # key). Legacies the account created are deleted with it (created_by
        # cascades), so nothing may be noted for them; they are dropped from
        # the notes before the commit below.
        doomed_legacy_ids = set(
            (await db.execute(select(Legacy.id).where(Legacy.created_by == user_id)))
            .scalars()
            .all()
        )
        if doomed_legacy_ids:
            await db.execute(
                delete(AppState).where(AppState.legacy_id.in_(doomed_legacy_ids))
            )
            await db.execute(
                delete(QuestionResponse).where(
                    QuestionResponse.legacy_id.in_(doomed_legacy_ids)
                )
            )
            # Other members' captures and jobs in those legacies go with them;
            # their usage records stay without the legacy.
            await delete_captures(db, Capture.legacy_id.in_(doomed_legacy_ids))
            await db.execute(delete(Job).where(Job.legacy_id.in_(doomed_legacy_ids)))
            await db.execute(
                update(AIUsageEvent)
                .where(AIUsageEvent.legacy_id.in_(doomed_legacy_ids))
                .values(legacy_id=None)
            )
        for story_id in story_ids:
            story_legacy_ids = (
                (
                    await db.execute(
                        select(StoryLegacy.legacy_id).where(
                            StoryLegacy.story_id == story_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            await note_story_fanout(db, story_id, story_legacy_ids, "story.removed")
            await remove_story_knowledge(db, story_id)

        # Owned media go with the account (story-attachments D8). The users
        # cascade removes the rows, so read them first. Every stored file gets a
        # durable cleanup row in this transaction; confirmed items, the only
        # ones others can see, are noted as removed in each legacy that shows
        # them (gallery, or a story they are attached to). The cascade is a
        # bulk path the tripwire cannot see; tests cover it directly.
        owned_media = (
            await db.execute(
                select(Media.id, Media.storage_path, Media.confirmed_at).where(
                    Media.owner_id == user_id
                )
            )
        ).all()
        storage_paths = [path for _, path, _ in owned_media if path]
        confirmed_media_ids = [
            media_id for media_id, _, confirmed in owned_media if confirmed is not None
        ]
        media_legacies = await world_legacies_by_media(db, confirmed_media_ids)
        for media_id in sorted(media_legacies, key=str):
            for legacy_id in sorted(media_legacies[media_id], key=str):
                note_change(db, legacy_id, "media.removed", "media", media_id)
        await enqueue_storage_cleanup(db, storage_paths)

        # Person records (story-told-by design D6, (a)). Read before the users
        # foreign keys act: the record linked to the account, and the records
        # the account's own stories, media and legacies use.
        linked_person_id = (
            await db.execute(select(Person.id).where(Person.user_id == user_id))
        ).scalar_one_or_none()
        person_candidates = await account_person_uses(db, user_id, doomed_legacy_ids)
        # Records the account created stay, without naming it (explicit, like
        # the marks above, so SQLite matches PostgreSQL's SET NULL).
        await db.execute(
            update(Person)
            .where(Person.created_by_user_id == user_id)
            .values(created_by_user_id=None)
        )

        await db.delete(user)
        await db.flush()

        # The linked record goes (or, as a legacy's subject, is unlinked) and
        # stories naming it are noted; then each record only the account's
        # content used goes with it.
        await remove_account_person(db, linked_person_id)
        for person_id in sorted(person_candidates - {linked_person_id}, key=str):
            await remove_unused_person(db, person_id, reason="account_deleted")

        for claim_id in marked_claim_ids:
            try:
                await recalculate_claim_status(db, claim_id, note=True)
            except ClaimNotFound:
                # The claim went away with the account's own content.
                continue
        discard_noted_changes(db, doomed_legacy_ids)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # The account is gone. Removing its files is attempted now; a failure is
    # logged and counted and leaves the cleanup rows for retry, but never
    # fails or undoes the deletion.
    if storage_paths:
        outcome = await attempt_storage_cleanup(db, get_storage_adapter, storage_paths)
        logger.info(
            "account.media_files_deleted",
            extra={"count": outcome.deleted, "failed": outcome.failed},
        )


def _create_export_token(user_id: UUID) -> tuple[str, datetime]:
    serializer = _get_serializer("user-export")
    token = serializer.dumps({"user_id": str(user_id)})
    expires_at = datetime.now(timezone.utc) + timedelta(
        seconds=EXPORT_TOKEN_MAX_AGE_SECONDS
    )
    return token, expires_at


def _validate_export_token(user_id: UUID, token: str) -> None:
    serializer = _get_serializer("user-export")
    try:
        payload = serializer.loads(token, max_age=EXPORT_TOKEN_MAX_AGE_SECONDS)
    except SignatureExpired as exc:
        raise ValueError("Export token expired") from exc
    except BadSignature as exc:
        raise ValueError("Invalid export token") from exc

    if payload.get("user_id") != str(user_id):
        raise ValueError("Invalid export token")


async def request_user_data_export(
    db: AsyncSession,
    user_id: UUID,
) -> tuple[str, datetime]:
    """Create a user export token and email a download link."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise ValueError(f"User {user_id} not found")

    token, expires_at = _create_export_token(user_id)
    settings = get_settings()
    download_url = f"{settings.api_url}/api/users/me/export/{token}"

    await send_data_export_email(
        to_email=user.email,
        download_url=download_url,
        expires_at=expires_at,
    )

    logger.info(
        "user.export.requested",
        extra={"user_id": str(user_id), "expires_at": expires_at.isoformat()},
    )

    return download_url, expires_at


async def _build_knowledge_export(
    db: AsyncSession, user_id: UUID, story_ids: list[UUID]
) -> dict[str, Any]:
    """Claims evidenced by the user's stories, and the user's own review marks."""
    subject = aliased(KgNode)
    obj = aliased(KgNode)

    claim_rows = (
        await db.execute(
            select(
                KgClaim,
                subject.name,
                subject.type,
                obj.name,
                obj.type,
                KgClaimEvidence.story_id,
                KgClaimEvidence.role,
            )
            .join(KgClaimEvidence, KgClaimEvidence.claim_id == KgClaim.id)
            .join(subject, subject.id == KgClaim.subject_node_id)
            .outerjoin(obj, obj.id == KgClaim.object_node_id)
            .where(KgClaimEvidence.story_id.in_(story_ids))
            .order_by(KgClaim.created_at, KgClaim.id, KgClaimEvidence.story_id)
        )
    ).all()

    claims: dict[UUID, dict[str, Any]] = {}
    for claim, subj_name, subj_type, obj_name, obj_type, story_id, role in claim_rows:
        entry = claims.get(claim.id)
        if entry is None:
            entry = claims[claim.id] = {
                "id": str(claim.id),
                "legacy_id": str(claim.legacy_id),
                "subject": {"name": subj_name, "type": subj_type},
                "predicate": claim.predicate,
                "object": (
                    {"name": obj_name, "type": obj_type}
                    if obj_name is not None
                    else None
                ),
                "object_value": claim.object_value,
                "qualifier": claim.qualifier,
                "status": claim.status,
                "provenance": {
                    "source_kind": claim.source_kind,
                    "model_id": claim.model_id,
                    "confidence": claim.confidence,
                    "asserted_by_you": claim.asserted_by_user_id == user_id,
                    "asserted_at": claim.created_at.isoformat(),
                },
                "evidence": [],
            }
        entry["evidence"].append({"story_id": str(story_id), "role": role})

    mark_rows = (
        await db.execute(
            select(KgClaimVote, KgClaim, subject.name, obj.name)
            .join(KgClaim, KgClaim.id == KgClaimVote.claim_id)
            .join(subject, subject.id == KgClaim.subject_node_id)
            .outerjoin(obj, obj.id == KgClaim.object_node_id)
            .where(KgClaimVote.user_id == user_id)
            .order_by(KgClaimVote.created_at, KgClaimVote.claim_id)
        )
    ).all()
    marks = [
        {
            "claim_id": str(vote.claim_id),
            "legacy_id": str(claim.legacy_id),
            "subject": subj_name,
            "predicate": claim.predicate,
            "object": obj_name if obj_name is not None else claim.object_value,
            "vote": vote.vote,
            "marked_at": vote.updated_at.isoformat(),
        }
        for vote, claim, subj_name, obj_name in mark_rows
    ]
    return {"claims": list(claims.values()), "marks": marks}


async def _build_apps_export(db: AsyncSession, user_id: UUID) -> list[dict[str, Any]]:
    """App documents: the user's private ones and shared ones of legacies they created."""
    created = select(Legacy.id).where(Legacy.created_by == user_id)
    rows = (
        (
            await db.execute(
                select(AppState)
                .where(
                    or_(
                        AppState.user_id == user_id,
                        (AppState.user_id.is_(None))
                        & (AppState.legacy_id.in_(created)),
                    )
                )
                .order_by(
                    AppState.app_id,
                    AppState.legacy_id,
                    AppState.user_id.is_(None),
                    AppState.key,
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "app_id": row.app_id,
            "legacy_id": str(row.legacy_id),
            "scope": "shared" if row.user_id is None else "me",
            "key": row.key,
            "value": row.value,
            "version": row.version,
            "updated_at": row.updated_at.isoformat(),
        }
        for row in rows
    ]


async def _build_questions_export(
    db: AsyncSession, user_id: UUID
) -> list[dict[str, Any]]:
    """The member's replies to questions. The question text is not stored."""
    rows = (
        (
            await db.execute(
                select(QuestionResponse)
                .where(QuestionResponse.user_id == user_id)
                .order_by(
                    QuestionResponse.legacy_id,
                    QuestionResponse.created_at,
                    QuestionResponse.question_key,
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "question_key": row.question_key,
            "legacy_id": str(row.legacy_id),
            "response": row.response,
            "story_id": str(row.story_id) if row.story_id is not None else None,
            "conversation_id": (
                str(row.conversation_id) if row.conversation_id is not None else None
            ),
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }
        for row in rows
    ]


async def _build_captures_export(
    db: AsyncSession, user_id: UUID
) -> list[dict[str, Any]]:
    """The member's captures, each with its pages in reading order."""
    captures = (
        (
            await db.execute(
                select(Capture)
                .where(Capture.user_id == user_id)
                .order_by(Capture.created_at, Capture.id)
            )
        )
        .scalars()
        .all()
    )
    pages: dict[UUID, list[dict[str, Any]]] = {c.id: [] for c in captures}
    if pages:
        page_rows = await db.execute(
            select(
                CaptureMedia.capture_id, CaptureMedia.media_id, CaptureMedia.position
            )
            .where(CaptureMedia.capture_id.in_(list(pages)))
            .order_by(CaptureMedia.capture_id, CaptureMedia.position)
        )
        for capture_id, media_id, position in page_rows.all():
            pages[capture_id].append({"media_id": str(media_id), "position": position})
    return [
        {
            "id": str(capture.id),
            "legacy_id": str(capture.legacy_id),
            "kind": capture.kind,
            "status": capture.status,
            "pages": pages[capture.id],
            "story_id": str(capture.story_id) if capture.story_id is not None else None,
            "question_id": capture.question_id,
            "drafted_by_hand": capture.drafted_by_hand,
            "created_at": capture.created_at.isoformat(),
            "updated_at": capture.updated_at.isoformat(),
        }
        for capture in captures
    ]


async def _build_derived_texts_export(
    db: AsyncSession, user_id: UUID
) -> list[dict[str, Any]]:
    """Derived text of every media item the member owns.

    The requester is reported only as whether it was the member, so the export
    names no other account.
    """
    rows = (
        (
            await db.execute(
                select(DerivedText)
                .join(Media, Media.id == DerivedText.media_id)
                .where(Media.owner_id == user_id)
                .order_by(DerivedText.media_id, DerivedText.kind)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "media_id": str(row.media_id),
            "kind": row.kind,
            "language": row.language,
            "provider": row.provider,
            "model": row.model,
            "text": row.text,
            "segments": row.segments,
            "requested_by_you": row.requested_by_user_id == user_id,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


async def _build_ai_usage_export(
    db: AsyncSession, user_id: UUID
) -> list[dict[str, Any]]:
    """The member's usage records. Units a provider did not report stay null."""
    rows = (
        (
            await db.execute(
                select(AIUsageEvent)
                .where(AIUsageEvent.user_id == user_id)
                .order_by(AIUsageEvent.created_at, AIUsageEvent.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "legacy_id": str(row.legacy_id) if row.legacy_id is not None else None,
            "operation": row.operation,
            "provider": row.provider,
            "model": row.model,
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "audio_seconds": (
                float(row.audio_seconds) if row.audio_seconds is not None else None
            ),
            "images": row.images,
            "key_source": row.key_source,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


async def get_user_data_export(
    db: AsyncSession,
    user_id: UUID,
    token: str,
) -> dict[str, Any]:
    """Build account export payload after validating export token."""
    _validate_export_token(user_id, token)

    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if not user:
        raise ValueError("User not found")

    legacies_result = await db.execute(
        select(Legacy).where(Legacy.created_by == user_id)
    )
    legacies = list(legacies_result.scalars().all())

    stories_result = await db.execute(select(Story).where(Story.author_id == user_id))
    stories = list(stories_result.scalars().all())

    media_result = await db.execute(
        select(Media).where(Media.owner_id == user_id, Media.confirmed_at.is_not(None))
    )
    media_items = list(media_result.scalars().all())

    support_result = await db.execute(
        select(SupportRequest).where(SupportRequest.user_id == user_id)
    )
    support_requests = list(support_result.scalars().all())

    notifications_result = await db.execute(
        select(Notification).where(Notification.user_id == user_id)
    )
    notifications = list(notifications_result.scalars().all())

    conversations_result = await db.execute(
        select(AIConversation).where(AIConversation.user_id == user_id)
    )
    conversations = list(conversations_result.scalars().all())

    story_assoc_result = await db.execute(
        select(StoryLegacy.story_id, StoryLegacy.legacy_id, StoryLegacy.role).where(
            StoryLegacy.story_id.in_([story.id for story in stories])
        )
    )
    story_associations = [
        {
            "story_id": str(story_id),
            "legacy_id": str(legacy_id),
            "role": role,
        }
        for story_id, legacy_id, role in story_assoc_result.fetchall()
    ]

    media_assoc_result = await db.execute(
        select(MediaLegacy.media_id, MediaLegacy.legacy_id, MediaLegacy.role).where(
            MediaLegacy.media_id.in_([item.id for item in media_items])
        )
    )
    media_associations = [
        {
            "media_id": str(media_id),
            "legacy_id": str(legacy_id),
            "role": role,
        }
        for media_id, legacy_id, role in media_assoc_result.fetchall()
    ]

    # Attachments of the member's own stories, in story then position order.
    attachment_rows: list[StoryAttachment] = []
    if stories:
        attachment_result = await db.execute(
            select(StoryAttachment)
            .where(StoryAttachment.story_id.in_([story.id for story in stories]))
            .order_by(StoryAttachment.story_id, StoryAttachment.position)
        )
        attachment_rows = list(attachment_result.scalars().all())
    # Another member's gallery photo on the member's story (photo-intake D7) is
    # listed by media id only: the media list above holds the member's own
    # files, and ``owned_by_other`` says why this one has no entry there.
    owned_attached: set[UUID] = set()
    if attachment_rows:
        owned_attached = set(
            (
                await db.execute(
                    select(Media.id).where(
                        Media.id.in_({row.media_id for row in attachment_rows}),
                        Media.owner_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
    story_attachments = [
        {
            "story_id": str(row.story_id),
            "media_id": str(row.media_id),
            "role": row.role,
            "position": row.position,
            "range": row.range,
            "added_by": str(row.added_by),
            "owned_by_other": row.media_id not in owned_attached,
        }
        for row in attachment_rows
    ]

    # Stable, absolute links to the content route. They work for the signed-in
    # owner while the account exists. Never a signed storage URL: those expire
    # within the export link's lifetime (story-attachments D7).
    api_base = get_settings().api_url.rstrip("/")

    membership_result = await db.execute(
        select(LegacyMember).where(LegacyMember.user_id == user_id)
    )
    memberships = list(membership_result.scalars().all())

    # Tellers (with the confirmation the author gave, which only they see) and
    # the person records the member created. Linked-account records made on the
    # member's behalf are skipped (story-told-by 3.1).
    teller_by_story = await teller_views(db, stories, user_id)
    created_people = list(
        (
            await db.execute(
                select(
                    Person,
                    select(Legacy.id)
                    .where(Legacy.person_id == Person.id)
                    .exists()
                    .label("is_subject"),
                )
                .where(
                    Person.created_by_user_id == user_id,
                    Person.user_id.is_(None),
                )
                .order_by(Person.created_at, Person.id)
            )
        ).all()
    )

    export_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "avatar_url": user.avatar_url,
            "bio": user.bio,
            "preferences": user.preferences or {},
            "created_at": user.created_at.isoformat(),
        },
        "summary": {
            "legacies_count": len(legacies),
            "stories_count": len(stories),
            "media_count": len(media_items),
            "memberships_count": len(memberships),
            "support_requests_count": len(support_requests),
            "notifications_count": len(notifications),
            "conversations_count": len(conversations),
        },
        "legacies": [
            {
                "id": str(legacy.id),
                "name": legacy.name,
                "birth_date": legacy.birth_date.isoformat()
                if legacy.birth_date
                else None,
                "death_date": legacy.death_date.isoformat()
                if legacy.death_date
                else None,
                "biography": legacy.biography,
                "visibility": legacy.visibility,
                "created_at": legacy.created_at.isoformat(),
            }
            for legacy in legacies
        ],
        "stories": [
            {
                "id": str(story.id),
                "title": story.title,
                "content": story.content,
                "visibility": story.visibility,
                "created_at": story.created_at.isoformat(),
                "updated_at": story.updated_at.isoformat(),
                "teller": (
                    teller.model_dump(mode="json")
                    if (teller := teller_by_story.get(story.id)) is not None
                    else None
                ),
            }
            for story in stories
        ],
        "people": [
            {
                "id": str(person.id),
                "name": person.canonical_name,
                "kind": "subject" if is_subject else "person",
                "created_at": person.created_at.isoformat(),
            }
            for person, is_subject in created_people
        ],
        "story_associations": story_associations,
        "media": [
            {
                "id": str(item.id),
                "filename": item.filename,
                "content_type": item.content_type,
                "size_bytes": item.size_bytes,
                "storage_path": item.storage_path,
                "consent": item.consent,
                "duration_ms": item.duration_ms,
                "caption": item.caption,
                "date_taken": item.date_taken,
                "location": item.location,
                "era": item.era,
                "confirmed_at": item.confirmed_at.isoformat()
                if item.confirmed_at
                else None,
                # An unconfirmed upload has no readable content yet.
                "content_url": f"{api_base}/api/media/{item.id}/content"
                if item.confirmed_at
                else None,
                "created_at": item.created_at.isoformat(),
            }
            for item in media_items
        ],
        "media_associations": media_associations,
        "story_attachments": story_attachments,
        "memberships": [
            {
                "legacy_id": str(member.legacy_id),
                "role": member.role,
                "joined_at": member.joined_at.isoformat(),
            }
            for member in memberships
        ],
        "support_requests": [
            {
                "id": str(item.id),
                "category": item.category,
                "subject": item.subject,
                "message": item.message,
                "context": item.context,
                "status": item.status,
                "created_at": item.created_at.isoformat(),
            }
            for item in support_requests
        ],
        "notifications": [
            {
                "id": str(item.id),
                "type": item.type,
                "title": item.title,
                "message": item.message,
                "status": item.status,
                "created_at": item.created_at.isoformat(),
            }
            for item in notifications
        ],
        "ai_conversations": [
            {
                "id": str(item.id),
                "persona_id": item.persona_id,
                "title": item.title,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
            }
            for item in conversations
        ],
        "knowledge": await _build_knowledge_export(
            db, user_id, [story.id for story in stories]
        ),
        "apps": await _build_apps_export(db, user_id),
        "questions": await _build_questions_export(db, user_id),
        "captures": await _build_captures_export(db, user_id),
        "derived_texts": await _build_derived_texts_export(db, user_id),
        "ai_usage": await _build_ai_usage_export(db, user_id),
    }

    return export_data
