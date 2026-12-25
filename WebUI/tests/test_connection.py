'''
File:   test_connection.py
Brief:  Tests for the connection router (MQTT broker based).
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.2.0
'''


def test_list_ports_returns_broker(auth_client):
    response = auth_client.get("/api/ports")
    assert response.status_code == 200
    data = response.json()
    assert "ports" in data
    assert isinstance(data["ports"], list)
    # The test env blanks Z2M_MQTT_SERVER (no broker); production returns one.
    for port in data["ports"]:
        assert port.startswith("mqtt")


def test_status_when_disconnected(auth_client):
    response = auth_client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert data["connected"] is False
    assert data["port"] is None


def test_hub_info_endpoint(auth_client):
    response = auth_client.get("/api/hub")
    assert response.status_code == 200
    data = response.json()
    for key in ("connected", "broker", "z2m_version", "permit_join", "uptime_s", "channel"):
        assert key in data