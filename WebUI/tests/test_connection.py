'''
File:   test_connection.py
Brief:  Tests for the connection router (MQTT broker based).
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.2.0
'''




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


def test_hub_stats_endpoint(auth_client):
    response = auth_client.get("/api/hub/stats")
    assert response.status_code == 200
    data = response.json()
    for key in (
        "cpu_percent",
        "load_avg",
        "cores",
        "ram_total_mb",
        "disk_free_mb",
        "temps",
        "uptime_s",
    ):
        assert key in data