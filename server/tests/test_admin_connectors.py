from __future__ import annotations

import asyncio

from sqlalchemy import text
from test_backend_mvp import auth_headers, make_client


class _Presence:
    def __init__(self, online_ids: set[str]) -> None:
        self._online_ids = online_ids

    async def online_statuses(self, connector_ids: list[str]) -> dict[str, bool]:
        return {connector_id: connector_id in self._online_ids for connector_id in connector_ids}


def _create_connector(client, headers, name: str) -> str:
    response = client.post("/connectors", headers=headers, json={"name": name})
    assert response.status_code == 200, response.text
    return response.json()["connector"]["id"]


def test_admin_connectors_reports_live_presence_and_counts(tmp_path):
    client = make_client(tmp_path)
    headers = auth_headers(client)
    online_id = _create_connector(client, headers, "cloud")
    offline_id = _create_connector(client, headers, "local")
    deleted_id = _create_connector(client, headers, "deleted")

    async def mark_deleted() -> None:
        async with client.app.state.store.engine.begin() as conn:
            await conn.execute(
                text("UPDATE connectors SET revoked = 2 WHERE id = :id"),
                {"id": deleted_id},
            )

    asyncio.run(mark_deleted())
    client.app.state.rpc = _Presence({online_id})

    response = client.get("/admin/connectors", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["online"] == 1
    assert body["offline"] == 1
    assert body["serverTime"]
    by_id = {connector["id"]: connector for connector in body["connectors"]}
    assert set(by_id) == {online_id, offline_id}
    assert by_id[online_id]["status"] == "online"
    assert by_id[offline_id]["status"] == "offline"


def test_admin_connectors_requires_admin(tmp_path):
    client = make_client(tmp_path)
    headers = auth_headers(client)
    created = client.post(
        "/admin/users",
        headers=headers,
        json={"email": "member@example.com", "displayName": "member", "password": "secret", "role": "member"},
    )
    assert created.status_code == 201, created.text
    member_headers = auth_headers(client, user_id="member")
    assert client.get("/admin/connectors", headers=member_headers).status_code == 403
    assert client.get("/admin/connectors").status_code == 401