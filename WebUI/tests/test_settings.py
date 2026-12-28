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
    assert "availability_timeout_min" in r.json()

    r = auth_client.put(
        "/api/settings", json={"transition_seconds": 0.7, "availability_timeout_min": 2}
    )
    assert r.status_code == 200
    assert r.json()["transition_seconds"] == 0.7
    assert r.json()["availability_timeout_min"] == 2

    r = auth_client.get("/api/settings")
    assert r.json()["transition_seconds"] == 0.7
    assert r.json()["availability_timeout_min"] == 2

    # Partial updates keep the other value.
    r = auth_client.put("/api/settings", json={"transition_seconds": 0.5})
    assert r.json()["availability_timeout_min"] == 2
    auth_client.put("/api/settings", json={"availability_timeout_min": 1})


def test_settings_rejects_out_of_range(auth_client):
    r = auth_client.put("/api/settings", json={"transition_seconds": 99})
    assert r.status_code == 422
    r = auth_client.put("/api/settings", json={"availability_timeout_min": 0})
    assert r.status_code == 422


def test_log_settings_roundtrip(auth_client):
    import logging

    r = auth_client.get("/api/settings")
    ls = r.json()["log_settings"]
    assert ls["root_level"] == "INFO"
    assert ls["node_default_level"] == "warning"
    assert ls["logger_levels"] == {}

    payload = {
        "root_level": "WARNING",
        "node_default_level": "info",
        "logger_levels": {"app.middleware.logging": "WARNING"},
    }
    r = auth_client.put("/api/settings", json={"log_settings": payload})
    assert r.status_code == 200
    assert r.json()["log_settings"]["root_level"] == "WARNING"

    # Hot-applied to the live logging stack.
    assert logging.getLogger().level == logging.WARNING
    assert logging.getLogger("app.middleware.logging").level == logging.WARNING

    # Persisted across reads; restore defaults for other tests.
    r = auth_client.get("/api/settings")
    assert r.json()["log_settings"]["node_default_level"] == "info"
    r = auth_client.put(
        "/api/settings",
        json={
            "log_settings": {
                "root_level": "INFO",
                "node_default_level": "warning",
                "logger_levels": {},
            }
        },
    )
    assert r.status_code == 200
    assert logging.getLogger().level == logging.INFO
    assert logging.getLogger("app.middleware.logging").level == logging.NOTSET


def test_log_settings_rejects_unknown_logger(auth_client):
    r = auth_client.put(
        "/api/settings", json={"log_settings": {"logger_levels": {"nope.nope": "INFO"}}}
    )
    assert r.status_code == 422
    r = auth_client.put("/api/settings", json={"log_settings": {"root_level": "LOUD"}})
    assert r.status_code == 422