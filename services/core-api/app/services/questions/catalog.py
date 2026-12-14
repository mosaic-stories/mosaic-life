"""Typed, validated loader for the written question catalog.

The catalog (``app/config/question_catalog.yaml``) holds the house-rule
phrasings and reasons plus the starter questions. It is validated when first
loaded, so a malformed entry fails fast with a clear error.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from string import Formatter
from typing import Any, Final

import yaml

logger = logging.getLogger(__name__)

CATALOG_PATH: Final = (
    Path(__file__).parent.parent.parent / "config" / ("question_catalog.yaml")
)

RULE_NAMES: Final[tuple[str, ...]] = (
    "no_home",
    "home_thin",
    "object_untold",
    "photo_untold",
    "no_objects",
)
"""House rules in priority order."""

ENTITY_RULES: Final[frozenset[str]] = frozenset({"home_thin", "object_untold"})
"""Rules whose questions name an entity, so their phrasings may use ``{entity}``."""

KNOWN_LENSES: Final[frozenset[str]] = frozenset({"house"})

MIN_PHRASINGS: Final = 1
MAX_PHRASINGS: Final = 3


class CatalogError(ValueError):
    """The question catalog is malformed."""


@dataclass(frozen=True)
class RuleEntry:
    """Written content for one house rule."""

    name: str
    phrasings: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Starter:
    """A written starter question."""

    id: str
    text: str
    lens: str | None = None
    category: str | None = None


@dataclass(frozen=True)
class QuestionCatalog:
    """The validated catalog."""

    rules: Mapping[str, RuleEntry]
    starters: tuple[Starter, ...]

    def rule(self, name: str) -> RuleEntry:
        """Return the entry for a rule name (``KeyError`` if unknown)."""
        return self.rules[name]


def _placeholders(text: str, where: str) -> set[str]:
    """Return the placeholder names used in ``text``.

    Anything other than a plain ``{word}`` field (positional, attribute,
    index, conversion or format spec, or an unbalanced brace) is an error.
    """
    found: set[str] = set()
    try:
        parsed = list(Formatter().parse(text))
    except ValueError as exc:
        raise CatalogError(f"{where}: bad placeholder syntax ({exc})") from exc
    for _literal, field, spec, conversion in parsed:
        if field is None:
            continue
        if not field.isidentifier() or spec or conversion:
            raise CatalogError(f"{where}: unsupported placeholder {{{field}}}")
        found.add(field)
    return found


def _check_text(text: object, where: str, allowed: frozenset[str]) -> str:
    if not isinstance(text, str) or not text.strip():
        raise CatalogError(f"{where}: text must be a non-empty string")
    unknown = _placeholders(text, where) - allowed
    if unknown:
        names = ", ".join(sorted(f"{{{n}}}" for n in unknown))
        raise CatalogError(f"{where}: placeholder not allowed here: {names}")
    return text


def _parse_rules(raw: object) -> dict[str, RuleEntry]:
    if not isinstance(raw, dict):
        raise CatalogError("'rules' must be a mapping")
    unknown = set(raw) - set(RULE_NAMES)
    if unknown:
        raise CatalogError(
            f"unknown rule name(s): {', '.join(sorted(map(str, unknown)))}"
        )
    missing = set(RULE_NAMES) - set(raw)
    if missing:
        raise CatalogError(f"missing rule(s): {', '.join(sorted(missing))}")

    rules: dict[str, RuleEntry] = {}
    for name in RULE_NAMES:
        body = raw[name]
        where = f"rule '{name}'"
        if not isinstance(body, dict):
            raise CatalogError(f"{where}: must be a mapping")
        phrasings = body.get("phrasings")
        if (
            not isinstance(phrasings, list)
            or not MIN_PHRASINGS <= len(phrasings) <= MAX_PHRASINGS
        ):
            raise CatalogError(
                f"{where}: 'phrasings' must be a list of "
                f"{MIN_PHRASINGS} to {MAX_PHRASINGS} entries"
            )
        allowed = frozenset({"name", "entity"} if name in ENTITY_RULES else {"name"})
        checked = tuple(
            _check_text(p, f"{where} phrasing {i + 1}", allowed)
            for i, p in enumerate(phrasings)
        )
        reason = _check_text(body.get("reason"), f"{where} reason", frozenset())
        rules[name] = RuleEntry(name=name, phrasings=checked, reason=reason)
    return rules


def _parse_starters(raw: object) -> tuple[Starter, ...]:
    if not isinstance(raw, list) or not raw:
        raise CatalogError("'starters' must be a non-empty list")
    starters: list[Starter] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise CatalogError(f"starter #{i + 1}: must be a mapping")
        sid = item.get("id")
        if not isinstance(sid, str) or not sid.strip():
            raise CatalogError(f"starter #{i + 1}: 'id' must be a non-empty string")
        where = f"starter '{sid}'"
        if sid in seen:
            raise CatalogError(f"{where}: duplicate id")
        seen.add(sid)
        text = _check_text(item.get("text"), where, frozenset({"name"}))
        lens = item.get("lens")
        if lens is not None and lens not in KNOWN_LENSES:
            raise CatalogError(f"{where}: unknown lens {lens!r}")
        category = item.get("category")
        if category is not None and (not isinstance(category, str) or not category):
            raise CatalogError(f"{where}: 'category' must be a non-empty string")
        starters.append(Starter(id=sid, text=text, lens=lens, category=category))
    return tuple(starters)


def parse_catalog(raw: object) -> QuestionCatalog:
    """Validate parsed YAML and build a catalog. Raises ``CatalogError``."""
    if not isinstance(raw, dict):
        raise CatalogError("catalog must be a mapping with 'rules' and 'starters'")
    return QuestionCatalog(
        rules=_parse_rules(raw.get("rules")),
        starters=_parse_starters(raw.get("starters")),
    )


def load_catalog_file(path: Path) -> QuestionCatalog:
    """Read and validate a catalog file (uncached)."""
    with open(path) as f:
        raw: Any = yaml.safe_load(f)
    return parse_catalog(raw)


@lru_cache(maxsize=1)
def get_catalog() -> QuestionCatalog:
    """Return the shipped catalog, loaded and validated once."""
    catalog = load_catalog_file(CATALOG_PATH)
    logger.info(
        "question_catalog.loaded",
        extra={
            "rule_count": len(catalog.rules),
            "starter_count": len(catalog.starters),
        },
    )
    return catalog


def render_text(text: str, name: str, entity: str | None = None) -> str:
    """Fill ``{name}`` and ``{entity}`` in catalog text.

    Raises ``ValueError`` if the text needs an entity and none is given.
    """
    if entity is None and "entity" in _placeholders(text, "render"):
        raise ValueError("text uses {entity} but no entity was given")
    return text.format(name=name, entity=entity or "")
