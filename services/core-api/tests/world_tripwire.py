"""Test tripwire for the world change log (design D2).

A session listener that fails a test when a commit touches a tracked model
without a noted change for the legacy it belongs to. Opt in per test module or
test with the ``world_tripwire`` fixture::

    def test_x(world_tripwire):
        world_tripwire.track(KgNode)  # legacy id read from ``legacy_id``
        world_tripwire.track(Story, lambda s: legacy_ids_of(s))

Bulk statements (``update()``, ``delete()``) never reach the ORM events, so
the paths that use them need direct tests.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from itertools import chain
from typing import Any
from uuid import UUID

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, object_session

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.services.world_changes import noted_changes

LegacyResolver = Callable[[Any], Iterable[UUID | None]]

_TOUCHED = "world_tripwire.touched"


class WorldChangeNotNoted(AssertionError):
    """A commit touched a tracked model without noting a change."""


def legacy_attr(name: str = "legacy_id") -> LegacyResolver:
    """Resolver that reads the legacy id from an attribute of the instance."""

    def resolve(instance: Any) -> Iterable[UUID | None]:
        return [getattr(instance, name)]

    return resolve


class WorldTripwire:
    def __init__(self) -> None:
        self._tracked: dict[type, LegacyResolver] = {}
        self.violations: list[str] = []
        # While False, writes are not collected: fixtures and test setup seed
        # rows directly, and only the code under test must note its changes.
        self.armed = True
        self._listeners: tuple[tuple[str, Any, dict[str, Any]], ...] = (
            ("before_flush", self._before_flush, {}),
            ("before_commit", self._before_commit, {"insert": True}),
            ("after_commit", self._clear, {}),
            ("after_rollback", self._clear, {}),
        )

    def track(self, model: type, legacy_ids: LegacyResolver | None = None) -> None:
        """Watch *model*; ``legacy_ids`` maps an instance to its legacy ids.

        The default reads ``instance.legacy_id``. A resolver may return None
        for an instance that belongs to no legacy, which is then ignored.
        """
        self._tracked[model] = legacy_ids or legacy_attr()

    def install(self) -> None:
        for name, fn, kwargs in self._listeners:
            event.listen(Session, name, fn, **kwargs)

    def uninstall(self) -> None:
        for name, fn, _ in self._listeners:
            if event.contains(Session, name, fn):
                event.remove(Session, name, fn)

    @contextmanager
    def paused(self) -> Iterator[None]:
        """Seed rows directly inside the block without tripping the wire."""
        previous, self.armed = self.armed, False
        try:
            yield
        finally:
            self.armed = previous

    def _resolve(self, instance: Any) -> Iterable[UUID | None]:
        for model, resolver in self._tracked.items():
            if isinstance(instance, model):
                return resolver(instance)
        return ()

    def _before_flush(self, session: Session, _ctx: Any, _instances: Any) -> None:
        if not self.armed:
            return
        touched: dict[UUID, set[str]] = session.info.setdefault(_TOUCHED, {})
        changed = [*session.new, *session.deleted]
        changed += [
            i
            for i in session.dirty
            if session.is_modified(i, include_collections=False)
        ]
        for instance in changed:
            for legacy_id in self._resolve(instance):
                if legacy_id is not None:
                    touched.setdefault(legacy_id, set()).add(type(instance).__name__)

    def _before_commit(self, session: Session) -> None:
        if session.in_nested_transaction():
            # Releasing a SAVEPOINT (``begin_nested``) fires the commit events
            # too, but it is not the commit: the enclosing transaction may
            # still note its changes before it commits.
            return
        session.flush()  # collects anything still pending
        touched: dict[UUID, set[str]] = session.info.get(_TOUCHED, {})
        noted = {c.legacy_id for c in noted_changes(session)}
        for legacy_id, models in touched.items():
            if legacy_id not in noted:
                message = (
                    f"commit touched {sorted(models)} in legacy {legacy_id} "
                    "without note_change() for that legacy"
                )
                self.violations.append(message)
                raise WorldChangeNotNoted(message)

    def _clear(self, session: Session) -> None:
        if session.in_nested_transaction():
            # A SAVEPOINT ended; the enclosing transaction's writes stay tracked.
            return
        session.info.pop(_TOUCHED, None)


def _story_legacy_rows(session: Session, story_id: UUID) -> Iterable[StoryLegacy]:
    """The session's StoryLegacy rows for a story (identity map, never the database)."""
    return (
        row
        for row in chain(session.identity_map.values(), session.new)
        if isinstance(row, StoryLegacy) and row.story_id == story_id
    )


# The Story columns WorldStory carries (story-told-by D9 adds the teller).
STORY_WORLD_FIELDS = ("title", "visibility", "status", "teller_person_id")


def story_legacy_ids(story: Story) -> Iterable[UUID | None]:
    """Legacies a Story write affects; only what the change log carries counts.

    The snapshot holds a story's title, visibility, status, teller and legacy
    associations, so only a change to those (or a delete) is tracked. A new
    story is covered by its new StoryLegacy rows, and content-only autosaves
    and bookkeeping columns (``updated_at``, ``pending_edit_since``, the teller
    confirmation) are not.
    """
    session = object_session(story)
    if session is None:
        return []
    state = inspect(story)
    if state.pending:
        return []
    if story not in session.deleted and not any(
        state.attrs[name].history.has_changes() for name in STORY_WORLD_FIELDS
    ):
        return []
    return [row.legacy_id for row in _story_legacy_rows(session, story.id)]


def story_legacy_link(link: StoryLegacy) -> Iterable[UUID | None]:
    """A StoryLegacy row counts when added or removed; role and position do not."""
    session = object_session(link)
    if session is None:
        return []
    if inspect(link).pending or link in session.deleted:
        return [link.legacy_id]
    return []


def track_story_models(tripwire: WorldTripwire) -> None:
    """Track Story (title, visibility, status, teller, delete) and StoryLegacy rows."""
    tripwire.track(Story, story_legacy_ids)
    tripwire.track(StoryLegacy, story_legacy_link)


# The fields WorldMedia carries (story-attachments D6). The rest of a Media row
# (storage path, favorite count, AI text, upload origin) is not in the snapshot.
WORLD_MEDIA_FIELDS = (
    "owner_id",
    "content_type",
    "filename",
    "size_bytes",
    "caption",
    "date_taken",
    "location",
    "era",
    "confirmed_at",
)


def _session_rows(session: Session) -> Iterable[Any]:
    """Every row the session holds (identity map and pending, never the database)."""
    return chain(session.identity_map.values(), session.new)


def _media_in_session(session: Session, media_id: UUID) -> Media | None:
    return next(
        (
            row
            for row in _session_rows(session)
            if isinstance(row, Media) and row.id == media_id
        ),
        None,
    )


def media_world_legacy_ids(session: Session, media_id: UUID) -> list[UUID]:
    """Legacies whose view carries a media item: its gallery legacies plus the
    legacies of the stories it is attached to, from rows the session holds."""
    rows = list(_session_rows(session))
    legacy_ids = [
        row.legacy_id
        for row in rows
        if isinstance(row, MediaLegacy) and row.media_id == media_id
    ]
    story_ids = {
        row.story_id
        for row in rows
        if isinstance(row, StoryAttachment) and row.media_id == media_id
    }
    legacy_ids += [
        row.legacy_id
        for row in rows
        if isinstance(row, StoryLegacy) and row.story_id in story_ids
    ]
    return legacy_ids


# A media row is visible to anyone but its owner only once both are set: an
# upload is confirmed, and an image is prepared by ``photo.details``
# (photo-intake D4; everything else is prepared at confirmation).
VISIBILITY_FIELDS = ("confirmed_at", "prepared_at")


def _hidden(media: Media) -> bool:
    """True when the row is visible to nobody but its owner, without loading.

    A row that was never given a visibility field holds no value for it, which
    reads as unset. An expired attribute is unknown, which reads as set: a
    listener must not lazy-load, and the stricter answer is safer.
    """
    state = inspect(media)
    return any(
        name not in state.expired_attributes and state.dict.get(name) is None
        for name in VISIBILITY_FIELDS
    )


def _was_hidden(media: Media) -> bool:
    """``_hidden`` as of the row's last flush (a new row was hidden).

    A changed field whose old value was never loaded is unknown, which reads as
    set, the stricter answer.
    """
    state = inspect(media)
    if state.pending:
        return True
    for name in VISIBILITY_FIELDS:
        history = state.attrs[name].history
        if history.has_changes():
            if history.deleted and history.deleted[0] is None:
                return True
        elif name not in state.expired_attributes and state.dict.get(name) is None:
            return True
    return False


def media_legacy_ids(media: Media) -> Iterable[UUID | None]:
    """Legacies a Media write affects; only what the change log carries counts.

    A change to a field ``WorldMedia`` carries, a change in who can see the
    row, or a delete, is tracked. A row visible to nobody but its owner, before
    and after the write (unconfirmed, or an image not yet prepared), is not.
    Bookkeeping columns (favorite count, AI text, suggestions) are not.
    """
    session = object_session(media)
    if session is None:
        return []
    state = inspect(media)
    if _was_hidden(media) and _hidden(media):
        return []
    if media not in session.deleted and not (
        state.pending
        or any(
            state.attrs[name].history.has_changes()
            for name in (*WORLD_MEDIA_FIELDS, *VISIBILITY_FIELDS)
        )
    ):
        return []
    return media_world_legacy_ids(session, media.id)


def media_legacy_link(link: MediaLegacy) -> Iterable[UUID | None]:
    """A MediaLegacy row counts when added or removed, once its media is visible.

    Role and position do not count. A gallery association made while the upload
    is still unconfirmed, or the image not yet prepared, shares nothing yet;
    confirmation or preparation notes it.
    """
    session = object_session(link)
    if session is None:
        return []
    if not (inspect(link).pending or link in session.deleted):
        return []
    media = _media_in_session(session, link.media_id)
    if media is not None and _hidden(media):
        return []
    return [link.legacy_id]


def story_attachment_legacy_ids(attachment: StoryAttachment) -> Iterable[UUID | None]:
    """A StoryAttachment counts when added or removed, in the story's legacies."""
    session = object_session(attachment)
    if session is None:
        return []
    if not (inspect(attachment).pending or attachment in session.deleted):
        return []
    return [row.legacy_id for row in _story_legacy_rows(session, attachment.story_id)]


def track_media_models(tripwire: WorldTripwire) -> None:
    """Track Media (WorldMedia fields, delete), MediaLegacy and StoryAttachment."""
    tripwire.track(Media, media_legacy_ids)
    tripwire.track(MediaLegacy, media_legacy_link)
    tripwire.track(StoryAttachment, story_attachment_legacy_ids)
