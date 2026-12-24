"""File: test_custom_widgets.py
Brief: Tests for the custom widget system: manifest validation, package store
    (scan/zip import/uninstall), registry sync, the generic widget executor and
    the /api/custom_widgets REST surface.
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import get_settings
from app.main import create_app
from app.models.widget_schemas import WidgetManifest
from app.services.custom_widget_store import (
    CustomWidgetStore,
    WidgetStoreError,
)
from app.services.node_executors.base import NODE_EXECUTORS, ExecutionContext
from app.services.node_executors.custom_widget import (
    CustomWidgetExecutor,
    build_node_meta,
    sync_custom_widgets,
)
from app.services.node_registry import NodeRegistry

# ---------------------------------------------------------------------------
# Manifest validation
# ---------------------------------------------------------------------------

MINIMAL = {
    "format": "zigbeehub.widget",
    "id": "demo",
    "name": "Demo",
    "entry": "widget.js",
}


def test_valid_manifest_defaults():
    m = WidgetManifest.model_validate(MINIMAL)
    assert m.node_type == "custom.demo"
    assert m.node.default_size.w == 22
    assert m.entry == "widget.js"


def test_manifest_rejects_bad_id():
    with pytest.raises(ValidationError):
        WidgetManifest.model_validate({**MINIMAL, "id": "Bad ID"})


def test_manifest_rejects_non_trigger_output():
    bad = {**MINIMAL, "node": {"outputs": [{"name": "x", "label": "X", "type": "float"}]}}
    with pytest.raises(ValidationError):
        WidgetManifest.model_validate(bad)


def test_manifest_rejects_reserved_param():
    bad = {**MINIMAL, "node": {"params": [{"name": "label", "label": "L", "type": "text"}]}}
    with pytest.raises(ValidationError):
        WidgetManifest.model_validate(bad)


def test_manifest_rejects_reserved_trigger_input():
    bad = {**MINIMAL, "node": {"inputs": [{"name": "trigger", "label": "T", "type": "trigger"}]}}
    with pytest.raises(ValidationError):
        WidgetManifest.model_validate(bad)


def test_manifest_rejects_entry_traversal():
    with pytest.raises(ValidationError):
        WidgetManifest.model_validate({**MINIMAL, "entry": "../evil.js"})


# ---------------------------------------------------------------------------
# Node meta projection + registry sync
# ---------------------------------------------------------------------------


def _manifest_with_button() -> WidgetManifest:
    return WidgetManifest.model_validate(
        {
            **MINIMAL,
            "node": {
                "outputs": [{"name": "pressed", "label": "Pressed", "type": "trigger"}],
                "params": [{"name": "title", "label": "Title", "type": "text", "default": "Hi"}],
            },
        }
    )


def test_build_node_meta_prepends_trigger_input():
    meta = build_node_meta(_manifest_with_button())
    assert meta.type == "custom.demo"
    assert meta.category == "custom"
    assert meta.inputs[0].name == "trigger"
    assert [p.name for p in meta.config_fields] == ["title"]


def test_sync_registers_then_unregisters():
    registry = NodeRegistry()
    manifest = _manifest_with_button()

    class _W:
        def __init__(self):
            self.manifest = manifest
            self.node_type = manifest.node_type

    sync_custom_widgets([_W()], registry)
    assert registry.is_known("custom.demo")
    assert "custom.demo" in NODE_EXECUTORS

    sync_custom_widgets([], registry)
    assert not registry.is_known("custom.demo")
    assert "custom.demo" not in NODE_EXECUTORS


# ---------------------------------------------------------------------------
# Store: scan / zip import / traversal guard
# ---------------------------------------------------------------------------


def _write_package(root, pkg_id: str, manifest: dict, entry: str = "widget.js"):
    pkg = root / pkg_id
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "widget.json").write_text(json.dumps(manifest), encoding="utf-8")
    (pkg / entry).write_text("export default {}", encoding="utf-8")
    return pkg


def test_store_scan_loads_valid_and_skips_invalid(tmp_path):
    root = tmp_path / "widgets"
    _write_package(root, "good", {**MINIMAL, "id": "good"})  # id matches dir
    (root / "bad").mkdir()  # no manifest -> skipped
    store = CustomWidgetStore(root)
    found = store.scan()
    assert [w.manifest.id for w in found] == ["good"]


def test_store_install_zip_roundtrip(tmp_path):
    root = tmp_path / "widgets"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("widget.json", json.dumps(MINIMAL))
        z.writestr("widget.js", "export default {}")
    store = CustomWidgetStore(root)
    widget = store.install_zip(buf.getvalue())
    assert widget.manifest.id == "demo"
    assert widget.node_type == "custom.demo"
    assert (root / "demo" / "widget.js").is_file()


def test_store_install_zip_rejects_traversal(tmp_path):
    root = tmp_path / "widgets"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("widget.json", json.dumps(MINIMAL))
        z.writestr("../../escape.js", "x")
    store = CustomWidgetStore(root)
    with pytest.raises(WidgetStoreError):
        store.install_zip(buf.getvalue())


def test_store_install_zip_rejects_bad_suffix(tmp_path):
    root = tmp_path / "widgets"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("widget.json", json.dumps(MINIMAL))
        z.writestr("payload.exe", "x")
    store = CustomWidgetStore(root)
    with pytest.raises(WidgetStoreError):
        store.install_zip(buf.getvalue())


def test_store_uninstall(tmp_path):
    root = tmp_path / "widgets"
    _write_package(root, "demo", MINIMAL)
    store = CustomWidgetStore(root)
    assert store.uninstall("demo") is True
    assert store.uninstall("demo") is False


# ---------------------------------------------------------------------------
# Executor behaviour (value publish + button impulse)
# ---------------------------------------------------------------------------


class _FakeNode:
    def __init__(self, node_id: str):
        self.id = node_id


class _FakePanelState:
    def __init__(self, inputs=None):
        self._inputs = inputs or {}
        self.outputs: dict[str, object] = {}

    def set_output_value(self, panel_id, node_id, value):
        self.outputs[node_id] = value

    def get_input_value(self, panel_id, node_id, default=None):
        return self._inputs.get(node_id, default)


def _ctx(panel_state, triggered=None) -> ExecutionContext:
    return ExecutionContext(
        panel_id=1,
        graph_id=1,
        hub_service=None,
        panel_state_service=panel_state,
        triggered_node_id=triggered,
    )


async def test_executor_publishes_input_values():
    manifest = WidgetManifest.model_validate(
        {**MINIMAL, "node": {"inputs": [{"name": "value", "label": "V", "type": "float"}]}}
    )
    executor = CustomWidgetExecutor(manifest)
    fake = _FakePanelState()
    out = await executor.execute(_ctx(fake), _FakeNode("n1"), {"trigger": True, "value": 42})
    assert out == {}
    assert fake.outputs["_out_n1"] == {"value": 42}


async def test_executor_button_fires_declared_output():
    executor = CustomWidgetExecutor(_manifest_with_button())
    fake = _FakePanelState(inputs={"n1": {"button": "pressed"}})
    out = await executor.execute(_ctx(fake, triggered="n1"), _FakeNode("n1"), {"trigger": True})
    assert out == {"pressed": True}


async def test_executor_rejects_unknown_button():
    executor = CustomWidgetExecutor(_manifest_with_button())
    fake = _FakePanelState(inputs={"n1": {"button": "nope"}})
    out = await executor.execute(_ctx(fake, triggered="n1"), _FakeNode("n1"), {"trigger": True})
    assert out == {}


# ---------------------------------------------------------------------------
# REST API
# ---------------------------------------------------------------------------


@pytest.fixture
def widget_client(tmp_path, monkeypatch):
    """Authenticated client with an isolated temporary widget store."""
    monkeypatch.setenv("WIDGETS_DIR", str(tmp_path / "widgets"))
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        token = c.post("/api/auth/login", json={"password": "test-admin-pass-123"}).json()["token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c
    get_settings.cache_clear()


def _zip_bytes(
    manifest: dict, entry_name: str = "widget.js", entry_body: str = "export default {}"
):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("widget.json", json.dumps(manifest))
        z.writestr(entry_name, entry_body)
    return buf.getvalue()


def test_api_import_list_serve_delete(widget_client):
    manifest = {**MINIMAL, "name": "API Demo"}
    r = widget_client.post(
        "/api/custom_widgets/import",
        files={"file": ("demo.zip", _zip_bytes(manifest), "application/zip")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["node_type"] == "custom.demo"

    lst = widget_client.get("/api/custom_widgets")
    assert lst.status_code == 200
    assert any(w["id"] == "demo" for w in lst.json())

    reg = widget_client.get("/api/nodes/registry")
    assert "custom.demo" in [n["type"] for n in reg.json().get("custom", [])]

    file = widget_client.get("/api/custom_widgets/demo/files/widget.js")
    assert file.status_code == 200
    assert file.headers["content-type"].startswith("text/javascript")

    d = widget_client.delete("/api/custom_widgets/demo")
    assert d.status_code == 200
    assert widget_client.get("/api/custom_widgets").json() == []


def test_api_rejects_bad_zip(widget_client):
    r = widget_client.post(
        "/api/custom_widgets/import",
        files={"file": ("bad.zip", _zip_bytes({**MINIMAL, "id": "BAD"}), "application/zip")},
    )
    assert r.status_code == 400


def test_api_file_traversal_blocked(widget_client):
    widget_client.post(
        "/api/custom_widgets/import",
        files={"file": ("demo.zip", _zip_bytes(MINIMAL), "application/zip")},
    )
    r = widget_client.get("/api/custom_widgets/demo/files/..%2f..%2fmain.py")
    assert r.status_code in (400, 404)
