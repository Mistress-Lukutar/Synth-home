"""File: test_groups.py
Brief: Tests for Zigbee groups: CRUD API, membership sync reporting and
    group-aware graph executors (groupcast via hub service).
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import pytest

from app.services.node_executors.base import ExecutionContext
from app.services.node_executors.device import (
    DeviceSetOnOffExecutor,
    GroupPickerExecutor,
    _resolve_target,
)


@pytest.fixture
def ieee_pair():
    return ["0x0011223344556677", "0x0011223344556688"]


def test_create_list_update_delete_group(auth_client, ieee_pair):
    r = auth_client.post(
        "/api/groups",
        json={"name": "Kitchen", "description": "kitchen lamps", "members": ieee_pair},
    )
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["name"] == "Kitchen"
    assert created["address"] >= 1
    assert created["members"] == ieee_pair
    # Hub is not connected in tests: membership sync reports per-device failures.
    assert set(created["sync"]["failed"].keys()) == set(ieee_pair)

    lst = auth_client.get("/api/groups").json()
    assert any(g["id"] == created["id"] for g in lst)

    # Replace members: one removed, one added, one kept.
    new_members = [ieee_pair[1], "0x0011223344556699"]
    r = auth_client.patch(f"/api/groups/{created['id']}", json={"members": new_members})
    assert r.status_code == 200, r.text
    assert r.json()["members"] == new_members

    r = auth_client.delete(f"/api/groups/{created['id']}")
    assert r.status_code == 200
    assert auth_client.get("/api/groups").json() == []


def test_group_address_unique(auth_client):
    r1 = auth_client.post("/api/groups", json={"name": "A", "address": 7})
    assert r1.status_code == 200
    r2 = auth_client.post("/api/groups", json={"name": "B", "address": 7})
    assert r2.status_code == 400


def test_registry_contains_group_picker(auth_client):
    reg = auth_client.get("/api/nodes/registry").json()
    groups = reg.get("group", [])
    assert any(n["type"] == "group_picker" for n in groups)
    picker = next(n for n in groups if n["type"] == "group_picker")
    assert picker["outputs"][0]["type"] == "device"  # same green port as devices


def test_resolve_target():
    assert _resolve_target({"ieee": "0xaa"}) == ("0xaa", None)
    assert _resolve_target({"group": 5}) == (None, 5)
    assert _resolve_target("group:12") == (None, 12)
    assert _resolve_target("0xbb") == ("0xbb", None)
    assert _resolve_target(None) == (None, None)


class _FakeHub:
    def __init__(self):
        self.group_calls: list[tuple[int, str, dict | None]] = []

    def is_connected(self):
        return True

    async def send_group_command(self, group_id, action, params=None):
        self.group_calls.append((group_id, action, params))
        return {"correlation_id": "corr-x", "status": "pending"}

    async def send_command(self, ieee, action, params=None):
        raise AssertionError("unicast must not be used for group targets")


def _ctx(hub) -> ExecutionContext:
    return ExecutionContext(
        panel_id=1,
        graph_id=1,
        hub_service=hub,
        panel_state_service=None,
        triggered_node_id="n1",
    )


async def test_set_on_off_groupcast():
    hub = _FakeHub()
    executor = DeviceSetOnOffExecutor()
    out = await executor.execute(
        _ctx(hub),
        type("N", (), {"id": "n1", "data": {}})(),
        {"trigger": True, "device": {"group": 5}, "state": True},
    )
    assert out["ack"] is True
    assert hub.group_calls == [(5, "on", None)]


async def test_group_picker_executor():
    executor = GroupPickerExecutor()
    out = await executor.execute(
        _ctx(_FakeHub()),
        type("N", (), {"id": "n2", "data": {"group": "9"}})(),
        {},
    )
    assert out == {"group": {"group": 9, "name": ""}}