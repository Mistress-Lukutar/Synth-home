"""File: auth.py
Brief: Authentication router: password login (throttled), current-user info,
    password change and logout. POST /api/auth/login is the only /api route
    exempt from bearer-token authentication.
Author: Mistress-Lukutar
Date: 2026-12-23
Version: v1.0.0
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.db import async_session
from app.dependencies import AuthContext, require_auth
from app.exceptions import AuthHTTPException
from app.services import auth_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    """Login request body (single admin — password only)."""

    password: str


class ChangePasswordBody(BaseModel):
    """Password change request body."""

    old_password: str
    new_password: str


@router.post("/login")
async def login(body: LoginBody, request: Request) -> dict:
    """Authenticate the admin with a password and issue a bearer token.

    Args:
        body: Login request body containing the password.
        request: Current request (client IP for throttling, app state for the
            shared LoginThrottle).

    Returns:
        Dict with ``token``, ``username`` and ``must_change_password``.

    Raises:
        HTTPException: 401 on wrong password, 429 when throttled.
    """
    throttle = request.app.state.login_throttle
    client_ip = request.client.host if request.client else "unknown"
    if throttle.is_throttled(client_ip):
        raise AuthHTTPException(status_code=429, detail="Too many failed attempts, try again later")

    async with async_session() as session:
        user = await auth_service.get_user(session)
        if user is None or not auth_service.verify_password(
            body.password, user.password_hash, user.salt
        ):
            throttle.record_failure(client_ip)
            raise AuthHTTPException(status_code=401, detail="Invalid password")
        throttle.reset(client_ip)
        token = await auth_service.create_token(session, user.username)
        must_change_password = user.must_change_password

    return {
        "token": token,
        "username": user.username,
        "must_change_password": must_change_password,
    }


@router.get("/me")
async def me(user: Annotated[AuthContext, Depends(require_auth)]) -> dict:
    """Return the authenticated admin's username and change flag.

    Args:
        user: Authenticated user context from the bearer token.

    Returns:
        Dict with ``username`` and ``must_change_password``.
    """
    return {"username": user.username, "must_change_password": user.must_change_password}


@router.post("/change_password")
async def change_password(
    body: ChangePasswordBody,
    user: Annotated[AuthContext, Depends(require_auth)],
) -> dict:
    """Change the admin password; existing tokens stay valid.

    Args:
        body: Old and new passwords.
        user: Authenticated user context from the bearer token.

    Returns:
        Dict ``{"ok": true}`` on success.

    Raises:
        HTTPException: 401 when the old password is wrong, 400 when the new
            password is shorter than 8 characters.
    """
    async with async_session() as session:
        db_user = await auth_service.get_user(session)
        if db_user is None or not auth_service.verify_password(
            body.old_password, db_user.password_hash, db_user.salt
        ):
            raise AuthHTTPException(status_code=401, detail="Invalid password")
        if len(body.new_password) < auth_service.MIN_PASSWORD_LENGTH:
            raise AuthHTTPException(status_code=400, detail="Password too short")
        db_user.password_hash, db_user.salt = auth_service.hash_password(body.new_password)
        db_user.must_change_password = False
        await session.commit()

    logger.info("admin_password_changed")
    return {"ok": True}


@router.post("/logout")
async def logout(user: Annotated[AuthContext, Depends(require_auth)]) -> dict:
    """Revoke the current bearer token.

    Args:
        user: Authenticated user context; its token is revoked.

    Returns:
        Dict ``{"ok": true}``.
    """
    async with async_session() as session:
        await auth_service.revoke_token(session, user.token)
    return {"ok": True}
