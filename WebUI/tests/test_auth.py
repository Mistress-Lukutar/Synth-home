"""File: test_auth.py
Brief: Tests for single-admin password authentication: login (success, wrong
    password, per-IP throttle), bearer-token protection of /api/* and /events,
    /api/auth/me, change_password, logout, expired-token rejection and the
    first-run admin bootstrap.
Author: Mistress-Lukutar
Date: 2026-12-23
Version: v1.0.0
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import Base
from app.models.db_models import AuthToken, User, utc_now
from app.services import auth_service
from tests.conftest import TEST_ADMIN_PASSWORD

NEW_PASSWORD = "new-test-pass-456"


async def test_login_success(client) -> None:
    """Correct password returns 200 with token, username and change flag."""
    response = client.post("/api/auth/login", json={"password": TEST_ADMIN_PASSWORD})
    assert response.status_code == 200
    data = response.json()
    assert data["token"]
    assert data["username"] == "admin"
    assert data["must_change_password"] is False


async def test_login_wrong_password_returns_401_with_detail(client) -> None:
    """Wrong password returns 401 and a {"detail": ...} error body."""
    response = client.post("/api/auth/login", json={"password": "definitely-wrong"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid password"}


async def test_login_throttle_blocks_after_five_failures(client) -> None:
    """Five wrong attempts exhaust the budget; the sixth is throttled."""
    for _ in range(5):
        response = client.post("/api/auth/login", json={"password": "wrong-pass"})
        assert response.status_code == 401
    response = client.post("/api/auth/login", json={"password": TEST_ADMIN_PASSWORD})
    assert response.status_code == 429
    assert "detail" in response.json()


async def test_successful_login_resets_throttle_window(client) -> None:
    """A successful login clears the failure window for that client IP."""
    for _ in range(4):
        assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
    # Success resets the window without being throttled itself.
    assert client.post("/api/auth/login", json={"password": TEST_ADMIN_PASSWORD}).status_code == 200
    # A single further failure is again just 401 (would be 429 without the reset,
    # because the un-reset window would already hold 5 failures).
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401


async def test_protected_route_without_token_is_401(client) -> None:
    """A protected /api route rejects requests with no bearer token."""
    response = client.get("/api/devices")
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


async def test_protected_route_with_token_is_not_401(auth_client) -> None:
    """The same protected route accepts a valid bearer token."""
    response = auth_client.get("/api/devices")
    assert response.status_code != 401


async def test_me_without_token_is_401(client) -> None:
    """/api/auth/me rejects unauthenticated requests."""
    response = client.get("/api/auth/me")
    assert response.status_code == 401


async def test_me_with_token_returns_payload(auth_client) -> None:
    """/api/auth/me returns username and must_change_password for a valid token."""
    response = auth_client.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json() == {"username": "admin", "must_change_password": False}


async def test_me_with_garbage_token_is_401(client) -> None:
    """An unknown bearer token is rejected like a missing one."""
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer garbage"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


async def test_change_password_wrong_old_returns_401(auth_client) -> None:
    """change_password rejects an incorrect old password with 401."""
    response = auth_client.post(
        "/api/auth/change_password",
        json={"old_password": "not-the-old-pass", "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 401


async def test_change_password_too_short_returns_400(auth_client) -> None:
    """change_password rejects new passwords shorter than 8 chars with 400."""
    response = auth_client.post(
        "/api/auth/change_password",
        json={"old_password": TEST_ADMIN_PASSWORD, "new_password": "short"},
    )
    assert response.status_code == 400


async def test_change_password_success_old_rejected_new_accepted(auth_client) -> None:
    """After a change: old password fails login, new works, tokens stay valid."""
    # Keep the existing token valid across the password change.
    assert auth_client.get("/api/auth/me").status_code == 200

    try:
        response = auth_client.post(
            "/api/auth/change_password",
            json={"old_password": TEST_ADMIN_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 200
        assert response.json() == {"ok": True}

        # Old password is now rejected at login.
        login = TestClient(auth_client.app).post(
            "/api/auth/login", json={"password": TEST_ADMIN_PASSWORD}
        )
        assert login.status_code == 401

        # New password is accepted at login.
        login = TestClient(auth_client.app).post(
            "/api/auth/login", json={"password": NEW_PASSWORD}
        )
        assert login.status_code == 200

        # Existing token stays valid after the password change.
        assert auth_client.get("/api/auth/me").status_code == 200
    finally:
        # Restore the shared admin password for the rest of the test session.
        restore = TestClient(auth_client.app).post(
            "/api/auth/login", json={"password": NEW_PASSWORD}
        )
        assert restore.status_code == 200
        restore_token = restore.json()["token"]
        back = TestClient(auth_client.app).post(
            "/api/auth/change_password",
            headers={"Authorization": f"Bearer {restore_token}"},
            json={"old_password": NEW_PASSWORD, "new_password": TEST_ADMIN_PASSWORD},
        )
        assert back.status_code == 200


async def test_logout_revokes_token(auth_client) -> None:
    """logout revokes the current token; later requests are 401."""
    response = auth_client.post("/api/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert auth_client.get("/api/auth/me").status_code == 401


async def test_expired_token_is_rejected(client) -> None:
    """An AuthToken row whose expires_at is in the past must not authenticate."""
    raw_token = "expired-test-token-value"
    from app.db import async_session

    async with async_session() as session:
        session.add(
            AuthToken(
                token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
                username="admin",
                expires_at=utc_now() - timedelta(hours=1),
            )
        )
        await session.commit()

    response = client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {raw_token}"}
    )
    assert response.status_code == 401


async def test_sse_with_garbage_token_is_401(client) -> None:
    """/events rejects an invalid ?token= query parameter."""
    response = client.get("/events", params={"token": "garbage"})
    assert response.status_code == 401


async def test_sse_auth_accepts_token_query_param(auth_token) -> None:
    """require_auth_sse falls back to the ?token= query parameter.

    The live stream is intentionally not opened over HTTP: the SSE generator
    runs forever and TestClient would hang. The dependency is unit-tested with
    a hand-built Request instead.
    """
    from starlette.requests import Request

    from app.dependencies import require_auth_sse
    from app.exceptions import AuthHTTPException

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/events",
        "headers": [],
        "query_string": f"token={auth_token}".encode(),
    }
    context = await require_auth_sse(Request(scope, receive=None))
    assert context.username == "admin"

    bad_scope = dict(scope, query_string=b"token=garbage")
    with pytest.raises(AuthHTTPException):
        await require_auth_sse(Request(bad_scope, receive=None))


@pytest.fixture
async def isolated_session():
    """Yield a session on a fresh in-memory database (no admin user present)."""
    test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(test_engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await test_engine.dispose()


async def test_bootstrap_admin_generates_password(isolated_session) -> None:
    """With no ADMIN_PASSWORD, bootstrap creates admin flagged must-change."""
    was_created, generated = await auth_service.bootstrap_admin(isolated_session, None)
    assert was_created is True
    assert generated  # non-empty generated password
    user = await auth_service.get_user(isolated_session)
    assert user is not None
    assert user.username == "admin"
    assert user.must_change_password is True
    assert auth_service.verify_password(generated, user.password_hash, user.salt)


async def test_bootstrap_admin_with_configured_password(isolated_session) -> None:
    """With ADMIN_PASSWORD set, bootstrap creates admin without must-change."""
    was_created, generated = await auth_service.bootstrap_admin(
        isolated_session, TEST_ADMIN_PASSWORD
    )
    assert was_created is True
    assert generated is None
    user = await auth_service.get_user(isolated_session)
    assert user is not None
    assert user.must_change_password is False
    assert auth_service.verify_password(TEST_ADMIN_PASSWORD, user.password_hash, user.salt)


async def test_bootstrap_admin_skips_when_user_exists(isolated_session) -> None:
    """Bootstrap is a no-op once the admin user already exists."""
    await auth_service.bootstrap_admin(isolated_session, TEST_ADMIN_PASSWORD)
    was_created, generated = await auth_service.bootstrap_admin(
        isolated_session, "another-password"
    )
    assert was_created is False
    assert generated is None
    # Password unchanged: original still verifies.
    user = await auth_service.get_user(isolated_session)
    assert user is not None
    assert isinstance(user, User)
    assert auth_service.verify_password(TEST_ADMIN_PASSWORD, user.password_hash, user.salt)
