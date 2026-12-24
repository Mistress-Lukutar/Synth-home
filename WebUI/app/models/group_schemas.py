"""Pydantic schemas for Zigbee groups."""

from pydantic import BaseModel, Field


class GroupCreate(BaseModel):
    """Create a group: address is auto-allocated when omitted."""

    name: str = Field(..., min_length=1, max_length=128)
    address: int | None = Field(default=None, ge=1, le=0xFFFF)
    description: str | None = Field(default=None, max_length=256)
    members: list[str] = Field(default_factory=list)


class GroupUpdate(BaseModel):
    """Partial group update; ``members`` replaces the member set."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    address: int | None = Field(default=None, ge=1, le=0xFFFF)
    description: str | None = Field(default=None, max_length=256)
    members: list[str] | None = None


class GroupOut(BaseModel):
    """Group with its member ieee list."""

    id: int
    name: str
    address: int
    description: str | None = None
    members: list[str] = Field(default_factory=list)