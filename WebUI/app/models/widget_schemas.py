"""File: widget_schemas.py
Brief: Pydantic schemas for custom widget packages: the widget.json manifest
    that describes both the graph node (ports, params) and the design module.
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.node_schemas import NodeConfigField, NodePortMeta

# Package id: lowercase alphanumeric with underscores, must start with a letter.
WIDGET_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# Port and param names follow the same rule (they become graph port ids).
PORT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# Design entry: a relative JS(M) module path inside the package directory.
ENTRY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.m?js$")
# Explicit node type override: custom.<package id>.
NODE_TYPE_RE = re.compile(r"^custom\.[a-z][a-z0-9_]{0,31}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

# Names owned by the platform: the sidebar edits ``label``, the canvas persists
# ``layout``, and ``trigger`` is the reserved flow input every custom node gets.
RESERVED_PARAM_NAMES = frozenset({"label", "layout", "trigger"})

# The flow input automatically prepended to every custom node's input list.
TRIGGER_INPUT_NAME = "trigger"


class WidgetSize(BaseModel):
    """Default widget box in dashboard grid units."""

    w: int = Field(default=22, ge=2, le=200)
    h: int = Field(default=10, ge=2, le=200)


class WidgetNodeMeta(BaseModel):
    """Graph-node half of a custom widget: ports and editable params.

    ``inputs`` are data ports (graph value -> widget); the backend prepends a
    reserved ``trigger`` flow input. ``outputs`` must all be trigger ports —
    they are the widget's buttons. ``params`` reuse NodeConfigField so they
    render as inline config fields on the graph canvas.
    """

    type: str | None = None  # explicit node type override; default custom.<id>
    label: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=256)
    default_size: WidgetSize = Field(default_factory=WidgetSize)
    inputs: list[NodePortMeta] = Field(default_factory=list)
    outputs: list[NodePortMeta] = Field(default_factory=list)
    params: list[NodeConfigField] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_ports_and_params(self) -> WidgetNodeMeta:
        if self.type is not None and not NODE_TYPE_RE.match(self.type):
            raise ValueError(f"node.type must match '{NODE_TYPE_RE.pattern}' or be omitted")
        seen_ports: set[str] = set()
        for port in (*self.inputs, *self.outputs):
            if not PORT_NAME_RE.match(port.name):
                raise ValueError(f"port name '{port.name}' is invalid")
            if port.name in seen_ports:
                raise ValueError(f"duplicate port name '{port.name}'")
            seen_ports.add(port.name)
        for port in self.inputs:
            if port.name == TRIGGER_INPUT_NAME:
                raise ValueError(
                    f"input '{TRIGGER_INPUT_NAME}' is reserved and added automatically"
                )
        for port in self.outputs:
            if port.type != "trigger":
                raise ValueError(
                    f"output '{port.name}' must be of type 'trigger' (widget buttons only)"
                )
        seen_params: set[str] = set()
        for param in self.params:
            if not PORT_NAME_RE.match(param.name):
                raise ValueError(f"param name '{param.name}' is invalid")
            if param.name in seen_params:
                raise ValueError(f"duplicate param name '{param.name}'")
            if param.name in RESERVED_PARAM_NAMES:
                raise ValueError(f"param name '{param.name}' is reserved")
            seen_params.add(param.name)
        return self


class WidgetManifest(BaseModel):
    """Full widget.json manifest: package metadata + graph node descriptor."""

    format: Literal["zigbeehub.widget"]
    format_version: Literal[1] = 1
    id: str
    name: str = Field(..., min_length=1, max_length=64)
    version: str = "1.0.0"
    author: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=256)
    entry: str = "widget.js"
    node: WidgetNodeMeta = Field(default_factory=WidgetNodeMeta)

    @model_validator(mode="after")
    def _check_identity(self) -> WidgetManifest:
        if not WIDGET_ID_RE.match(self.id):
            raise ValueError(f"widget id '{self.id}' does not match '{WIDGET_ID_RE.pattern}'")
        if not VERSION_RE.match(self.version):
            raise ValueError(f"version '{self.version}' must be X.Y.Z")
        if ".." in self.entry or not ENTRY_RE.match(self.entry):
            raise ValueError(f"entry '{self.entry}' must be a relative *.js / *.mjs path")
        return self

    @property
    def node_type(self) -> str:
        """Globally unique graph node type id for this widget."""
        return self.node.type or f"custom.{self.id}"


class WidgetInfo(BaseModel):
    """API projection of an installed widget (manifest + resolved facts)."""

    id: str
    name: str
    version: str
    author: str
    description: str
    entry: str
    entry_mtime: float
    node_type: str
    node_label: str
    node_description: str
    default_size: WidgetSize
    inputs: list[NodePortMeta]
    outputs: list[NodePortMeta]
    params: list[NodeConfigField]
