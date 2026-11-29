"""Route tests for the experimental World API app-state operations.

Covers the ``app-state`` spec scenarios: scopes, unknown app, non-member,
``admirer``, listing, stale write, create only, oversized and too many.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.services import app_state as state_service
from tests.conftest import create_auth_headers_for_user

pytestmark = pytest.mark.asyncio


def _url(legacy: Legacy, tail: str = "", app: str = "web") -> str:
    return f"/api/world/v1/legacies/{legacy.id}/apps/{app}/state{tail}"


def _h(user: User, **extra: str) -> dict[str, str]:
    return {**create_auth_headers_for_user(user), **extra}


async def _join(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.commit()


@pytest_asyncio.fixture
async def admirer(
    db_session: AsyncSession, test_legacy: Legacy, test_user_2: User
) -> User:
    await _join(db_session, test_legacy, test_user_2, "admirer")
    return test_user_2


@pytest_asyncio.fixture
async def advocate(
    db_session: AsyncSession, test_legacy: Legacy, test_user_3: User
) -> User:
    await _join(db_session, test_legacy, test_user_3, "advocate")
    return test_user_3


async def _put(
    client: AsyncClient, user: User, url: str, value: Any, **headers: str
) -> Any:
    return await client.put(url, headers=_h(user, **headers), json={"value": value})


async def test_shared_document_is_read_by_another_member(
    client: AsyncClient, test_legacy: Legacy, test_user: User, admirer: User
) -> None:
    put = await _put(client, test_user, _url(test_legacy, "/shared/k"), {"a": 1})
    assert put.status_code == 201
    assert put.headers["etag"] == '"1"'

    got = await client.get(_url(test_legacy, "/shared/k"), headers=_h(admirer))
    assert got.status_code == 200
    body = got.json()
    assert (body["value"], body["version"], body["scope"]) == ({"a": 1}, 1, "shared")
    assert got.headers["etag"] == '"1"'


async def test_private_document_is_not_visible_to_others(
    client: AsyncClient, test_legacy: Legacy, test_user: User, admirer: User
) -> None:
    mine = await _put(client, admirer, _url(test_legacy, "/me/k"), "secret")
    assert mine.status_code == 201

    theirs = await client.get(_url(test_legacy, "/me/k"), headers=_h(test_user))
    assert theirs.status_code == 404
    shared = await client.get(_url(test_legacy, "/shared/k"), headers=_h(test_user))
    assert shared.status_code == 404
    again = await client.get(_url(test_legacy, "/me/k"), headers=_h(admirer))
    assert again.json()["value"] == "secret"


async def test_removing_a_document(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    url = _url(test_legacy, "/shared/k")
    await _put(client, test_user, url, 1)
    assert (await client.delete(url, headers=_h(test_user))).status_code == 204
    assert (await client.get(url, headers=_h(test_user))).status_code == 404
    assert (await client.delete(url, headers=_h(test_user))).status_code == 404


async def test_unknown_app_is_404_and_stores_nothing(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    for scope in ("shared", "me"):
        put = await _put(
            client, test_user, _url(test_legacy, f"/{scope}/k", app="nope"), 1
        )
        assert put.status_code == 404
    listing = await client.get(
        _url(test_legacy, "/", app="nope"), headers=_h(test_user)
    )
    assert listing.status_code == 404
    registered = await client.get(_url(test_legacy, "/"), headers=_h(test_user))
    assert registered.json() == {"items": []}


async def test_non_member_is_refused(
    client: AsyncClient, test_legacy: Legacy, test_user: User, test_user_2: User
) -> None:
    await _put(client, test_user, _url(test_legacy, "/shared/k"), 1)

    for method, tail in (("GET", "/shared/k"), ("GET", "/")):
        r = await client.request(
            method, _url(test_legacy, tail), headers=_h(test_user_2)
        )
        assert r.status_code == 403
    put = await _put(client, test_user_2, _url(test_legacy, "/me/k"), 1)
    assert put.status_code == 403
    # Nothing was stored for the outsider.
    own = await client.get(_url(test_legacy, "/"), headers=_h(test_user))
    assert [i["key"] for i in own.json()["items"]] == ["k"]


async def test_admirer_cannot_write_shared_but_can_write_private(
    client: AsyncClient, test_legacy: Legacy, test_user: User, admirer: User
) -> None:
    await _put(client, test_user, _url(test_legacy, "/shared/k"), "orig")

    put = await _put(client, admirer, _url(test_legacy, "/shared/k"), "x")
    assert put.status_code == 403
    delete = await client.delete(_url(test_legacy, "/shared/k"), headers=_h(admirer))
    assert delete.status_code == 403
    private = await _put(client, admirer, _url(test_legacy, "/me/k"), "p")
    assert private.status_code == 201

    shared = await client.get(_url(test_legacy, "/shared/k"), headers=_h(test_user))
    assert shared.json()["value"] == "orig"


async def test_advocate_can_write_shared(
    client: AsyncClient, test_legacy: Legacy, advocate: User
) -> None:
    put = await _put(client, advocate, _url(test_legacy, "/shared/k"), 1)
    assert put.status_code == 201


async def test_listing_has_shared_and_own_private_without_values(
    client: AsyncClient, test_legacy: Legacy, test_user: User, admirer: User
) -> None:
    await _put(client, test_user, _url(test_legacy, "/shared/s"), "v")
    await _put(client, test_user, _url(test_legacy, "/me/c"), "v")
    await _put(client, admirer, _url(test_legacy, "/me/a"), "v")

    r = await client.get(_url(test_legacy, "/"), headers=_h(admirer))

    items = r.json()["items"]
    assert sorted((i["scope"], i["key"]) for i in items) == [
        ("me", "a"),
        ("shared", "s"),
    ]
    assert all("value" not in i and i["version"] == 1 for i in items)


async def test_stale_write_is_412_and_first_write_stays(
    client: AsyncClient, test_legacy: Legacy, test_user: User, advocate: User
) -> None:
    url = _url(test_legacy, "/shared/k")
    await _put(client, test_user, url, "v1")
    etag = (await client.get(url, headers=_h(test_user))).headers["etag"]
    assert (await client.get(url, headers=_h(advocate))).headers["etag"] == etag

    first = await _put(client, test_user, url, "first", **{"If-Match": etag})
    second = await _put(client, advocate, url, "second", **{"If-Match": etag})

    assert first.status_code == 200 and first.headers["etag"] == '"2"'
    assert second.status_code == 412
    assert (await client.get(url, headers=_h(test_user))).json()["value"] == "first"


async def test_if_match_on_missing_document_is_412(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    r = await _put(
        client, test_user, _url(test_legacy, "/me/k"), 1, **{"If-Match": '"1"'}
    )
    assert r.status_code == 412


async def test_create_only(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    url = _url(test_legacy, "/me/k")
    first = await _put(client, test_user, url, "a", **{"If-None-Match": "*"})
    second = await _put(client, test_user, url, "b", **{"If-None-Match": "*"})

    assert first.status_code == 201
    assert second.status_code == 412
    assert (await client.get(url, headers=_h(test_user))).json()["value"] == "a"


@pytest.mark.parametrize(
    "headers",
    [
        {"If-Match": "abc"},
        {"If-None-Match": '"1"'},
        {"If-None-Match": "*", "If-Match": '"1"'},
    ],
)
async def test_malformed_preconditions_are_400(
    client: AsyncClient, test_legacy: Legacy, test_user: User, headers: dict[str, str]
) -> None:
    r = await _put(client, test_user, _url(test_legacy, "/me/k"), 1, **headers)
    assert r.status_code == 400


async def test_oversized_value_is_413_and_not_stored(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    url = _url(test_legacy, "/me/k")
    r = await _put(client, test_user, url, "x" * state_service.MAX_VALUE_BYTES)
    assert r.status_code == 413
    assert (await client.get(url, headers=_h(test_user))).status_code == 404


async def test_too_many_documents_is_409_and_existing_unchanged(
    client: AsyncClient,
    test_legacy: Legacy,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(state_service, "MAX_DOCUMENTS", 2)
    for key in ("a", "b"):
        assert (
            await _put(client, test_user, _url(test_legacy, f"/me/{key}"), key)
        ).status_code == 201

    over = await _put(client, test_user, _url(test_legacy, "/me/c"), "c")
    replace = await _put(client, test_user, _url(test_legacy, "/me/a"), "a2")

    assert over.status_code == 409
    assert replace.status_code == 200
    listing = await client.get(_url(test_legacy, "/"), headers=_h(test_user))
    assert sorted(i["key"] for i in listing.json()["items"]) == ["a", "b"]


@pytest.mark.parametrize("key", ["-bad", "has space", "a" * 201, "a/b"])
async def test_bad_keys_are_422_or_404(
    client: AsyncClient, test_legacy: Legacy, test_user: User, key: str
) -> None:
    r = await _put(client, test_user, _url(test_legacy, f"/me/{key}"), 1)
    # A slash changes the path (no such route); the rest fail key validation.
    assert r.status_code in (404, 405, 422)
    if "/" not in key:
        assert r.status_code == 422


async def test_missing_value_is_422(
    client: AsyncClient, test_legacy: Legacy, test_user: User
) -> None:
    r = await client.put(_url(test_legacy, "/me/k"), headers=_h(test_user), json={})
    assert r.status_code == 422
