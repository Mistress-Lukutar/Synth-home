"""SQLAlchemy database models for ZigbeeHUB WebUI."""

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DeviceAlias(Base):
    __tablename__ = "device_aliases"

    ieee_addr: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class Device(Base):
    __tablename__ = "devices"

    ieee_addr: Mapped[str] = mapped_column(String(32), primary_key=True)
    network_addr: Mapped[str | None] = mapped_column(String(8), nullable=True)
    endpoints: Mapped[list | None] = mapped_column(JSON, nullable=True)
    state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    online: Mapped[bool] = mapped_column(Boolean, default=True)
    last_command: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_seen: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class Panel(Base):
    """Customizable dashboard panel."""

    __tablename__ = "panels"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)
    collapsed: Mapped[bool] = mapped_column(Boolean, default=False)
    layout: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # "graph" = node-graph widgets, "devices" = a single device card.
    panel_type: Mapped[str] = mapped_column(String(16), default="graph", server_default="graph")
    # For devices panels: the ieee of the device the card renders.
    device_ieee: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class SystemSetting(Base):
    """Generic key-value store for application runtime settings."""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(String(512), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class NodeGraph(Base):
    """Node graph linked 1:1 to a panel."""

    __tablename__ = "node_graphs"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id", ondelete="CASCADE"), unique=True)
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class GraphNode(Base):
    """A node inside a node graph."""

    __tablename__ = "graph_nodes"

    graph_id: Mapped[int] = mapped_column(
        ForeignKey("node_graphs.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    pos_x: Mapped[float] = mapped_column(default=0.0)
    pos_y: Mapped[float] = mapped_column(default=0.0)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class GraphConnection(Base):
    """Connection between two graph nodes."""

    __tablename__ = "graph_connections"

    graph_id: Mapped[int] = mapped_column(
        ForeignKey("node_graphs.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_node_id: Mapped[str] = mapped_column(String(32), nullable=False)
    source_output: Mapped[str] = mapped_column(String(64), nullable=False)
    target_node_id: Mapped[str] = mapped_column(String(32), nullable=False)
    target_input: Mapped[str] = mapped_column(String(64), nullable=False)


class User(Base):
    """Single admin user account."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    salt: Mapped[str] = mapped_column(String(64), nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class AuthToken(Base):
    """Bearer session token (only the sha256 hash is stored)."""

    __tablename__ = "auth_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class Group(Base):
    """Zigbee group: a named 16-bit address; members live in group_members."""

    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class GroupMember(Base):
    """Group membership row linking one group to one device ieee."""

    __tablename__ = "group_members"

    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), primary_key=True)
    ieee: Mapped[str] = mapped_column(String(32), primary_key=True)


class ApiKey(Base):
    """Encrypted API key referenced by network commands as ${NAME}.

    ``value_encrypted`` holds a Fernet token; the plaintext never leaves
    the process memory (see services/api_key_store.py).
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    value_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)
