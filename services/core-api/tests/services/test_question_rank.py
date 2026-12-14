"""Tests for question keys, ordering, lens filtering and paging."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.services.questions.catalog import RULE_NAMES, get_catalog
from app.services.questions.ids import gap_key, question_key, starter_key
from app.services.questions.rank import (
    ANSWER_WITH,
    RULE_ANSWERS,
    order_questions,
    rank_questions,
)
from app.services.questions.rules import GapCandidate

LEGACY = UUID("11111111-1111-1111-1111-111111111111")
USER_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
USER_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
DAY = date(2026, 12, 5)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def common(**over: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "legacy_id": LEGACY,
        "legacy_name": "Rose",
        "user_id": USER_A,
        "on": DAY,
        "candidates": [],
    }
    args.update(over)
    return args


class TestKeys:
    def test_shape_and_determinism(self) -> None:
        node = uuid4()
        key = gap_key(LEGACY, "home_thin", node)
        assert key == gap_key(LEGACY, "home_thin", node)
        assert key.startswith("q_") and len(key) == 22
        assert key[2:] == key[2:].lower() and "=" not in key

    def test_does_not_contain_node_id(self) -> None:
        node = uuid4()
        key = gap_key(LEGACY, "home_thin", node)
        assert str(node) not in key and node.hex not in key

    def test_varies_with_every_input(self) -> None:
        node = uuid4()
        base = gap_key(LEGACY, "home_thin", node)
        assert base != gap_key(uuid4(), "home_thin", node)
        assert base != gap_key(LEGACY, "object_untold", node)
        assert base != gap_key(LEGACY, "home_thin", uuid4())
        assert gap_key(LEGACY, "no_home", None) != gap_key(LEGACY, "no_objects", None)
        assert question_key(LEGACY, lens=None, rule="r") != question_key(
            LEGACY, lens="house", rule="r"
        )

    def test_stable_across_members_and_requested_lens(self) -> None:
        cand = [GapCandidate("no_home")]
        a = order_questions(**common(user_id=USER_A, candidates=cand))
        b = order_questions(**common(user_id=USER_B, candidates=cand))
        assert {q.id for q in a if q.kind == "gap"} == {
            q.id for q in b if q.kind == "gap"
        }
        # Starter keys do not depend on the member or the requested lens.
        house_a = order_questions(
            **common(user_id=USER_A, candidates=cand, lens="house")
        )
        all_ids = {q.id for q in a}
        assert {q.id for q in house_a} <= all_ids
        assert {q.id for q in a if q.kind == "starter"} == {
            q.id for q in b if q.kind == "starter"
        }

    def test_starter_ids_unique_and_fit_column(self) -> None:
        catalog = get_catalog()
        keys = [starter_key(LEGACY, s.id, s.lens) for s in catalog.starters]
        assert len(set(keys)) == len(keys)
        assert all(len(k) <= 32 for k in keys)


class TestOrder:
    def _candidates(self) -> list[GapCandidate]:
        n1, n2, n3 = uuid4(), uuid4(), uuid4()
        return [
            GapCandidate("no_objects"),
            GapCandidate("object_untold", n1, "Clock", T0),
            GapCandidate("home_thin", n2, "Oak Street", T0),
            GapCandidate("home_thin", n3, "Maple House", T0 + timedelta(days=1)),
            GapCandidate("no_home"),
        ]

    def test_gaps_before_starters_in_rule_priority(self) -> None:
        questions = order_questions(**common(candidates=self._candidates()))
        kinds = [q.kind for q in questions]
        assert kinds == ["gap"] * 5 + ["starter"] * (len(questions) - 5)
        assert [q.gap.rule for q in questions[:5] if q.gap] == [
            "no_home",
            "home_thin",
            "home_thin",
            "object_untold",
            "no_objects",
        ]
        assert [r for r in RULE_NAMES] == [
            "no_home",
            "home_thin",
            "object_untold",
            "photo_untold",
            "no_objects",
        ]

    def test_photos_after_objects_newest_first_then_id(self) -> None:
        today, last_month = uuid4(), uuid4()
        low, high = sorted([uuid4(), uuid4()], key=str)
        cands = [
            GapCandidate("no_objects"),
            GapCandidate("photo_untold", gathered_at=T0, media_id=last_month),
            GapCandidate("photo_untold", gathered_at=T0, media_id=high),
            GapCandidate(
                "photo_untold", gathered_at=T0 + timedelta(days=30), media_id=today
            ),
            GapCandidate("photo_untold", gathered_at=T0, media_id=low),
            GapCandidate("object_untold", uuid4(), "Clock", T0 - timedelta(days=9)),
        ]
        gaps = [q.gap for q in order_questions(**common(candidates=cands)) if q.gap]
        assert [g.rule for g in gaps] == [
            "object_untold",
            "photo_untold",
            "photo_untold",
            "photo_untold",
            "photo_untold",
            "no_objects",
        ]
        assert [g.media_id for g in gaps[1:5]] == [
            today,
            *sorted([last_month, high, low], key=str),
        ]

    def test_newest_entity_first_then_name_then_id(self) -> None:
        a, b, c = (uuid4() for _ in range(3))
        cands = [
            GapCandidate("home_thin", a, "Zed Place", T0),
            GapCandidate("home_thin", b, "Alpha Place", T0),
            GapCandidate("home_thin", c, "Newest", T0 + timedelta(hours=1)),
        ]
        ids = [
            q.gap.node_id for q in order_questions(**common(candidates=cands)) if q.gap
        ]
        assert ids == [c, b, a]

        low, high = sorted([uuid4(), uuid4()], key=str)
        tied = [
            GapCandidate("home_thin", high, "Same", T0),
            GapCandidate("home_thin", low, "Same", T0),
        ]
        ids = [
            q.gap.node_id for q in order_questions(**common(candidates=tied)) if q.gap
        ]
        assert ids == [low, high]

    def test_starter_order_differs_by_date_and_member(self) -> None:
        def order(user: UUID, day: date) -> list[str]:
            return [q.id for q in order_questions(**common(user_id=user, on=day))]

        today = order(USER_A, DAY)
        assert today == order(USER_A, DAY)
        assert today != order(USER_A, DAY + timedelta(days=1))
        assert today != order(USER_B, DAY)
        assert sorted(today) == sorted(order(USER_A, DAY + timedelta(days=1)))

    def test_gap_question_content(self) -> None:
        node = uuid4()
        [q, *_] = order_questions(
            **common(candidates=[GapCandidate("home_thin", node, "Maple House", T0)])
        )
        entry = get_catalog().rule("home_thin")
        assert q.kind == "gap" and q.lens == "house"
        assert q.gap is not None
        assert (q.gap.rule, q.gap.node_id, q.gap.reason) == (
            "home_thin",
            node,
            entry.reason,
        )
        assert "Maple House" in q.text or "{" not in q.text
        assert q.answer_with == ("story", "conversation", "recording")
        assert str(node) not in q.text and str(node) not in q.id

    def test_photo_question_content_and_answer_types(self) -> None:
        media = uuid4()
        cands = [
            GapCandidate("photo_untold", gathered_at=T0, media_id=media),
            GapCandidate("no_home"),
        ]
        questions = order_questions(**common(candidates=cands))
        photo = next(q for q in questions if q.gap and q.gap.rule == "photo_untold")
        entry = get_catalog().rule("photo_untold")
        assert photo.gap is not None
        assert (photo.gap.node_id, photo.gap.media_id, photo.gap.reason) == (
            None,
            media,
            entry.reason,
        )
        assert photo.text in entry.phrasings
        assert photo.answer_with == ("story", "recording")
        assert photo.id == gap_key(LEGACY, "photo_untold", media)
        assert str(media) not in photo.id and media.hex not in photo.id
        # Every other rule and every starter keeps all three answer types.
        assert RULE_ANSWERS.keys() == {"photo_untold"}
        for q in questions:
            if q is not photo:
                assert q.answer_with == ANSWER_WITH
                assert q.gap is None or q.gap.media_id is None

    def test_photo_key_is_the_same_for_every_member(self) -> None:
        cand = [GapCandidate("photo_untold", gathered_at=T0, media_id=uuid4())]
        a = order_questions(**common(user_id=USER_A, candidates=cand))[0]
        b = order_questions(**common(user_id=USER_B, candidates=cand))[0]
        assert a.id == b.id and a.text == b.text

    def test_phrasing_is_deterministic_per_entity_and_varies(self) -> None:
        phrasings = {
            order_questions(
                **common(candidates=[GapCandidate("home_thin", uuid4(), "X", T0)])
            )[0].text
            for _ in range(40)
        }
        assert len(phrasings) > 1  # different entities pick different phrasings
        node = uuid4()
        cand = [GapCandidate("home_thin", node, "X", T0)]
        first = order_questions(**common(candidates=cand))[0].text
        assert first == order_questions(**common(candidates=cand))[0].text

    def test_hidden_keys_are_removed(self) -> None:
        full = order_questions(**common(candidates=[GapCandidate("no_home")]))
        hidden = {full[0].id, full[3].id}
        rest = order_questions(
            **common(candidates=[GapCandidate("no_home")], hidden=hidden)
        )
        assert [q.id for q in rest] == [q.id for q in full if q.id not in hidden]


class TestLens:
    def test_house_lens_excludes_lensless_starters(self) -> None:
        catalog = get_catalog()
        lensless = [s for s in catalog.starters if s.lens is None]
        assert lensless, "catalog should keep some lensless starters"
        questions = order_questions(**common(lens="house"))
        assert all(q.lens == "house" for q in questions)
        assert len(questions) == sum(1 for s in catalog.starters if s.lens == "house")

    def test_no_lens_returns_every_starter_and_gaps(self) -> None:
        catalog = get_catalog()
        questions = order_questions(**common(candidates=[GapCandidate("no_home")]))
        assert len(questions) == 1 + len(catalog.starters)
        assert any(q.kind == "starter" and q.lens is None for q in questions)

    def test_house_lens_keeps_gap_questions(self) -> None:
        questions = order_questions(
            **common(candidates=[GapCandidate("no_home")], lens="house")
        )
        assert questions[0].kind == "gap"

    def test_unknown_lens_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            order_questions(**common(lens="garden"))


class TestPaging:
    def test_limit_and_has_more(self) -> None:
        total = len(order_questions(**common()))
        page = rank_questions(**common(), limit=3)
        assert len(page.questions) == 3 and page.has_more is True
        assert [q.id for q in page.questions] == [
            q.id for q in order_questions(**common())[:3]
        ]
        assert rank_questions(**common(), limit=total).has_more is False
        assert rank_questions(**common(), limit=total + 5).has_more is False
        assert rank_questions(**common(), limit=total - 1).has_more is True

    def test_has_more_is_a_boolean_with_no_counts(self) -> None:
        page = rank_questions(**common(), limit=1)
        assert set(vars(page)) == {"questions", "has_more"}

    def test_hidden_applies_before_limit(self) -> None:
        first = order_questions(**common())[0]
        page = rank_questions(**common(hidden={first.id}), limit=1)
        assert page.questions[0].id != first.id
