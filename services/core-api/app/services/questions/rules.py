"""House-lens gap rules over one member's world view.

Each rule is a pure function of the caller's ``WorldView`` plus the ``attrs`` of
the view's place and object nodes (``WorldNode`` carries none). Because a view
holds only what the caller may see (readable stories, claims in the default
status scope), a rule can never fire on, or name, anything the caller cannot
see. Evidence in a view is already limited to readable stories; the counts
below additionally intersect with the view's own story list as a safeguard.

The rules (design "Rules (house lens)"):

* ``no_home``: no visible place has ``place_type = residence``.
* ``home_thin``: a visible residence is evidenced by exactly one readable story.
* ``object_untold``: a visible object is evidenced by one readable story and has
  no ``description``.
* ``photo_untold`` (photo-intake D8): a prepared image in the legacy's gallery
  that the caller can see and that no story in the caller's view carries. Both
  ``view.media`` and each story's ``attachments`` are already limited to what
  the caller may read, so an attachment the caller cannot see neither removes
  nor changes the question. It fires whoever uploaded the photo.
* ``no_objects``: no visible object nodes.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from ...schemas.world import WorldNode, WorldView
from ..knowledge import IDENTITY_PREDICATE

RESIDENCE_PLACE_TYPE = "residence"
IMAGE_CONTENT_PREFIX = "image/"


@dataclass(frozen=True)
class GapCandidate:
    """A gap the caller's view shows, before ranking and wording.

    ``node_id`` and ``entity`` are set only for rules that name an entity, and
    ``media_id`` only for ``photo_untold``. ``gathered_at`` orders candidates
    within a rule (newest first): for an entity it is when its identity claim
    was gathered, falling back to the node's creation time; for a photo it is
    when the photo was added.
    """

    rule: str
    node_id: UUID | None = None
    entity: str | None = None
    gathered_at: datetime | None = None
    media_id: UUID | None = None

    @property
    def subject(self) -> UUID | None:
        """What the gap concerns, for its key: the node, else the photo."""
        return self.node_id if self.node_id is not None else self.media_id


def _stories_by_node(view: WorldView) -> dict[UUID, set[UUID]]:
    """Distinct readable stories evidencing visible claims that name each node."""
    readable = {s.id for s in view.stories}
    by_node: dict[UUID, set[UUID]] = defaultdict(set)
    for claim in view.claims:
        stories = {e.story_id for e in claim.evidence} & readable
        by_node[claim.subject_node_id] |= stories
        if claim.object_node_id is not None:
            by_node[claim.object_node_id] |= stories
    return by_node


def _gathered_at(view: WorldView, node: WorldNode) -> datetime:
    gathered = [
        c.source.asserted_at
        for c in view.claims
        if c.subject_node_id == node.id and c.predicate == IDENTITY_PREDICATE
    ]
    return max(gathered) if gathered else node.created_at


def _nodes_of(view: WorldView, node_type: str) -> list[WorldNode]:
    return [n for n in view.nodes if n.type == node_type]


def _is_residence(node: WorldNode, attrs: Mapping[UUID, Mapping[str, Any]]) -> bool:
    place_type = attrs.get(node.id, {}).get("place_type")
    return isinstance(place_type, str) and (
        place_type.strip().lower() == RESIDENCE_PLACE_TYPE
    )


def _has_description(node: WorldNode, attrs: Mapping[UUID, Mapping[str, Any]]) -> bool:
    description = attrs.get(node.id, {}).get("description")
    return isinstance(description, str) and bool(description.strip())


def no_home(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """One candidate when no visible place is a residence."""
    if any(_is_residence(n, attrs) for n in _nodes_of(view, "place")):
        return []
    return [GapCandidate(rule="no_home")]


def home_thin(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """A candidate per visible residence evidenced by exactly one readable story."""
    stories = _stories_by_node(view)
    return [
        GapCandidate("home_thin", n.id, n.name, _gathered_at(view, n))
        for n in _nodes_of(view, "place")
        if _is_residence(n, attrs) and len(stories.get(n.id, ())) == 1
    ]


def object_untold(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """A candidate per visible object with one readable story and no description."""
    stories = _stories_by_node(view)
    return [
        GapCandidate("object_untold", n.id, n.name, _gathered_at(view, n))
        for n in _nodes_of(view, "object")
        if len(stories.get(n.id, ())) == 1 and not _has_description(n, attrs)
    ]


def photo_untold(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """A candidate per prepared gallery image that no story in the view carries."""
    told = {a.media_id for s in view.stories for a in s.attachments}
    return [
        GapCandidate("photo_untold", gathered_at=m.created_at, media_id=m.id)
        for m in view.media
        if m.in_gallery
        and m.content_type.lower().startswith(IMAGE_CONTENT_PREFIX)
        and not m.preparing
        and m.id not in told
    ]


def no_objects(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """One candidate when the view shows no object nodes."""
    if _nodes_of(view, "object"):
        return []
    return [GapCandidate(rule="no_objects")]


def gap_candidates(
    view: WorldView, attrs: Mapping[UUID, Mapping[str, Any]]
) -> list[GapCandidate]:
    """Candidates from every house rule, in rule-priority order (unranked within)."""
    return [
        *no_home(view, attrs),
        *home_thin(view, attrs),
        *object_untold(view, attrs),
        *photo_untold(view, attrs),
        *no_objects(view, attrs),
    ]
