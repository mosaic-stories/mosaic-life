#!/usr/bin/env python3
"""Generate the World API OpenAPI document.

Selects every route of the core-api app whose path starts with
``/api/world/v1`` and nothing else, so a World route added later is picked up
without editing this script. Writes ``contracts/world-v1.openapi.json``
deterministically (sorted keys, two-space indent, trailing newline).

Run from the repo root with ``just world-openapi`` (which runs it under the
core-api ``uv`` environment).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_API_DIR = REPO_ROOT / "services" / "core-api"
OUTPUT = REPO_ROOT / "contracts" / "world-v1.openapi.json"

WORLD_PREFIX = "/api/world/v1"
WORLD_VERSION = "0.1.0"
EXPERIMENTAL_FLAG = "x-experimental"
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def build_document() -> dict[str, Any]:
    """Build the OpenAPI document from the World routes of the core-api app."""
    sys.path.insert(0, str(CORE_API_DIR))
    from fastapi.openapi.utils import get_openapi

    from app.main import app

    routes = [
        route
        for route in app.routes
        if getattr(route, "path", "").startswith(f"{WORLD_PREFIX}/")
    ]
    document = get_openapi(
        title="Mosaic Life World API",
        version=WORLD_VERSION,
        summary="Experimental: the contract may change until it is declared stable.",
        description=(
            "The World API: what Mosaic Life knows about a legacy. Every "
            "operation is experimental."
        ),
        routes=routes,
    )
    document["info"][EXPERIMENTAL_FLAG] = True
    _check(document)
    return document


def _check(document: dict[str, Any]) -> None:
    """Fail loudly if the document breaks the contract rules."""
    paths: dict[str, Any] = document.get("paths", {})
    if not paths:
        raise SystemExit("No World routes found; refusing to write an empty document")
    for path, item in paths.items():
        if not path.startswith(f"{WORLD_PREFIX}/"):
            raise SystemExit(f"Route outside {WORLD_PREFIX}: {path}")
        for method, operation in item.items():
            if method not in HTTP_METHODS:
                continue
            where = f"{method.upper()} {path}"
            if not operation.get("operationId"):
                raise SystemExit(f"{where} has no operation id")
            if operation.get(EXPERIMENTAL_FLAG) is not True:
                raise SystemExit(f"{where} is not marked {EXPERIMENTAL_FLAG}")


def render(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(build_document()), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
