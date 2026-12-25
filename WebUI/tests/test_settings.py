'''
File:   test_settings.py
Brief:  Settings router: transition default roundtrip through SystemSetting.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.1.0
'''


def test_settings_roundtrip(auth_client):
    r = auth_client.get("/api/settings")
    assert r.status_code == 200
    assert "transition_seconds" in r.json()

    r = auth_client.put("/api/settings", json={"transition_seconds": 0.7})
    assert r.status_code == 200
    assert r.json()["transition_seconds"] == 0.7

    r = auth_client.get("/api/settings")
    assert r.json()["transition_seconds"] == 0.7

    auth_client.put("/api/settings", json={"transition_seconds": 0.5})


def test_settings_rejects_out_of_range(auth_client):
    r = auth_client.put("/api/settings", json={"transition_seconds": 99})
    assert r.status_code == 422