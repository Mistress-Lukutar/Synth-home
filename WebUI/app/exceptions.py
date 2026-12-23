"""Custom exceptions and exception handlers for the ZigbeeHUB WebUI."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class HubError(Exception):
    """Base exception for hub-related errors."""

    def __init__(self, message: str = "Hub error") -> None:
        self.message = message
        super().__init__(self.message)


class HubConnectionError(HubError):
    """Raised when connection to the hub fails."""

    def __init__(self, message: str = "Not connected to hub") -> None:
        super().__init__(message)


class HubCommandError(HubError):
    """Raised when a command to the hub fails."""

    def __init__(self, message: str = "Command failed") -> None:
        super().__init__(message)


class AuthHTTPException(HTTPException):
    """Auth failure that keeps the standard ``{"detail": ...}`` response shape.

    The generic StarletteHTTPException handler below wraps every HTTPException
    in the ``{"success": false, "error": ...}`` envelope; auth responses must
    use the ``detail`` shape instead, so they are raised as this subclass and
    handled by a dedicated handler.
    """

    def __init__(self, status_code: int, detail: str) -> None:
        """Initialize with an HTTP status code and detail message."""
        super().__init__(status_code=status_code, detail=detail)


def setup_exception_handlers(app: FastAPI) -> None:
    """Register exception handlers on the FastAPI application."""

    @app.exception_handler(AuthHTTPException)
    async def auth_exception_handler(
        request: Request, exc: AuthHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
        )

    @app.exception_handler(HubConnectionError)
    async def hub_connection_error_handler(
        request: Request, exc: HubConnectionError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"success": False, "error": exc.message},
        )

    @app.exception_handler(HubCommandError)
    async def hub_command_error_handler(
        request: Request, exc: HubCommandError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"success": False, "error": exc.message},
        )

    @app.exception_handler(HubError)
    async def hub_error_handler(request: Request, exc: HubError) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": exc.message},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "error": exc.detail},
        )
