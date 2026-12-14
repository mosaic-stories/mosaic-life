"""Tests for the house gap rules (pure functions over a WorldView)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from app.schemas.world import (
    WorldAttachment,
    WorldClaim,
    WorldClaimSource,
    WorldEvidence,
    WorldLegacy,
    WorldMedia,
    WorldNode,
    WorldStory,
    WorldView,
    WorldViewer,
)
from app.services.questions import rules

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

Attrs = dict[UUID, dict[str, Any]]


def story(title: str = "A story") -> WorldStory:
    return WorldStory(
        id=uuid4(),
        title=title,
        author_id=uuid4(),
        visibility="private",
        status="published",
        created_at=T0,
    )


def node(
    node_type: str, name: str, *, created: datetime = T0, node_id: UUID | None = None
) -> WorldNode:
    return WorldNode(
        id=node_id or uuid4(),
        type=node_type,  # type: ignore[arg-type]
        name=name,
        created_at=created,
    )


def identity(n: WorldNode, stories: list[WorldStory], at: datetime = T0) -> WorldClaim:
    return WorldClaim(
        id=uuid4(),
        subject_node_id=n.id,
        predicate="is_a",
        status="proposed",
        source=WorldClaimSource(kind="extraction", asserted_at=at),
        evidence=[WorldEvidence(story_id=s.id, role="references") for s in stories],
    )


def make_view(
    nodes: list[WorldNode],
    claims: list[WorldClaim],
    stories: list[WorldStory],
) -> WorldView:
    return WorldView(
        legacy=WorldLegacy(id=uuid4(), name="Rose"),
        viewer=WorldViewer(role="advocate", can_review=True),
        nodes=nodes,
        claims=claims,
        stories=stories,
        media=[],
        people=[],
        users=[],
    )


def residence_view(
    story_count: int, place_type: str = "residence"
) -> tuple[WorldView, Attrs, WorldNode]:
    stories = [story() for _ in range(story_count)]
    place = node("place", "Maple House")
    view = make_view([place], [identity(place, stories)], stories)
    return view, {place.id: {"place_type": place_type}}, place


class TestNoHome:
    def test_fires_without_any_place(self) -> None:
        view = make_view([], [], [])
        assert rules.no_home(view, {}) == [rules.GapCandidate(rule="no_home")]

    def test_fires_when_places_are_not_residences(self) -> None:
        view, attrs, _ = residence_view(1, place_type="workplace")
        assert [c.rule for c in rules.no_home(view, attrs)] == ["no_home"]

    def test_fires_when_place_has_no_attrs(self) -> None:
        view, _, _ = residence_view(1)
        assert [c.rule for c in rules.no_home(view, {})] == ["no_home"]

    def test_does_not_fire_with_a_residence(self) -> None:
        view, attrs, _ = residence_view(1)
        assert rules.no_home(view, attrs) == []


class TestHomeThin:
    def test_fires_for_a_residence_with_one_story(self) -> None:
        view, attrs, place = residence_view(1)
        [cand] = rules.home_thin(view, attrs)
        assert (cand.rule, cand.node_id, cand.entity) == (
            "home_thin",
            place.id,
            "Maple House",
        )
        assert cand.gathered_at == T0

    def test_does_not_fire_with_two_stories(self) -> None:
        view, attrs, _ = residence_view(2)
        assert rules.home_thin(view, attrs) == []

    def test_does_not_fire_for_non_residence(self) -> None:
        view, attrs, _ = residence_view(1, place_type="school")
        assert rules.home_thin(view, attrs) == []

    def test_stories_across_claims_count_once_each(self) -> None:
        s1, s2 = story(), story()
        place = node("place", "Maple House")
        view = make_view(
            [place], [identity(place, [s1]), identity(place, [s1, s2])], [s1, s2]
        )
        assert rules.home_thin(view, {place.id: {"place_type": "residence"}}) == []

    def test_evidence_outside_the_views_stories_is_not_counted(self) -> None:
        s1, hidden = story(), story()
        place = node("place", "Maple House")
        view = make_view([place], [identity(place, [s1, hidden])], [s1])
        assert len(rules.home_thin(view, {place.id: {"place_type": "residence"}})) == 1

    def test_gathered_at_uses_the_newest_identity_claim(self) -> None:
        s1 = story()
        place = node("place", "Maple House")
        later = T0 + timedelta(days=3)
        view = make_view(
            [place], [identity(place, [s1], T0), identity(place, [s1], later)], [s1]
        )
        [cand] = rules.home_thin(view, {place.id: {"place_type": "residence"}})
        assert cand.gathered_at == later


class TestObjectUntold:
    def _view(self, story_count: int) -> tuple[WorldView, WorldNode]:
        stories = [story() for _ in range(story_count)]
        thing = node("object", "Rose's quilt")
        return make_view([thing], [identity(thing, stories)], stories), thing

    def test_fires_for_one_story_and_no_description(self) -> None:
        view, thing = self._view(1)
        [cand] = rules.object_untold(view, {})
        assert (cand.rule, cand.node_id, cand.entity) == (
            "object_untold",
            thing.id,
            "Rose's quilt",
        )

    def test_blank_description_still_fires(self) -> None:
        view, thing = self._view(1)
        assert len(rules.object_untold(view, {thing.id: {"description": "  "}})) == 1

    def test_does_not_fire_with_a_description(self) -> None:
        view, thing = self._view(1)
        attrs = {thing.id: {"description": "Hand-stitched in 1962"}}
        assert rules.object_untold(view, attrs) == []

    def test_does_not_fire_with_two_stories(self) -> None:
        view, _ = self._view(2)
        assert rules.object_untold(view, {}) == []


class TestNoObjects:
    def test_fires_without_objects(self) -> None:
        view, _, _ = residence_view(1)
        assert rules.no_objects(view, {}) == [rules.GapCandidate(rule="no_objects")]

    def test_does_not_fire_with_an_object(self) -> None:
        thing = node("object", "Rose's quilt")
        s = story()
        view = make_view([thing], [identity(thing, [s])], [s])
        assert rules.no_objects(view, {}) == []


def test_gap_candidates_lists_rules_in_priority_order() -> None:
    s = story()
    place = node("place", "Maple House")
    thing = node("object", "Clock")
    view = make_view([place, thing], [identity(place, [s]), identity(thing, [s])], [s])
    attrs: Attrs = {place.id: {"place_type": "residence"}}
    assert [c.rule for c in rules.gap_candidates(view, attrs)] == [
        "home_thin",
        "object_untold",
    ]
    empty = make_view([], [], [])
    assert [c.rule for c in rules.gap_candidates(empty, {})] == [
        "no_home",
        "no_objects",
    ]


def photo(
    *,
    in_gallery: bool = True,
    content_type: str = "image/jpeg",
    preparing: bool = False,
    created: datetime = T0,
) -> WorldMedia:
    media_id = uuid4()
    return WorldMedia(
        id=media_id,
        owner_id=uuid4(),
        content_type=content_type,
        filename="photo.jpg",
        size_bytes=1,
        in_gallery=in_gallery,
        content_path=f"/media/{media_id}",
        preparing=preparing,
        created_at=created,
    )


def media_view(media: list[WorldMedia], stories: list[WorldStory]) -> WorldView:
    return make_view([], [], stories).model_copy(update={"media": media})


def carrying(*items: WorldMedia) -> WorldStory:
    return story().model_copy(
        update={
            "attachments": [
                WorldAttachment(media_id=m.id, role="illustration", position=i)
                for i, m in enumerate(items)
            ]
        }
    )


class TestPhotoUntold:
    def test_fires_for_a_gallery_image_no_story_carries(self) -> None:
        p = photo(created=T0 + timedelta(days=2))
        [cand] = rules.photo_untold(media_view([p], []), {})
        assert (cand.rule, cand.media_id, cand.node_id, cand.entity) == (
            "photo_untold",
            p.id,
            None,
            None,
        )
        assert cand.gathered_at == p.created_at
        assert cand.subject == p.id

    def test_does_not_fire_once_a_story_in_the_view_carries_it(self) -> None:
        told, untold = photo(), photo()
        view = media_view([told, untold], [carrying(told)])
        assert [c.media_id for c in rules.photo_untold(view, {})] == [untold.id]

    def test_skips_preparing_non_gallery_and_non_images(self) -> None:
        view = media_view(
            [
                photo(preparing=True),
                photo(in_gallery=False),
                photo(content_type="audio/webm"),
                photo(content_type="application/pdf"),
            ],
            [],
        )
        assert rules.photo_untold(view, {}) == []

    def test_listed_between_object_untold_and_no_objects(self) -> None:
        p = photo()
        view = media_view([p], [])
        assert [c.rule for c in rules.gap_candidates(view, {})] == [
            "no_home",
            "photo_untold",
            "no_objects",
        ]
