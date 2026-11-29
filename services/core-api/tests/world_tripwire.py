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

from app.models.associations import StoryLegacy
from app.models.story import Story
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
        session.info.pop(_TOUCHED, None)


def _story_legacy_rows(session: Session, story_id: UUID) -> Iterable[StoryLegacy]:
    """The session's StoryLegacy rows for a story (identity map, never the database)."""
    return (
        row
        for row in chain(session.identity_map.values(), session.new)
        if isinstance(row, StoryLegacy) and row.story_id == story_id
    )


def story_legacy_ids(story: Story) -> Iterable[UUID | None]:
    """Legacies a Story write affects; only what the change log carries counts.

    The snapshot holds a story's title, visibility, status and legacy
    associations, so only a change to those (or a delete) is tracked. A new
    story is covered by its new StoryLegacy rows, and content-only autosaves
    and bookkeeping columns (``updated_at``, ``pending_edit_since``) are not.
    """
    session = object_session(story)
    if session is None:
        return []
    state = inspect(story)
    if state.pending:
        return []
    if story not in session.deleted and not any(
        state.attrs[name].history.has_changes()
        for name in ("title", "visibility", "status")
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
    """Track Story (title, visibility, status, delete) and StoryLegacy rows."""
    tripwire.track(Story, story_legacy_ids)
    tripwire.track(StoryLegacy, story_legacy_link)
