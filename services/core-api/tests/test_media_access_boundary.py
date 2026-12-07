"""Only ``media_access`` decides who may read or change a media item.

story-attachments design, Risks: "A test asserts no other module queries
media_legacies for access". This walks the source of ``app/services`` and
``app/routes`` and fails when:

* a module names ``MediaLegacy`` (or the ``media_legacies`` table) without an
  entry below saying why it is not an access decision;
* a function outside ``media_access`` names both ``MediaLegacy`` and
  ``LegacyMember``, the shape of a gallery-membership access query, without an
  entry below;
* a media read or change decision function is defined anywhere else;
* a public async function in ``services/media.py`` that takes ``db`` and a
  ``media_id`` does not go through ``require_media_read``,
  ``require_media_manage`` or ``require_media_owner``.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
SCANNED = (APP / "services", APP / "routes")
ACCESS_MODULE = APP / "services" / "media_access.py"

# Modules that may name MediaLegacy, and why none of it decides media access.
ALLOWED_GALLERY_MODULES: dict[str, str] = {
    "services/media.py": (
        "creates gallery rows (upload, add to gallery), lists one legacy's "
        "gallery after a legacy membership check, and requires legacy artwork "
        "to be in that legacy's gallery (design D3)"
    ),
    "services/capture/create.py": (
        "createCapture refuses a page that already has a gallery row, because "
        "capture sources are private to the uploader (page-to-story); this "
        "is an eligibility rule on the uploader's own media, not a read "
        "decision, which media_access.can_read_media makes"
    ),
    "services/world_media.py": (
        "creates the gallery row of a World upload, and scopes a legacy's "
        "content route to that legacy's own gallery; the read decision itself "
        "is media_access.require_media_read, which runs first"
    ),
    "services/activity.py": (
        "feed enrichment: the gallery legacy id the caller may know "
        "(legacy_known_to) of media in their own activity rows; the read "
        "decision is media_access.can_read_media"
    ),
    "services/favorite.py": (
        "favorites list: the first gallery legacy id the caller may know "
        "(legacy_known_to), for routing; the read decision is "
        "media_access.can_read_media"
    ),
    "services/settings.py": (
        "account stats over the user's own legacies and the user's data export"
    ),
    "services/person.py": (
        "rename notes person.updated in the legacies whose gallery holds a photo "
        "tagging the person; it reads gallery rows and returns no media"
    ),
}

# Functions that name both MediaLegacy and LegacyMember, and why that is not a
# media access decision.
ALLOWED_GALLERY_AND_MEMBER_FUNCTIONS: dict[tuple[str, str], str] = {
    ("services/settings.py", "get_user_stats"): (
        "counts media and collaborators of legacies the user created; no media "
        "is returned"
    ),
    ("services/settings.py", "get_user_data_export"): (
        "exports the user's own media and their gallery rows, and the user's "
        "own memberships"
    ),
}

# Defining any of these outside media_access would be a second decision.
DECISION_FUNCTIONS = {
    "_check_media_access",
    "can_read_media",
    "can_manage_media",
    "require_media_read",
    "require_media_manage",
    "require_media_owner",
    "readable_media_filters",
}

MEDIA_GATES = {"require_media_read", "require_media_manage", "require_media_owner"}

# Public functions in services/media.py that take a media_id without a gate.
UNGATED_MEDIA_FUNCTIONS: dict[str, str] = {
    "set_profile_image": (
        "legacy administration: creator or admin of the legacy, and the image "
        "must be in that legacy's gallery (design D3)"
    ),
    "set_background_image": (
        "legacy administration: creator or admin of the legacy, and the image "
        "must be in that legacy's gallery (design D3)"
    ),
}

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def _modules() -> list[Path]:
    return sorted(
        path for root in SCANNED for path in root.rglob("*.py") if path != ACCESS_MODULE
    )


def _rel(path: Path) -> str:
    return path.relative_to(APP).as_posix()


def _names(node: ast.AST) -> set[str]:
    """Identifiers and string constants referenced under ``node``."""
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            if "media_legacies" in child.value:
                found.add("media_legacies")
            if "legacy_members" in child.value:
                found.add("legacy_members")
    return found


def _functions(tree: ast.AST) -> list[FunctionNode]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def _uses_gallery(names: set[str]) -> bool:
    return bool(names & {"MediaLegacy", "media_legacies"})


def _uses_membership(names: set[str]) -> bool:
    return bool(names & {"LegacyMember", "legacy_members"})


def test_gallery_table_users_are_reviewed() -> None:
    users = {
        _rel(path)
        for path in _modules()
        if _uses_gallery(_names(ast.parse(path.read_text())))
    }
    unreviewed = users - set(ALLOWED_GALLERY_MODULES)
    assert not unreviewed, (
        f"{sorted(unreviewed)} query media_legacies. Media access belongs in "
        "app/services/media_access.py; if this is not an access decision, add "
        "the module to ALLOWED_GALLERY_MODULES with the reason."
    )
    stale = set(ALLOWED_GALLERY_MODULES) - users
    assert not stale, f"Remove stale allowlist entries: {sorted(stale)}"


def test_no_gallery_membership_queries_outside_media_access() -> None:
    offenders: list[tuple[str, str]] = []
    for path in _modules():
        for fn in _functions(ast.parse(path.read_text())):
            names = _names(fn)
            if _uses_gallery(names) and _uses_membership(names):
                offenders.append((_rel(path), fn.name))
    unexpected = set(offenders) - set(ALLOWED_GALLERY_AND_MEMBER_FUNCTIONS)
    assert not unexpected, (
        f"{sorted(unexpected)} join galleries to legacy membership. Use "
        "media_access (require_media_read / require_media_manage / "
        "readable_media_filters) instead."
    )
    stale = set(ALLOWED_GALLERY_AND_MEMBER_FUNCTIONS) - set(offenders)
    assert not stale, f"Remove stale allowlist entries: {sorted(stale)}"


def test_no_media_decision_functions_outside_media_access() -> None:
    defined = [
        (_rel(path), fn.name)
        for path in _modules()
        for fn in _functions(ast.parse(path.read_text()))
        if fn.name in DECISION_FUNCTIONS
    ]
    assert not defined, f"Media access decided outside media_access: {defined}"


def test_media_service_functions_go_through_media_access() -> None:
    tree = ast.parse((APP / "services" / "media.py").read_text())
    ungated: list[str] = []
    for fn in tree.body:
        if not isinstance(fn, ast.AsyncFunctionDef) or fn.name.startswith("_"):
            continue
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
        if not {"db", "media_id"} <= params:
            continue
        if not MEDIA_GATES & _names(fn):
            ungated.append(fn.name)
    assert set(ungated) == set(UNGATED_MEDIA_FUNCTIONS), (
        "Every media_id operation in services/media.py must call "
        f"require_media_read/manage/owner. Ungated: {sorted(ungated)}"
    )


def test_media_service_membership_is_legacy_level_only() -> None:
    """In services/media.py only the legacy-level helper reads LegacyMember."""
    tree = ast.parse((APP / "services" / "media.py").read_text())
    users = sorted(fn.name for fn in _functions(tree) if _uses_membership(_names(fn)))
    assert users == ["_member_legacy_ids"]
