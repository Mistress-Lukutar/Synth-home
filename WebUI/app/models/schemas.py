"""Pydantic request/response models for the ZigbeeHUB WebUI."""

import re

from pydantic import BaseModel, Field, field_validator




class CommandRequest(BaseModel):
    action: str = Field(
        default="toggle", description="Command action: on, off, toggle, level, color"
    )
    endpoint: int | None = Field(
        default=None, description="Target endpoint ID (auto-selected if omitted)"
    )
    params: dict = Field(default_factory=dict, description="Additional command parameters")


class PermitJoinRequest(BaseModel):
    duration: int = Field(default=180, ge=1, le=255, description="Permit join duration in seconds")


class RenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)

    @field_validator("name")
    @classmethod
    def _check_z2m_friendly_name(cls, v: str) -> str:
        # Mirrors Zigbee2MQTT's validateFriendlyName: the alias is synced to
        # Z2M as friendly_name, so reject names Z2M would refuse (MQTT topic
        # rules) before storing them.
        v = v.strip()
        if not v:
            raise ValueError("name must be at least 1 char long")
        if v.startswith("/") or v.endswith("/"):
            raise ValueError("name is not allowed to start or end with /")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
            raise ValueError("name is not allowed to contain control characters")
        if re.search(r".*/\d*$", v):
            raise ValueError('name cannot end with a "/digits" segment')
        if "#" in v or "+" in v:
            raise ValueError("MQTT wildcards (+ and #) are not allowed in name")
        return v


class DeviceResponse(BaseModel):
    ieee: str
    name: str | None = None
    endpoints: list | None = None
    state: dict | None = None
    online: bool = True




class ConnectionStatusResponse(BaseModel):
    connected: bool
    port: str | None = None


class DevicesResponse(BaseModel):
    success: bool
    devices: list[DeviceResponse]


class RenameResponse(BaseModel):
    success: bool
    ieee: str
    name: str
    synced: bool = Field(
        default=False, description="True when the alias was mirrored to the Z2M friendly_name"
    )


class ReadAttrRequest(BaseModel):
    endpoint: int | None = None
    cluster: str = Field(..., description="Cluster ID in hex, e.g. 0x0006")
    attribute: str = Field(..., description="Attribute ID in hex, e.g. 0x0000")


class ReadAttrBatchItem(BaseModel):
    ieee: str
    endpoint: int | None = None
    cluster: str
    attribute: str
    # When set, one multi-attribute read_attrs command is sent instead of a
    # per-attribute read_attr command (one ZCL frame per cluster).
    attributes: list[str] | None = None


class CommandResponse(BaseModel):
    correlation_id: str
    status: str = "pending"


class StatusResponse(BaseModel):
    success: bool
    error: str | None = None
    data: dict | None = None
