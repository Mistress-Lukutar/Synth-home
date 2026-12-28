"""
File:   api_key_store.py
Brief:  Encrypted API key store: Fernet-encrypted values in the database,
        a generated key file on disk, an in-memory plaintext cache and
        ${NAME} placeholder substitution for node commands.
Author: Mistress-Lukutar
Date:   2026-12-28
Version: v1.0.0
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import structlog
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from app.config import get_settings
from app.db import async_session
from app.models.db_models import ApiKey

logger = structlog.get_logger(__name__)

# Placeholder syntax accepted inside node commands: ${KEY_NAME}.
PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]{0,63})\}")
# Key names must double as placeholders, so they stay identifier-like.
KEY_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# Upper bound for a plaintext secret value (matches the API schema).
MAX_VALUE_LEN = 4096


class ApiKeyStoreError(Exception):
    """Base exception for API key store failures."""


class ApiKeyNotFound(ApiKeyStoreError):
    """Raised when a key name does not exist."""


class ApiKeyDuplicate(ApiKeyStoreError):
    """Raised when creating a key whose name is already taken."""


class UnknownApiKey(ApiKeyStoreError):
    """Raised when a command references keys that are not stored."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        super().__init__(f"unknown API key(s): {', '.join(names)}")


class ApiKeyStore:
    """Encrypted API key storage with an in-memory plaintext cache.

    Values are encrypted with Fernet before they touch the database. The
    Fernet key lives in a standalone file (generated on first use, mode
    0600 on POSIX) so a database leak alone does not expose the secrets.
    """

    def __init__(self, key_file: Path | None = None) -> None:
        self._key_file = key_file
        self._fernet: Fernet | None = None
        self._cache: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Crypto
    # ------------------------------------------------------------------

    def _key_file_path(self) -> Path:
        """Resolve the Fernet key file path from the configured setting."""
        if self._key_file is not None:
            return self._key_file
        return Path(get_settings().secret_key_file)

    def _fernet_instance(self) -> Fernet:
        """Return the Fernet instance, loading or generating the key file."""
        if self._fernet is not None:
            return self._fernet
        path = self._key_file_path()
        if path.exists():
            raw = path.read_bytes().strip()
        else:
            raw = Fernet.generate_key()
            path.write_bytes(raw)
            # Best effort: keep the key owner-only where POSIX supports it.
            try:
                os.chmod(path, 0o600)
            except OSError:
                logger.warning("secret_key_chmod_failed", path=str(path))
            logger.info("secret_key_generated", path=str(path))
        self._fernet = Fernet(raw)
        return self._fernet

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext secret into a Fernet token."""
        return self._fernet_instance().encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        """Decrypt a Fernet token back into the plaintext secret.

        Raises:
            ApiKeyStoreError: If the token cannot be decrypted (e.g. the key
                file was replaced).
        """
        try:
            return self._fernet_instance().decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ApiKeyStoreError("cannot decrypt API key value") from exc

    # ------------------------------------------------------------------
    # Persistence + cache
    # ------------------------------------------------------------------

    async def load_all(self) -> None:
        """Load every stored key into the cache (called once at startup)."""
        self._cache.clear()
        try:
            async with async_session() as db:
                result = await db.execute(select(ApiKey).order_by(ApiKey.name))
                rows = result.scalars().all()
        except Exception:  # a broken table must not block startup
            logger.exception("api_key_load_failed")
            return
        for row in rows:
            try:
                self._cache[row.name] = self.decrypt(row.value_encrypted)
            except ApiKeyStoreError:
                logger.warning("api_key_decrypt_skipped", name=row.name)
        logger.info("api_keys_loaded", count=len(self._cache))

    async def create(self, name: str, value: str, description: str | None = None) -> None:
        """Store a new encrypted key.

        Raises:
            ApiKeyDuplicate: If *name* is already taken.
        """
        async with async_session() as db:
            existing = await db.execute(select(ApiKey).where(ApiKey.name == name))
            if existing.scalar_one_or_none() is not None:
                raise ApiKeyDuplicate(name)
            db.add(
                ApiKey(
                    name=name,
                    value_encrypted=self.encrypt(value),
                    description=description,
                )
            )
            await db.commit()
        self._cache[name] = value
        logger.info("api_key_created", name=name)

    async def update(
        self,
        name: str,
        value: str | None = None,
        description: str | None = None,
    ) -> None:
        """Replace the value and/or description of an existing key.

        Raises:
            ApiKeyNotFound: If *name* does not exist.
        """
        async with async_session() as db:
            result = await db.execute(select(ApiKey).where(ApiKey.name == name))
            row = result.scalar_one_or_none()
            if row is None:
                raise ApiKeyNotFound(name)
            if value is not None:
                row.value_encrypted = self.encrypt(value)
                self._cache[name] = value
            if description is not None:
                row.description = description
            await db.commit()
        logger.info("api_key_updated", name=name)

    async def delete(self, name: str) -> None:
        """Remove a key from the database and the cache.

        Raises:
            ApiKeyNotFound: If *name* does not exist.
        """
        async with async_session() as db:
            result = await db.execute(select(ApiKey).where(ApiKey.name == name))
            row = result.scalar_one_or_none()
            if row is None:
                raise ApiKeyNotFound(name)
            await db.delete(row)
            await db.commit()
        self._cache.pop(name, None)
        logger.info("api_key_deleted", name=name)

    def get(self, name: str) -> str | None:
        """Return the cached plaintext value for *name*, or None."""
        return self._cache.get(name)

    def list_names(self) -> list[str]:
        """Return the sorted names of all cached keys."""
        return sorted(self._cache)

    # ------------------------------------------------------------------
    # Substitution
    # ------------------------------------------------------------------

    def substitute(self, template: str) -> str:
        """Replace every ${NAME} placeholder with the stored secret.

        Args:
            template: Command text containing optional placeholders.

        Returns:
            The template with all known placeholders substituted.

        Raises:
            UnknownApiKey: If any referenced name is not stored. The error
                carries every unknown name at once, never the secret values.
        """
        unknown: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            name = match.group(1)
            value = self._cache.get(name)
            if value is None:
                unknown.append(name)
                return match.group(0)
            return value

        result = PLACEHOLDER_RE.sub(_replace, template)
        if unknown:
            raise UnknownApiKey(unknown)
        return result


# Process-wide singleton shared by the router and the node executors.
api_key_store = ApiKeyStore()
