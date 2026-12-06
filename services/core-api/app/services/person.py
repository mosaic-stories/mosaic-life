"""Person matching and management service."""

import logging
from datetime import date
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.associations import MediaLegacy, MediaPerson, StoryLegacy
from ..models.legacy import Legacy, LegacyMember
from ..models.media import Media
from ..models.person import Person
from ..models.story import Story
from ..schemas.person import PersonMatchCandidate, PersonSearchResult
from .legacy import ROLE_LEVELS
from .subject_discovery import subject_discoverable_by
from .teller import visible_people
from .world_changes import note_change

logger = logging.getLogger(__name__)

# Confidence weights
NAME_WEIGHT = 0.4
ALIAS_WEIGHT = 0.15
BIRTH_DATE_WEIGHT = 0.2
DEATH_DATE_WEIGHT = 0.15
LOCATION_WEIGHT = 0.1

NAME_SIMILARITY_FLOOR = 0.3


def _date_proximity_score(d1: date | None, d2: date | None) -> float:
    """Score date proximity: exact=1.0, ±1yr=0.7, ±2yr=0.4, else 0.0."""
    if d1 is None or d2 is None:
        return 0.0
    diff = abs((d1 - d2).days)
    if diff == 0:
        return 1.0
    if diff <= 365:
        return 0.7
    if diff <= 730:
        return 0.4
    return 0.0


def _get_dialect_name(db: AsyncSession) -> str:
    """Detect the database dialect name from the async session."""
    try:
        # SQLAlchemy 2.x: access sync_session's bind if available
        sync_session = db.sync_session
        if sync_session.bind is not None:
            return sync_session.bind.dialect.name
    except Exception:
        pass
    # Fall back to "unknown" which triggers the SQLite-compatible path
    return "unknown"


async def find_match_candidates(
    db: AsyncSession,
    viewer_id: UUID,
    name: str,
    birth_date: date | None = None,
    death_date: date | None = None,
    locations: list[str] | None = None,
    exclude_person_id: UUID | None = None,
    limit: int = 5,
) -> list[PersonMatchCandidate]:
    """Find person match candidates for the given search criteria.

    Uses pg_trgm similarity on PostgreSQL for fuzzy name matching, with
    a LIKE-based fallback for SQLite (used in tests).

    Only legacy subjects are candidates, and only through legacies the viewer
    may discover (``subject_discoverable_by``). The filter applies before
    ranking, the limit and ``legacy_count``, so a hidden legacy neither adds a
    candidate nor counts toward one. Tellers and people tagged in photos are
    never candidates.

    Args:
        db: Database session.
        viewer_id: The signed-in user asking.
        name: Name to match against.
        birth_date: Optional birth date to boost confidence.
        death_date: Optional death date to boost confidence.
        locations: Optional list of locations to boost confidence.
        exclude_person_id: Optional person ID to exclude from results.
        limit: Maximum number of candidates to return.

    Returns:
        List of PersonMatchCandidate ordered by descending confidence.
    """
    dialect_name = _get_dialect_name(db)

    if dialect_name == "postgresql":
        similarity_col = func.similarity(Person.canonical_name, name)
        query = (
            select(
                Person,
                similarity_col.label("name_sim"),
                func.count(func.distinct(Legacy.id)).label("legacy_count"),
            )
            .join(Legacy, Legacy.person_id == Person.id)
            .where(subject_discoverable_by(viewer_id))
            .where(similarity_col >= NAME_SIMILARITY_FLOOR)
            .group_by(Person.id)
            .order_by(similarity_col.desc())
            .limit(limit * 2)
        )
    else:
        # SQLite fallback: LIKE-based matching (case-insensitive via ilike)
        query = (
            select(
                Person,
                func.count(func.distinct(Legacy.id)).label("legacy_count"),
            )
            .join(Legacy, Legacy.person_id == Person.id)
            .where(subject_discoverable_by(viewer_id))
            .where(Person.canonical_name.ilike(f"%{name}%"))
            .group_by(Person.id)
            .limit(limit * 2)
        )

    if exclude_person_id is not None:
        query = query.where(Person.id != exclude_person_id)

    result = await db.execute(query)
    rows = result.all()

    candidates: list[PersonMatchCandidate] = []
    for row in rows:
        person: Person = row[0]
        legacy_count: int = row.legacy_count

        # Name similarity score
        if dialect_name == "postgresql":
            name_score = float(row.name_sim)
        else:
            # Simple string matching score for SQLite
            person_name_lower = person.canonical_name.lower()
            name_lower = name.lower()
            if person_name_lower == name_lower:
                name_score = 1.0
            elif name_lower in person_name_lower:
                name_score = 0.7
            else:
                name_score = 0.5

        # Date scores
        birth_score = _date_proximity_score(birth_date, person.birth_date)
        death_score = _date_proximity_score(death_date, person.death_date)

        # Location overlap score
        location_score = 0.0
        if locations and person.locations:
            person_locs = {loc.lower() for loc in person.locations}
            input_locs = {loc.lower() for loc in locations}
            overlap = len(person_locs & input_locs)
            total = max(len(person_locs | input_locs), 1)
            location_score = overlap / total

        # Alias match bonus
        alias_score = 0.0
        if person.aliases:
            for alias in person.aliases:
                if name.lower() in alias.lower() or alias.lower() in name.lower():
                    alias_score = 1.0
                    break

        # Weighted confidence
        confidence = (
            name_score * NAME_WEIGHT
            + alias_score * ALIAS_WEIGHT
            + birth_score * BIRTH_DATE_WEIGHT
            + death_score * DEATH_DATE_WEIGHT
            + location_score * LOCATION_WEIGHT
        )

        # Build year range strings
        birth_year_range: str | None = None
        if person.birth_date:
            year = person.birth_date.year
            if person.birth_date_approximate:
                birth_year_range = f"{year - 2}-{year + 2}"
            else:
                birth_year_range = str(year)

        death_year_range: str | None = None
        if person.death_date:
            year = person.death_date.year
            if person.death_date_approximate:
                death_year_range = f"{year - 2}-{year + 2}"
            else:
                death_year_range = str(year)

        candidates.append(
            PersonMatchCandidate(
                person_id=person.id,
                canonical_name=person.canonical_name,
                birth_year_range=birth_year_range,
                death_year_range=death_year_range,
                legacy_count=legacy_count,
                confidence=round(min(confidence, 1.0), 3),
            )
        )

    candidates.sort(key=lambda c: c.confidence, reverse=True)
    return candidates[:limit]


async def search_persons(
    db: AsyncSession,
    user_id: UUID,
    query: str,
    legacy_id: UUID,
    limit: int = 10,
) -> list[PersonSearchResult]:
    """Search the person records the caller can see in one legacy, by name.

    The candidates are ``visible_people`` (story-told-by D5) that have a person
    record. Members below ``advocate`` get only the subject and members: the
    people without accounts are for those who add stories.
    """
    member_result = await db.execute(
        select(LegacyMember).where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.user_id == user_id,
            LegacyMember.role != "pending",
        )
    )
    member = member_result.scalar_one_or_none()
    if member is None:
        raise HTTPException(
            status_code=403,
            detail="Must be a member of the legacy to search persons",
        )

    kinds = (
        {"subject", "member", "person"}
        if ROLE_LEVELS.get(member.role, 0) >= ROLE_LEVELS["advocate"]
        else {"subject", "member"}
    )
    needle = query.casefold()
    results: list[PersonSearchResult] = []
    for person in await visible_people(db, user_id, legacy_id):
        if person.person_id is None or person.kind not in kinds:
            continue
        if needle not in person.name.casefold():
            continue
        results.append(
            PersonSearchResult(id=person.person_id, canonical_name=person.name)
        )
        if len(results) >= limit:
            break
    return results


tracer = trace.get_tracer("core-api.person")


async def rename_person(
    db: AsyncSession, user_id: UUID, person_id: UUID, name: str
) -> Person:
    """Rename a person record the caller created (story-told-by D6, (a)).

    Refused with 404 when the record is unknown or not the caller's (a record
    someone else made looks the same as one that does not exist), 403 for a
    legacy's subject or a record linked to an account (their name comes from
    the legacy or the account), and 409 while a story or photo of someone else
    uses the record. Notes ``person.updated`` in each legacy where a story
    names the person or a photo tags them, before the commit. Names are never
    logged.
    """
    with tracer.start_as_current_span("person.rename") as span:
        span.set_attribute("person_id", str(person_id))
        person = (
            await db.execute(
                select(Person).where(Person.id == person_id).with_for_update()
            )
        ).scalar_one_or_none()
        if person is None or person.created_by_user_id != user_id:
            span.set_attribute("outcome", "not_found")
            raise HTTPException(status_code=404, detail="Person not found")

        is_subject = (
            await db.execute(select(Legacy.id).where(Legacy.person_id == person_id))
        ).first() is not None
        if person.user_id is not None or is_subject:
            span.set_attribute("outcome", "not_renamable")
            raise HTTPException(
                status_code=403,
                detail="This person's name cannot be changed here",
            )

        others_story = (
            await db.execute(
                select(Story.id).where(
                    Story.teller_person_id == person_id, Story.author_id != user_id
                )
            )
        ).first() is not None
        others_photo = (
            await db.execute(
                select(MediaPerson.media_id)
                .join(Media, Media.id == MediaPerson.media_id)
                .where(MediaPerson.person_id == person_id, Media.owner_id != user_id)
            )
        ).first() is not None
        if others_story or others_photo:
            span.set_attribute("outcome", "in_use")
            raise HTTPException(
                status_code=409,
                detail="Other members' stories or photos use this person",
            )

        person.canonical_name = name
        legacy_ids = set(
            (
                await db.execute(
                    select(StoryLegacy.legacy_id)
                    .join(Story, Story.id == StoryLegacy.story_id)
                    .where(Story.teller_person_id == person_id)
                    .union(
                        select(MediaLegacy.legacy_id)
                        .join(MediaPerson, MediaPerson.media_id == MediaLegacy.media_id)
                        .where(MediaPerson.person_id == person_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        for legacy_id in sorted(legacy_ids, key=str):
            note_change(db, legacy_id, "person.updated", "person", ref_id=person_id)
        await db.commit()
        await db.refresh(person)
        span.set_attribute("legacy_count", len(legacy_ids))
        span.set_attribute("outcome", "renamed")
        logger.info(
            "person.renamed",
            extra={"user_id": str(user_id), "person_id": str(person_id)},
        )
        return person
