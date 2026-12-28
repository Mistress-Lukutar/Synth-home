"""Tests for the devices router with mocked HubService."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete

from app.db import async_session
from app.exceptions import HubConnectionError
from app.models.db_models import Device, DeviceAlias
from app.repositories.device import DeviceRepository
from app.services.event_bus import EventBus
from app.services.hub_service import HubService


@pytest.fixture
def mock_hub():
    hub = MagicMock(spec=HubService)
    hub.is_connected.return_value = True
    hub.fetch_devices = AsyncMock(
        return_value=[
            {"ieee": "00:11:22:33:44:55:66:77", "name": "Lamp", "endpoint": 1, "online": True}
        ]
    )
    hub.send_command = AsyncMock(return_value={"correlation_id": "abc-123", "status": "queued"})
    return hub


async def _seed_device():
    async with async_session() as session:
        await session.execute(
            delete(DeviceAlias).where(DeviceAlias.ieee_addr == "00:11:22:33:44:55:66:77")
        )
        await session.execute(delete(Device).where(Device.ieee_addr == "00:11:22:33:44:55:66:77"))
        device = Device(
            ieee_addr="00:11:22:33:44:55:66:77",
            network_addr="0x1234",
            online=True,
            endpoints=[{"id": 1}],
        )
        session.add(device)
        alias = DeviceAlias(ieee_addr="00:11:22:33:44:55:66:77", name="Lamp")
        session.add(alias)
        await session.commit()


def test_list_devices(mock_hub, auth_client):
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    client.app.state.hub_service = mock_hub
    response = client.get("/api/devices")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert len(data["devices"]) == 1
    assert data["devices"][0]["ieee"] == "00:11:22:33:44:55:66:77"
    assert data["devices"][0]["name"] == "Lamp"


def test_send_command(mock_hub, auth_client):
    client = auth_client
    client.app.state.hub_service = mock_hub
    response = client.post(
        "/api/devices/00:11:22:33:44:55:66:77/command",
        json={"action": "on", "params": {}},
    )
    assert response.status_code == 202
    data = response.json()
    assert data["correlation_id"] == "abc-123"


def test_rename_device(auth_client):
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    response = client.patch(
        "/api/devices/00:11:22:33:44:55:66:77/rename",
        json={"name": "Living Room Lamp"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["name"] == "Living Room Lamp"
    # Hub is disconnected in tests: alias stored, Z2M sync skipped.
    assert data["synced"] is False


def test_rename_syncs_to_z2m(mock_hub, auth_client):
    mock_hub.device_rename = AsyncMock(return_value={"ok": True})
    auth_client.app.state.hub_service = mock_hub
    response = auth_client.patch(
        "/api/devices/00:11:22:33:44:55:66:77/rename",
        json={"name": "Kitchen Plug"},
    )
    assert response.status_code == 200
    assert response.json()["synced"] is True
    mock_hub.device_rename.assert_awaited_once_with("00:11:22:33:44:55:66:77", "Kitchen Plug")


def test_rename_rejects_z2m_invalid_names(auth_client):
    # Same rules Z2M applies to friendly_name (MQTT topic safety).
    for bad in ("leading/", "/trailing", "hash#tag", "plus+sign", "ends/12", "ctl\x01char", "   "):
        response = auth_client.patch(
            "/api/devices/00:11:22:33:44:55:66:77/rename", json={"name": bad}
        )
        assert response.status_code == 422, bad


@pytest.mark.asyncio
async def test_update_device_state_caches_static_attrs_into_endpoints():
    """Static read_attr values should be written into endpoints JSON for frontend caching."""
    await _seed_device()
    event_bus = EventBus()
    hub = HubService(event_bus=event_bus)

    await hub._state_manager.apply_state_change("00:11:22:33:44:55:66:77", 1, 8, 2, 10)
    await hub._state_manager.apply_state_change("00:11:22:33:44:55:66:77", 1, 8, 3, 254)
    await hub._state_manager.apply_state_change("00:11:22:33:44:55:66:77", 1, 768, 0x400A, 0x1F)
    await hub._state_manager.apply_state_change("00:11:22:33:44:55:66:77", 1, 768, 0x400B, 250)
    await hub._state_manager.apply_state_change("00:11:22:33:44:55:66:77", 1, 768, 0x400C, 454)

    async with async_session() as session:
        from app.repositories.device import DeviceRepository

        repo = DeviceRepository(session)
        device = await repo.get_by_ieee("00:11:22:33:44:55:66:77")
        assert device is not None
        ep = device.endpoints[0]
        assert ep["level_min"] == 10
        assert ep["level_max"] == 254
        # 0x400A bitmap 0x1F: hs | enhanced_hue | color_loop | xy | ct
        assert ep["color_caps"] == {
            "hs": True,
            "enhanced_hue": True,
            "color_loop": True,
            "xy": True,
            "ct": True,
        }
        assert ep["ct_min"] == 250
        assert ep["ct_max"] == 454


def test_delete_device_removes_firmware_entry_and_db_row(auth_client):
    """DELETE should call the firmware remove first, then drop the DB row + alias."""
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    event_bus = EventBus()
    hub = HubService(event_bus=event_bus)
    hub.remove_device = AsyncMock(return_value={"ok": True})
    client.app.state.hub_service = hub

    response = client.delete("/api/devices/00:11:22:33:44:55:66:77")
    assert response.status_code == 200
    assert response.json()["success"] is True
    hub.remove_device.assert_awaited_once_with("00:11:22:33:44:55:66:77")

    async def _assert_gone():
        async with async_session() as session:
            repo = DeviceRepository(session)
            assert await repo.get_by_ieee("00:11:22:33:44:55:66:77") is None

    asyncio.run(_assert_gone())


def test_delete_blocked_when_z2m_refuses_and_knows_device(auth_client):
    """A refused Z2M remove must not drop the DB row (resurrection guard)."""
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    hub = MagicMock(spec=HubService)
    hub.is_connected.return_value = True
    hub.remove_device = AsyncMock(return_value={"ok": False, "status": "error"})
    hub.device_known_to_z2m.return_value = True
    client.app.state.hub_service = hub

    response = client.delete("/api/devices/00:11:22:33:44:55:66:77")
    assert response.status_code == 200
    assert response.json()["success"] is False

    async def _assert_still_there():
        async with async_session() as session:
            repo = DeviceRepository(session)
            assert await repo.get_by_ieee("00:11:22:33:44:55:66:77") is not None

    asyncio.run(_assert_still_there())


def test_delete_allowed_for_local_ghost(auth_client):
    """When Z2M never knew the device, the DB row is cleaned up anyway."""
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    hub = MagicMock(spec=HubService)
    hub.is_connected.return_value = True
    hub.remove_device = AsyncMock(return_value={"ok": False, "status": "not_found"})
    hub.device_known_to_z2m.return_value = False
    client.app.state.hub_service = hub

    response = client.delete("/api/devices/00:11:22:33:44:55:66:77")
    assert response.status_code == 200
    assert response.json()["success"] is True


def test_delete_device_survives_hub_unreachable(auth_client):
    """A disconnected hub must not block the DB cleanup (ghost rows must die)."""
    client = auth_client
    asyncio = pytest.importorskip("asyncio")
    asyncio.run(_seed_device())
    event_bus = EventBus()
    hub = HubService(event_bus=event_bus)
    hub.remove_device = AsyncMock(side_effect=HubConnectionError())
    client.app.state.hub_service = hub

    response = client.delete("/api/devices/00:11:22:33:44:55:66:77")
    assert response.status_code == 200
    assert response.json()["success"] is True

    async def _assert_gone():
        async with async_session() as session:
            repo = DeviceRepository(session)
            assert await repo.get_by_ieee("00:11:22:33:44:55:66:77") is None

    asyncio.run(_assert_gone())
