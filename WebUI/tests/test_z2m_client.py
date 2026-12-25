'''
File:   test_z2m_client.py
Brief:  Unit tests for the Zigbee2MQTT MQTT transport: action mapping,
        state_change synthesis, endpoint mapping and bridge request matching.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.1.0
'''

from __future__ import annotations

import asyncio
import json

from app.services.z2m_client import Z2mClient, _action_to_set_payload


def test_action_mapping():
    import app.services.z2m_client as mod

    mod.set_transition_seconds(0.0)  # base mapping without transition
    assert _action_to_set_payload("on", {}) == {"state": "ON"}
    assert _action_to_set_payload("off", {}) == {"state": "OFF"}
    assert _action_to_set_payload("toggle", {}) == {"state": "TOGGLE"}
    assert _action_to_set_payload("level", {"level": 128}) == {"brightness": 128}
    assert _action_to_set_payload(
        "level", {"level": 128, "with_on_off": True}
    ) == {"brightness": 128, "state": "ON"}
    assert _action_to_set_payload("color", {"hex": "#ff0000"}) == {"color": "#ff0000"}
    assert _action_to_set_payload("color_ct", {"ct": 370}) == {"color_temp": 370}
    assert _action_to_set_payload("reinterview", {}) is None
    mod.set_transition_seconds(0.5)


def test_transition_default_applied():
    import app.services.z2m_client as mod

    mod.set_transition_seconds(0.5)
    assert _action_to_set_payload("color", {"hex": "#ff0000"}) == {
        "color": "#ff0000",
        "transition": 0.5,
    }
    assert _action_to_set_payload("color_ct", {"ct": 370}) == {
        "color_temp": 370,
        "transition": 0.5,
    }
    assert _action_to_set_payload("level", {"level": 128}) == {
        "brightness": 128,
        "transition": 0.5,
    }
    # An explicit per-command transition wins over the default.
    assert _action_to_set_payload("level", {"level": 128, "transition": 2}) == {
        "brightness": 128,
        "transition": 2,
    }
    mod.set_transition_seconds(0.5)


def test_synthesize_color_mode():
    """Z2M color_mode drives the frontend Color/Temperature tab choice."""
    client = Z2mClient()
    changes = client._synthesize_changes({"color_mode": "color_temp", "color_temp": 370}, {})
    pairs = {(c["cluster"], c["attribute"]): c["value"] for c in changes}
    assert pairs[("0x0300", "0x0008")] == 2
    assert pairs[("0x0300", "0x0007")] == 370


def test_synthesize_changes_plug_payload():
    """Real WP-P01D payload must map onto the legacy state keys with units."""
    client = Z2mClient()
    state = {
        "state": "ON",
        "power": 375.72,
        "voltage": 221.69,
        "current": 1.57,
        "energy": 0.01,
        "device_temperature": 34,
        "power_outage_count": 5,
        "linkquality": 76,
        "button_lock": "OFF",
    }
    changes = client._synthesize_changes(state, {})
    by_pair = {(c["cluster"], c["attribute"]): c["value"] for c in changes}
    assert by_pair[("0x0006", "0x0000")] is True
    assert by_pair[("0x0B04", "0x050B")] == 3757.2  # 0.1 W wire units
    assert by_pair[("0x0B04", "0x0505")] == 222
    assert by_pair[("0x0B04", "0x0508")] == 1570  # mA
    assert by_pair[("0x0702", "0x0000")] == 10  # Wh
    assert by_pair[("0xFCC0", "0x0003")] == 34
    assert by_pair[("0xFCC0", "0x0005")] == 6  # +1 offset for the -1 decoder
    assert all(c["endpoint"] == 1 for c in changes)


def test_synthesize_diff_only_changed():
    client = Z2mClient()
    previous = {"state": "ON", "power": 100.0}
    changes = client._synthesize_changes({"state": "ON", "power": 120.0}, previous)
    assert len(changes) == 1
    assert changes[0]["attribute"] == "0x050B"


def test_map_endpoints():
    endpoints = Z2mClient._map_endpoints(
        {
            "1": {
                "bindings": [],
                "clusters": {"input": ["genOnOff", "genLevelCtrl", "unknownCluster"], "output": []},
            },
            "2": {"clusters": {"input": ["analogInput"]}},
        }
    )
    assert endpoints == [{"id": 1, "clusters": [6, 8]}, {"id": 2, "clusters": [12]}]


async def test_bridge_devices_emits_device_list():
    client = Z2mClient()
    received: list[dict] = []
    client.set_on_message(received.append)
    payload = json.dumps(
        [
            {
                "ieee_address": "0xaa",
                "friendly_name": "plug",
                "network_address": "0x1234",
                "type": "Router",
                "endpoints": {"1": {"clusters": {"input": ["genOnOff"]}}},
            },
            {
                # The coordinator entry must never reach the UI device list.
                "ieee_address": "0xbb",
                "friendly_name": "Coordinator",
                "type": "Coordinator",
            },
        ]
    )
    client._handle_bridge_devices(payload)
    assert received[0]["evt"] == "device_list"
    assert [d["ieee_addr"] for d in received[0]["devices"]] == ["0xaa"]
    assert client.get_friendly_name("0xaa") == "plug"
    assert client.get_friendly_name("0xbb") is None


async def test_device_state_emits_state_change():
    client = Z2mClient()
    received: list[dict] = []
    client.set_on_message(received.append)
    client._name_to_ieee["plug"] = "0xaa"
    client._ieee_to_name["0xaa"] = "plug"
    client._handle_device_state("plug", json.dumps({"state": "ON"}))
    assert received[0]["evt"] == "state_change"
    assert received[0]["ieee_addr"] == "0xaa"
    assert received[0]["changes"][0]["cluster"] == "0x0006"


async def test_state_changes_use_primary_endpoint():
    """Devices with non-1 endpoint ids (e.g. Gledopto EP 11) must synthesize
    state under that id so the device card resolves pending and renders."""
    client = Z2mClient()
    received: list[dict] = []
    client.set_on_message(received.append)
    client._handle_bridge_devices(
        json.dumps(
            [
                {
                    "ieee_address": "0xaa",
                    "friendly_name": "strip",
                    "type": "Router",
                    "endpoints": {
                        "11": {"clusters": {"input": ["genOnOff"], "output": ["genOnOff"]}}
                    },
                }
            ]
        )
    )
    client._handle_device_state("strip", json.dumps({"state": "ON"}))
    assert received[-1]["evt"] == "state_change"
    assert received[-1]["changes"][0]["endpoint"] == 11


async def test_availability_maps_to_ping_result():
    client = Z2mClient()
    received: list[dict] = []
    client.set_on_message(received.append)
    client._name_to_ieee["plug"] = "0xaa"
    # Z2M's real payload format: {"state": "online"|"offline"}.
    client._handle_availability("plug", json.dumps({"state": "offline"}))
    assert received[0] == {"evt": "ping_result", "ieee": "0xaa", "online": False}
    client._handle_availability("plug", json.dumps({"state": "online"}))
    assert received[1] == {"evt": "ping_result", "ieee": "0xaa", "online": True}
    # Legacy bool variant still accepted.
    client._handle_availability("plug", json.dumps({"available": False}))
    assert received[2] == {"evt": "ping_result", "ieee": "0xaa", "online": False}


async def test_bridge_response_resolves_transaction():
    client = Z2mClient()
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    client._pending_requests["tx-1"] = future
    client._handle_bridge_response(
        "permit_join", json.dumps({"status": "ok", "transaction": "tx-1"})
    )
    assert future.done()
    assert future.result()["status"] == "ok"