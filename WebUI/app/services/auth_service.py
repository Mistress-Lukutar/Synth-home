"""File: auth_service.py
Brief: Single-admin password authentication: PBKDF2 password hashing, bearer
    session tokens (stored hashed), first-run admin bootstrap and a per-IP
    sliding-window login throttle.
Author: Mistress-Lukutar
Date: 2026-12-23
Version: v1.0.0
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import AuthToken, User, utc_now

logger = logging.getLogger(__name__)

PBKDF2_ITERATIONS = 200_000
TOKEN_TTL = timedelta(hours=168)
MAX_FAILED_LOGINS = 5
LOGIN_WINDOW_SECONDS = 300.0
MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> tuple[str, str]:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random salt.

    Args:
        password: Plain-text password to hash.

    Returns:
        Tuple of (password_hash_hex, salt_hex).
    """
    salt = secrets.token_hex(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    ).hex()
    return password_hash, salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    """Verify a plain-text password against a stored hash (constant time).

    Args:
        password: Plain-text password to check.
        password_hash: Stored PBKDF2 hash in hex.
        salt: Stored salt in hex.

    Returns:
        True if the password matches, False otherwise.
    """
    candidate_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    ).hex()
    return hmac.compare_digest(candidate_hash, password_hash)


def _hash_token(token: str) -> str:
    """Return the sha256 hex digest of a raw token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def get_user(session: AsyncSession) -> User | None:
    """Return the single admin user, or None if no user exists.

    Args:
        session: Active database session.

    Returns:
        The admin ``User`` row or None.
    """
    result = await session.execute(select(User).order_by(User.id).limit(1))
    return result.scalar_one_or_none()


async def create_token(session: AsyncSession, username: str) -> str:
    """Create a new bearer token for a user and persist its hash.

    Args:
        session: Active database session.
        username: Username the token is issued to.

    Returns:
        The raw token string (only its sha256 hash is stored).
    """
    token = secrets.token_urlsafe(32)
    record = AuthToken(
        token_hash=_hash_token(token),
        username=username,
        expires_at=utc_now() + TOKEN_TTL,
    )
    session.add(record)
    await session.commit()
    return token


async def resolve_token(session: AsyncSession, token: str) -> User | None:
    """Resolve a raw bearer token to its user.

    Expired token rows are lazily deleted, and expiry is also enforced
    explicitly on the looked-up record so a stale row can never authenticate.

    Args:
        session: Active database session.
        token: Raw token from the client.

    Returns:
        The associated ``User`` or None when unknown/expired.
    """
    await session.execute(delete(AuthToken).where(AuthToken.expires_at < utc_now()))
    await session.commit()
    result = await session.execute(
        select(AuthToken).where(AuthToken.token_hash == _hash_token(token))
    )
    record = result.scalar_one_or_none()
    if record is None:
        return None
    expires_at: datetime = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= utc_now():
        return None
    result = await session.execute(select(User).where(User.username == record.username))
    return result.scalar_one_or_none()


async def revoke_token(session: AsyncSession, token: str) -> None:
    """Delete the stored hash of a raw token (logout).

    Args:
        session: Active database session.
        token: Raw token to revoke. Unknown tokens are ignored.
    """
    await session.execute(delete(AuthToken).where(AuthToken.token_hash == _hash_token(token)))
    await session.commit()


async def bootstrap_admin(
    session: AsyncSession, admin_password: str | None
) -> tuple[bool, str | None]:
    """Create the admin user on first run if no users exist.

    Args:
        session: Active database session.
        admin_password: Configured ADMIN_PASSWORD, or None to generate one.

    Returns:
        Tuple of (was_created, generated_password_for_logging). The generated
        password is only non-None when no ADMIN_PASSWORD was configured.
    """
    existing = await get_user(session)
    if existing is not None:
        return False, None

    generated: str | None = None
    if admin_password:
        password = admin_password
        must_change = False
    else:
        generated = secrets.token_urlsafe(12)
        password = generated
        must_change = True

    password_hash, salt = hash_password(password)
    session.add(
        User(
            username="admin",
            password_hash=password_hash,
            salt=salt,
            must_change_password=must_change,
        )
    )
    await session.commit()
    logger.info("admin_user_bootstrapped (must_change_password=%s)", must_change)
    return True, generated


class LoginThrottle:
    """Sliding-window login throttle keyed by client IP (single process)."""

    def __init__(
        self,
        max_attempts: int = MAX_FAILED_LOGINS,
        window_seconds: float = LOGIN_WINDOW_SECONDS,
    ) -> None:
        """Initialize the throttle.

        Args:
            max_attempts: Failed attempts allowed within the window.
            window_seconds: Sliding window size in seconds.
        """
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def is_throttled(self, client_ip: str) -> bool:
        """Check whether a client IP has exceeded the failed-attempt budget.

        Args:
            client_ip: Client IP address.

        Returns:
            True if the IP is currently throttled.
        """
        cutoff = time.monotonic() - self.window_seconds
        attempts = self._failures[client_ip]
        while attempts and attempts[0] < cutoff:
            attempts.popleft()
        return len(attempts) >= self.max_attempts

    def record_failure(self, client_ip: str) -> None:
        """Record a failed login attempt for a client IP.

        Args:
            client_ip: Client IP address.
        """
        self._failures[client_ip].append(time.monotonic())

    def reset(self, client_ip: str) -> None:
        """Clear the failure window for a client IP (successful login).

        Args:
            client_ip: Client IP address.
        """
        self._failures.pop(client_ip, None)
