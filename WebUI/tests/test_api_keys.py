"""Tests for the encrypted API key store and its router."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import async_session
from app.models.db_models import ApiKey
from app.services.api_key_store import (
    ApiKeyDuplicate,
    ApiKeyNotFound,
    UnknownApiKey,
    api_key_store,
)


@pytest.fixture
async def clean_keys():
    """Remove any API keys created during a test."""
    yield
    for name in api_key_store.list_names():
        try:
            await api_key_store.delete(name)
        except ApiKeyNotFound:
            pass


async def test_create_list_and_delete(auth_client: TestClient, clean_keys):
    resp = auth_client.post(
        "/api/api_keys",
        json={"name": "TEST_ROUTER_KEY", "value": "s3cret-value", "description": "demo"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "TEST_ROUTER_KEY"
    # The secret must never be echoed back by any endpoint.
    assert "s3cret-value" not in resp.text

    listed = auth_client.get("/api/api_keys").json()
    assert any(k["name"] == "TEST_ROUTER_KEY" for k in listed)
    assert all("value" not in k for k in listed)

    assert auth_client.delete("/api/api_keys/TEST_ROUTER_KEY").status_code == 200
    assert auth_client.delete("/api/api_keys/TEST_ROUTER_KEY").status_code == 404


async def test_create_duplicate_conflicts(auth_client: TestClient, clean_keys):
    payload = {"name": "TEST_DUP_KEY", "value": "v1"}
    assert auth_client.post("/api/api_keys", json=payload).status_code == 200
    assert auth_client.post("/api/api_keys", json=payload).status_code == 409


async def test_invalid_name_rejected(auth_client: TestClient, clean_keys):
    resp = auth_client.post("/api/api_keys", json={"name": "bad name!", "value": "v"})
    assert resp.status_code == 422


async def test_update_replaces_value(auth_client: TestClient, clean_keys):
    auth_client.post("/api/api_keys", json={"name": "TEST_UPD_KEY", "value": "old"})
    resp = auth_client.put("/api/api_keys/TEST_UPD_KEY", json={"value": "new"})
    assert resp.status_code == 200, resp.text
    assert api_key_store.get("TEST_UPD_KEY") == "new"


async def test_value_encrypted_at_rest(clean_keys):
    await api_key_store.create("TEST_REST_KEY", "plain-text-secret")
    async with async_session() as db:
        row = (await db.execute(select(ApiKey).where(ApiKey.name == "TEST_REST_KEY"))).scalar_one()
    assert "plain-text-secret" not in row.value_encrypted
    assert api_key_store.decrypt(row.value_encrypted) == "plain-text-secret"


async def test_substitute_and_unknown(clean_keys):
    await api_key_store.create("TEST_SUB_KEY", "abc123")
    assert api_key_store.substitute("curl -H 'k: ${TEST_SUB_KEY}' http://x") == (
        "curl -H 'k: abc123' http://x"
    )
    with pytest.raises(UnknownApiKey) as excinfo:
        api_key_store.substitute("${TEST_MISSING_KEY}")
    assert excinfo.value.names == ["TEST_MISSING_KEY"]


async def test_duplicate_and_not_found_errors(clean_keys):
    await api_key_store.create("TEST_ERR_KEY", "v")
    with pytest.raises(ApiKeyDuplicate):
        await api_key_store.create("TEST_ERR_KEY", "v2")
    with pytest.raises(ApiKeyNotFound):
        await api_key_store.update("TEST_NO_SUCH_KEY", value="v")


def test_keys_require_auth(client: TestClient):
    assert client.get("/api/api_keys").status_code == 401
