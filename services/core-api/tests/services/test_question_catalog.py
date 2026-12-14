"""Tests for the question catalog loader."""

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from app.services.questions.catalog import (
    ENTITY_RULES,
    RULE_NAMES,
    CatalogError,
    get_catalog,
    load_catalog_file,
    parse_catalog,
    render_text,
)


def _valid() -> dict[str, Any]:
    return {
        "rules": {
            name: {
                "phrasings": [
                    "Tell us about {entity}." if name in ENTITY_RULES else "Hi {name}?"
                ],
                "reason": "A written reason",
            }
            for name in RULE_NAMES
        },
        "starters": [
            {"id": "a_001", "text": "About {name}?", "lens": "house"},
            {"id": "b_001", "text": "More about {name}?", "category": "x"},
        ],
    }


def test_valid_minimal_parses() -> None:
    cat = parse_catalog(_valid())
    assert tuple(cat.rules) == RULE_NAMES
    assert [s.id for s in cat.starters] == ["a_001", "b_001"]
    assert cat.starters[0].lens == "house"
    assert cat.starters[1].lens is None
    assert cat.starters[1].category == "x"


def test_shipped_catalog_loads_cleanly() -> None:
    get_catalog.cache_clear()
    cat = get_catalog()
    assert get_catalog() is cat  # cached
    for name in RULE_NAMES:
        rule = cat.rule(name)
        assert 1 <= len(rule.phrasings) <= 3
        assert rule.reason
    ids = [s.id for s in cat.starters]
    assert len(ids) == len(set(ids))
    for s in cat.starters:
        if s.id.startswith(("meals_", "house_")):
            assert s.lens == "house"
        else:
            assert s.lens is None
    new_house = [s for s in cat.starters if s.id.startswith("house_")]
    assert len(new_house) >= 6


def test_shipped_text_renders() -> None:
    cat = get_catalog()
    for name in RULE_NAMES:
        for p in cat.rule(name).phrasings:
            out = render_text(p, "Ada", "the lake house")
            assert "{" not in out and "}" not in out
    for s in cat.starters:
        assert "Ada" in render_text(s.text, "Ada")


def test_not_a_mapping() -> None:
    with pytest.raises(CatalogError, match="mapping"):
        parse_catalog([])


def test_duplicate_starter_id() -> None:
    raw = _valid()
    raw["starters"].append({"id": "a_001", "text": "Again {name}?"})
    with pytest.raises(CatalogError, match="duplicate id"):
        parse_catalog(raw)


def test_unknown_rule_name() -> None:
    raw = _valid()
    raw["rules"]["no_garden"] = deepcopy(raw["rules"]["no_home"])
    with pytest.raises(CatalogError, match="unknown rule"):
        parse_catalog(raw)


def test_missing_rule() -> None:
    raw = _valid()
    del raw["rules"]["no_objects"]
    with pytest.raises(CatalogError, match="missing rule"):
        parse_catalog(raw)


def test_unknown_lens() -> None:
    raw = _valid()
    raw["starters"][0]["lens"] = "garden"
    with pytest.raises(CatalogError, match="unknown lens"):
        parse_catalog(raw)


def test_unknown_placeholder() -> None:
    raw = _valid()
    raw["starters"][0]["text"] = "About {nickname}?"
    with pytest.raises(CatalogError, match="not allowed"):
        parse_catalog(raw)


def test_entity_not_allowed_on_non_entity_rule() -> None:
    raw = _valid()
    raw["rules"]["no_home"]["phrasings"] = ["Tell us about {entity}."]
    with pytest.raises(CatalogError, match=r"\{entity\}"):
        parse_catalog(raw)


def test_entity_not_allowed_on_starter() -> None:
    raw = _valid()
    raw["starters"][0]["text"] = "About {entity}?"
    with pytest.raises(CatalogError, match=r"\{entity\}"):
        parse_catalog(raw)


def test_photo_rule_follows_object_untold() -> None:
    assert RULE_NAMES == (
        "no_home",
        "home_thin",
        "object_untold",
        "photo_untold",
        "no_objects",
    )
    assert "photo_untold" not in ENTITY_RULES


def test_entity_not_allowed_on_photo_rule() -> None:
    raw = _valid()
    raw["rules"]["photo_untold"]["phrasings"] = ["The story of {entity}?"]
    with pytest.raises(CatalogError, match=r"\{entity\}"):
        parse_catalog(raw)


def test_name_allowed_on_photo_rule() -> None:
    raw = _valid()
    raw["rules"]["photo_untold"]["phrasings"] = ["{name} in this photo?"]
    parse_catalog(raw)


def test_shipped_photo_rule_copy() -> None:
    get_catalog.cache_clear()
    rule = get_catalog().rule("photo_untold")
    assert rule.phrasings == (
        "Do you know the story behind this photo?",
        "What was happening when this photo was taken?",
        "Who was there that day, and what do you remember?",
    )
    assert rule.reason == "No one has told this photo's story yet"


def test_entity_allowed_on_entity_rule() -> None:
    raw = _valid()
    raw["rules"]["home_thin"]["phrasings"] = ["{entity} and {name}"]
    parse_catalog(raw)


@pytest.mark.parametrize("text", ["About {0}?", "About {name.x}?", "About {name!r}?"])
def test_unsupported_placeholder_forms(text: str) -> None:
    raw = _valid()
    raw["starters"][0]["text"] = text
    with pytest.raises(CatalogError, match="unsupported placeholder"):
        parse_catalog(raw)


def test_unbalanced_brace() -> None:
    raw = _valid()
    raw["starters"][0]["text"] = "About {name?"
    with pytest.raises(CatalogError, match="placeholder syntax"):
        parse_catalog(raw)


def test_reason_may_not_have_placeholders() -> None:
    raw = _valid()
    raw["rules"]["no_home"]["reason"] = "No home for {name}"
    with pytest.raises(CatalogError, match="not allowed"):
        parse_catalog(raw)


@pytest.mark.parametrize("phrasings", [[], ["a {name}"] * 4, "text", None])
def test_phrasing_count(phrasings: Any) -> None:
    raw = _valid()
    raw["rules"]["no_home"]["phrasings"] = phrasings
    with pytest.raises(CatalogError, match="phrasings"):
        parse_catalog(raw)


def test_missing_reason() -> None:
    raw = _valid()
    del raw["rules"]["no_home"]["reason"]
    with pytest.raises(CatalogError, match="reason"):
        parse_catalog(raw)


def test_empty_starter_text_and_missing_id() -> None:
    raw = _valid()
    raw["starters"][0]["text"] = " "
    with pytest.raises(CatalogError, match="non-empty"):
        parse_catalog(raw)
    raw = _valid()
    del raw["starters"][0]["id"]
    with pytest.raises(CatalogError, match="'id'"):
        parse_catalog(raw)


def test_load_catalog_file_reports_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("rules: {}\nstarters: []\n")
    with pytest.raises(CatalogError):
        load_catalog_file(bad)


def test_render_text() -> None:
    assert render_text("Hi {name}", "Ada") == "Hi Ada"
    assert render_text("{entity} of {name}", "Ada", "the porch") == "the porch of Ada"
    with pytest.raises(ValueError, match="entity"):
        render_text("{entity} of {name}", "Ada")
