"""Routers package."""

from app.routers.api_keys import router as api_keys
from app.routers.auth import router as auth
from app.routers.connection import router as connection
from app.routers.custom_widgets import router as custom_widgets
from app.routers.devices import router as devices
from app.routers.graphs import router as graphs
from app.routers.groups import router as groups
from app.routers.logs import router as logs
from app.routers.network import router as network
from app.routers.node_registry import router as node_registry
from app.routers.panels import router as panels
from app.routers.settings import router as settings

__all__ = [
    "api_keys",
    "auth",
    "connection",
    "custom_widgets",
    "devices",
    "graphs",
    "groups",
    "logs",
    "network",
    "node_registry",
    "panels",
    "settings",
]
