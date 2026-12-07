"""Tests for legacy access request routes."""

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.notification import Notification
from app.models.user import User
from tests.conftest import create_auth_headers_for_user


@pytest.mark.asyncio
class TestAccessRequestRoutes:
    async def test_submit_request(
        self, client: AsyncClient, test_user_2: User, test_legacy: Legacy
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        response = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate", "message": "I knew them"},
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "pending"

    async def test_list_pending_as_admin(
        self,
        client: AsyncClient,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        # Submit request first
        user2_headers = create_auth_headers_for_user(test_user_2)
        await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=user2_headers,
        )

        # List as admin (test_user is creator)
        response = await client.get(
            f"/api/legacies/{test_legacy.id}/access-requests",
            headers=auth_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1

    async def test_approve_request(
        self,
        client: AsyncClient,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        user2_headers = create_auth_headers_for_user(test_user_2)
        submit_resp = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=user2_headers,
        )
        request_id = submit_resp.json()["id"]

        response = await client.patch(
            f"/api/legacies/{test_legacy.id}/access-requests/{request_id}/approve",
            json={},
            headers=auth_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "approved"

    async def test_list_outgoing(
        self, client: AsyncClient, test_user_2: User, test_legacy: Legacy
    ) -> None:
        user2_headers = create_auth_headers_for_user(test_user_2)
        await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "admirer"},
            headers=user2_headers,
        )

        response = await client.get(
            "/api/access-requests/outgoing",
            headers=user2_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1

    async def test_approve_rejects_mismatched_legacy_id(
        self,
        client: AsyncClient,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        user2_headers = create_auth_headers_for_user(test_user_2)
        submit_resp = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=user2_headers,
        )
        request_id = submit_resp.json()["id"]

        response = await client.patch(
            f"/api/legacies/{test_legacy_2.id}/access-requests/{request_id}/approve",
            json={},
            headers=auth_headers,
        )
        assert response.status_code == 404

    async def test_approve_rejects_existing_member(
        self,
        client: AsyncClient,
        db_session,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        user2_headers = create_auth_headers_for_user(test_user_2)
        submit_resp = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=user2_headers,
        )
        request_id = submit_resp.json()["id"]

        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id,
                user_id=test_user_2.id,
                role="admirer",
            )
        )
        await db_session.commit()

        response = await client.patch(
            f"/api/legacies/{test_legacy.id}/access-requests/{request_id}/approve",
            json={},
            headers=auth_headers,
        )
        assert response.status_code == 409

    async def test_decline_rejects_mismatched_legacy_id(
        self,
        client: AsyncClient,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        user2_headers = create_auth_headers_for_user(test_user_2)
        submit_resp = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=user2_headers,
        )
        request_id = submit_resp.json()["id"]

        response = await client.patch(
            f"/api/legacies/{test_legacy_2.id}/access-requests/{request_id}/decline",
            headers=auth_headers,
        )
        assert response.status_code == 404


async def _notifications(
    db_session: AsyncSession, user_id: UUID, notification_type: str
) -> list[Notification]:
    result = await db_session.execute(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.type == notification_type,
        )
    )
    return list(result.scalars().all())


@pytest.mark.asyncio
class TestAccessRequestDoesNotRevealPrivateLegacyName:
    """A legacy id alone must never turn into a private legacy's name."""

    async def test_submit_to_private_legacy_omits_name(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy_2: Legacy,
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        response = await client.post(
            f"/api/legacies/{test_legacy_2.id}/access-requests",
            json={"requested_role": "admirer"},
            headers=headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "pending"
        assert data["legacy_id"] == str(test_legacy_2.id)
        assert data["legacy_name"] is None
        assert test_legacy_2.name not in response.text

        # The private legacy's admins are still told, by name.
        admin_notes = await _notifications(
            db_session, test_user.id, "legacy_access_request_received"
        )
        assert len(admin_notes) == 1
        assert test_legacy_2.name in admin_notes[0].message
        assert test_user_2.name in admin_notes[0].message

    async def test_duplicate_request_to_private_legacy_omits_name(
        self, client: AsyncClient, test_user_2: User, test_legacy_2: Legacy
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        url = f"/api/legacies/{test_legacy_2.id}/access-requests"
        first = await client.post(
            url, json={"requested_role": "admirer"}, headers=headers
        )
        assert first.status_code == 200

        second = await client.post(
            url, json={"requested_role": "admirer"}, headers=headers
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "A pending request already exists"
        assert test_legacy_2.name not in second.text

    async def test_unknown_legacy_still_404_without_name(
        self, client: AsyncClient, test_user_2: User, test_legacy_2: Legacy
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        response = await client.post(
            f"/api/legacies/{uuid4()}/access-requests",
            json={"requested_role": "admirer"},
            headers=headers,
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Legacy not found"

    async def test_outgoing_list_omits_private_legacy_name(
        self,
        client: AsyncClient,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        for legacy in (test_legacy, test_legacy_2):
            resp = await client.post(
                f"/api/legacies/{legacy.id}/access-requests",
                json={"requested_role": "admirer"},
                headers=headers,
            )
            assert resp.status_code == 200

        response = await client.get("/api/access-requests/outgoing", headers=headers)
        assert response.status_code == 200
        names = {item["legacy_id"]: item["legacy_name"] for item in response.json()}
        assert names == {
            str(test_legacy.id): test_legacy.name,
            str(test_legacy_2.id): None,
        }
        assert test_legacy_2.name not in response.text

    async def test_submit_to_public_legacy_keeps_name(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        response = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "advocate"},
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["legacy_name"] == test_legacy.name

        admin_notes = await _notifications(
            db_session, test_user.id, "legacy_access_request_received"
        )
        assert len(admin_notes) == 1
        assert test_legacy.name in admin_notes[0].message

    async def test_admin_list_keeps_private_legacy_name(
        self,
        client: AsyncClient,
        test_user_2: User,
        test_legacy_2: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        await client.post(
            f"/api/legacies/{test_legacy_2.id}/access-requests",
            json={"requested_role": "admirer"},
            headers=create_auth_headers_for_user(test_user_2),
        )
        response = await client.get(
            f"/api/legacies/{test_legacy_2.id}/access-requests",
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert [r["legacy_name"] for r in response.json()] == [test_legacy_2.name]

    async def test_decline_of_private_legacy_does_not_name_it(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy_2: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        submit = await client.post(
            f"/api/legacies/{test_legacy_2.id}/access-requests",
            json={"requested_role": "admirer"},
            headers=create_auth_headers_for_user(test_user_2),
        )
        request_id = submit.json()["id"]

        response = await client.patch(
            f"/api/legacies/{test_legacy_2.id}/access-requests/{request_id}/decline",
            headers=auth_headers,
        )
        assert response.status_code == 200

        notes = await _notifications(
            db_session, test_user_2.id, "legacy_access_request_declined"
        )
        assert len(notes) == 1
        assert test_legacy_2.name not in notes[0].message
        assert "a legacy" in notes[0].message

    async def test_decline_of_public_legacy_names_it(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
        auth_headers: dict[str, str],
    ) -> None:
        submit = await client.post(
            f"/api/legacies/{test_legacy.id}/access-requests",
            json={"requested_role": "admirer"},
            headers=create_auth_headers_for_user(test_user_2),
        )
        request_id = submit.json()["id"]

        await client.patch(
            f"/api/legacies/{test_legacy.id}/access-requests/{request_id}/decline",
            headers=auth_headers,
        )

        notes = await _notifications(
            db_session, test_user_2.id, "legacy_access_request_declined"
        )
        assert len(notes) == 1
        assert test_legacy.name in notes[0].message
