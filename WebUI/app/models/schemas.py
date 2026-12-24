"""Pydantic request/response models for the ZigbeeHUB WebUI."""

from pydantic import BaseModel, Field


class ConnectRequest(BaseModel):
    port: str = Field(
        ..., min_length=1, description="MQTT broker URL (e.g. mqtt://127.0.0.1:1883)"
    )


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
    name: str = Field(..., min_length=1)


class DeviceResponse(BaseModel):
    ieee: str
    name: str | None = None
    endpoints: list | None = None
    state: dict | None = None
    online: bool = True


class PortsResponse(BaseModel):
    ports: list[str]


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
