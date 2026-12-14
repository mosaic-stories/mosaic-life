"""Contract tests shared by every World API operation.

Covers the ``world-contract`` spec: one access decision (401 without a session,
the same 403 for a non-member and for a legacy that does not exist) and stable
operation names. To cover a new World route, add it to ``WORLD_OPERATIONS``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from httpx import AsyncClient

from app.main import app
from app.models.legacy import Legacy
from app.models.user import User
from tests.conftest import create_auth_headers_for_user

WORLD_PREFIX = "/api/world/v1"

# (operation id, HTTP method, path relative to /api/world/v1/legacies/{legacy_id})
WORLD_OPERATIONS: list[tuple[str, str, str]] = [
    ("getWorld", "GET", "/world"),
    ("getWaiting", "GET", "/waiting"),
    ("listQuestions", "GET", "/questions"),
    ("respondToQuestion", "PUT", "/questions/q_abc/response"),
    ("startQuestionConversation", "POST", "/questions/q_abc/conversation"),
    ("streamEvents", "GET", "/events"),
    ("listNodes", "GET", "/nodes"),
    ("getNode", "GET", f"/nodes/{uuid4()}"),
    ("confirmClaim", "POST", f"/claims/{uuid4()}/confirm"),
    ("disputeClaim", "POST", f"/claims/{uuid4()}/dispute"),
    ("withdrawClaimMark", "POST", f"/claims/{uuid4()}/withdraw"),
    ("listAppState", "GET", "/apps/web/state/"),
    ("getSharedState", "GET", "/apps/web/state/shared/k"),
    ("putSharedState", "PUT", "/apps/web/state/shared/k"),
    ("deleteSharedState", "DELETE", "/apps/web/state/shared/k"),
    ("getMyState", "GET", "/apps/web/state/me/k"),
    ("putMyState", "PUT", "/apps/web/state/me/k"),
    ("deleteMyState", "DELETE", "/apps/web/state/me/k"),
    ("getRecordingConsent", "GET", "/recording-consent"),
    ("signUploadParts", "POST", f"/media/{uuid4()}/upload/parts"),
    ("getUploadProgress", "GET", f"/media/{uuid4()}/upload"),
    ("abortUpload", "DELETE", f"/media/{uuid4()}/upload"),
    ("completeUpload", "POST", f"/media/{uuid4()}/upload/complete"),
    ("createMediaUpload", "POST", "/media/uploads"),
    ("confirmMediaUpload", "POST", f"/media/{uuid4()}/confirm"),
    ("getMedia", "GET", f"/media/{uuid4()}"),
    ("updateMediaDetails", "PATCH", f"/media/{uuid4()}/details"),
    ("retryMediaPreparation", "POST", f"/media/{uuid4()}/preparation"),
    ("requestMediaDescription", "POST", f"/media/{uuid4()}/description"),
    ("removeMediaDescription", "DELETE", f"/media/{uuid4()}/description"),
    ("getMediaContent", "GET", f"/media/{uuid4()}/content"),
    ("listStoryAttachments", "GET", f"/stories/{uuid4()}/attachments"),
    ("getStoryAudience", "GET", f"/stories/{uuid4()}/audience"),
    ("attachMedia", "PUT", f"/stories/{uuid4()}/attachments/{uuid4()}"),
    ("detachMedia", "DELETE", f"/stories/{uuid4()}/attachments/{uuid4()}"),
    ("listPeople", "GET", "/people"),
    ("listDerivedTexts", "GET", f"/media/{uuid4()}/derived-texts"),
    ("createCapture", "POST", "/captures"),
    ("listCaptures", "GET", "/captures"),
    ("getCapture", "GET", f"/captures/{uuid4()}"),
    ("draftCapture", "POST", f"/captures/{uuid4()}/draft"),
    ("retryCapture", "POST", f"/captures/{uuid4()}/retry"),
]

OPERATION_IDS = [op[0] for op in WORLD_OPERATIONS]


def _url(legacy_id: object, suffix: str) -> str:
    return f"{WORLD_PREFIX}/legacies/{legacy_id}{suffix}"


def _world_routes() -> list[APIRoute]:
    return [
        r
        for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith(f"{WORLD_PREFIX}/")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "method", "suffix"), WORLD_OPERATIONS)
async def test_requires_a_session(
    client: AsyncClient, test_legacy: Legacy, name: str, method: str, suffix: str
) -> None:
    response = await client.request(method, _url(test_legacy.id, suffix))
    assert response.status_code == 401, name


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "method", "suffix"), WORLD_OPERATIONS)
async def test_non_member_and_missing_legacy_answer_the_same(
    client: AsyncClient,
    test_legacy: Legacy,
    test_user_2: User,
    name: str,
    method: str,
    suffix: str,
) -> None:
    headers = create_auth_headers_for_user(test_user_2)
    not_a_member = await client.request(
        method, _url(test_legacy.id, suffix), headers=headers
    )
    missing = await client.request(method, _url(uuid4(), suffix), headers=headers)

    expected = (
        404
        if name
        in {"signUploadParts", "getUploadProgress", "abortUpload", "completeUpload"}
        else 403
    )
    assert not_a_member.status_code == expected, name
    assert missing.status_code == not_a_member.status_code
    assert missing.json() == not_a_member.json()


def test_operation_list_covers_every_world_route() -> None:
    """A World route missing from ``WORLD_OPERATIONS`` fails here."""
    declared = {(name, method) for name, method, _ in WORLD_OPERATIONS}
    actual = {(r.operation_id, m) for r in _world_routes() for m in r.methods}
    assert actual == declared


def test_operation_ids_are_explicit() -> None:
    assert sorted(r.operation_id or "" for r in _world_routes()) == sorted(
        OPERATION_IDS
    )


def test_renaming_a_handler_does_not_change_the_document() -> None:
    routes = _world_routes()

    def document() -> dict[str, Any]:
        return get_openapi(title="t", version="0", routes=routes)

    before = document()
    originals = [(r, r.name, r.endpoint.__name__) for r in routes]
    try:
        for i, (route, _, _) in enumerate(originals):
            route.name = f"renamed_handler_{i}"
            route.endpoint.__name__ = f"renamed_handler_{i}"
        after = document()
    finally:
        for route, name, endpoint_name in originals:
            route.name = name
            route.endpoint.__name__ = endpoint_name

    assert after == before


def test_generated_document_has_only_world_paths_marked_experimental() -> None:
    script = Path(__file__).resolve().parents[3] / "scripts/generate_world_openapi.py"
    spec = importlib.util.spec_from_file_location("generate_world_openapi", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    document = module.build_document()
    operations = [
        (path, op)
        for path, item in document["paths"].items()
        for method, op in item.items()
        if method in module.HTTP_METHODS
    ]
    assert all(p.startswith(f"{WORLD_PREFIX}/") for p, _ in operations)
    assert sorted(op["operationId"] for _, op in operations) == sorted(OPERATION_IDS)
    assert all(op["x-experimental"] is True for _, op in operations)
