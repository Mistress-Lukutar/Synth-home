"""FastAPI dependency injection helpers."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import async_session
from app.exceptions import AuthHTTPException
from app.services import auth_service
from app.services.event_bus import EventBus
from app.services.hub_service import HubService


async def get_db() -> AsyncSession:
    async with async_session() as session:
        yield session


def get_event_bus(request: Request) -> EventBus:
    """Retrieve the global EventBus from application state."""
    return request.app.state.event_bus


def get_hub_service(request: Request) -> HubService:
    """Retrieve the shared HubService from application state."""
    return request.app.state.hub_service


def get_panel_state_service(request: Request):
    """Retrieve the PanelStateService from application state."""
    return request.app.state.panel_state_service


def get_graph_executor(request: Request):
    """Retrieve the GraphExecutor from application state."""
    return request.app.state.graph_executor


def get_panel_trigger_service(request: Request):
    """Retrieve the PanelTriggerService from application state."""
    return request.app.state.panel_trigger_service


def require_connection(service: Annotated[HubService, Depends(get_hub_service)]) -> HubService:
    """Dependency that raises HTTP 400 if the hub is not connected."""
    if not service.is_connected():
        raise HTTPException(status_code=400, detail="Not connected to hub")
    return service


@dataclass(frozen=True)
class AuthContext:
    """Authenticated user context attached to a request."""

    username: str
    token: str
    must_change_password: bool


def _extract_bearer_token(request: Request) -> str | None:
    """Extract the raw bearer token from the Authorization header, if any."""
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        token = header[len("bearer ") :].strip()
        if token:
            return token
    return None


async def _resolve_auth(token: str | None) -> AuthContext:
    """Resolve a raw token to an AuthContext or raise HTTP 401.

    Args:
        token: Raw bearer token; None means "not provided".

    Raises:
        HTTPException: 401 when the token is missing, unknown or expired.

    Returns:
        The authenticated user context.
    """
    if token is None:
        raise AuthHTTPException(status_code=401, detail="Not authenticated")
    async with async_session() as session:
        user = await auth_service.resolve_token(session, token)
    if user is None:
        raise AuthHTTPException(status_code=401, detail="Not authenticated")
    return AuthContext(
        username=user.username,
        token=token,
        must_change_password=user.must_change_password,
    )


async def require_auth(request: Request) -> AuthContext:
    """Dependency: require a valid bearer token in the Authorization header.

    Args:
        request: Current request.

    Raises:
        HTTPException: 401 when the token is missing, invalid or expired.

    Returns:
        The authenticated user context.
    """
    return await _resolve_auth(_extract_bearer_token(request))


async def require_auth_sse(request: Request) -> AuthContext:
    """Dependency for SSE: bearer header first, then ``?token=`` query fallback.

    EventSource cannot send headers, so the raw token may be passed as a
    query parameter; the Authorization header takes precedence.

    Args:
        request: Current request.

    Raises:
        HTTPException: 401 when no valid token is found.

    Returns:
        The authenticated user context.
    """
    token = _extract_bearer_token(request)
    if token is None:
        token = request.query_params.get("token") or None
    return await _resolve_auth(token)
