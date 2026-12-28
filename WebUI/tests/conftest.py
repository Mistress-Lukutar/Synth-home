"""Shared pytest fixtures."""

import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
# Must be set before the app/settings are created: get_settings() is lru_cache'd
# and the admin bootstrap reads settings.admin_password at startup.
TEST_ADMIN_PASSWORD = "test-admin-pass-123"
os.environ["ADMIN_PASSWORD"] = TEST_ADMIN_PASSWORD
# Empty broker URL disables the lifespan auto-connect in tests (no broker here).
os.environ["Z2M_MQTT_SERVER"] = ""
# Keep the generated API-key encryption key out of the working directory.
os.environ["SECRET_KEY_FILE"] = os.path.join(tempfile.gettempdir(), "zighub_test_secret.key")

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, engine
from app.main import create_app

# Drop any settings instance cached before ADMIN_PASSWORD was exported.
get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def setup_database():
    """Create and drop test database tables once per session."""
    asyncio.run(_create_tables())
    yield
    asyncio.run(_drop_tables())


async def _create_tables():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def _drop_tables():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
def client():
    """Yield a FastAPI TestClient with lifespan support."""
    app = create_app()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth_token(client) -> str:
    """Log in via the API and return a valid admin bearer token."""
    response = client.post("/api/auth/login", json={"password": TEST_ADMIN_PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()["token"]


@pytest.fixture
def auth_client(client, auth_token) -> TestClient:
    """Yield a TestClient that sends a valid bearer token by default."""
    client.headers.update({"Authorization": f"Bearer {auth_token}"})
    return client
