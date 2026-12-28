"""Tests for the network_request node executor (curl-like command)."""

from types import SimpleNamespace

import httpx
import pytest

from app.services.api_key_store import ApiKeyNotFound, api_key_store
from app.services.node_executors import network as network_mod
from app.services.node_executors.base import NODE_EXECUTORS
from app.services.node_executors.network import (
    CommandParseError,
    parse_command,
    parse_mac,
)
from app.services.node_registry import create_node_registry


@pytest.fixture
async def clean_keys():
    """Remove any API keys created during a test."""
    yield
    for name in api_key_store.list_names():
        try:
            await api_key_store.delete(name)
        except ApiKeyNotFound:
            pass


def _mock_client(monkeypatch, handler):
    """Swap the executor's client factory for one backed by MockTransport."""

    def _build(timeout, follow_redirects, verify):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(network_mod, "_build_client", _build)


# ---------------------------------------------------------------------------
# Command parsing
# ---------------------------------------------------------------------------


def test_parse_full_command():
    parsed = parse_command(
        'curl -X POST http://192.168.1.50/api -H "Authorization: Bearer ${KEY}" '
        "-d '{\"on\": true}' -m 5 -L"
    )
    assert parsed.method == "POST"
    assert parsed.url == "http://192.168.1.50/api"
    assert parsed.headers == {"Authorization": "Bearer ${KEY}"}
    assert parsed.data_parts == ['{"on": true}']
    assert parsed.timeout_s == 5.0
    assert parsed.follow_redirects is True


def test_parse_without_curl_prefix_and_quoting():
    parsed = parse_command("http://x/y -H 'X-A: 1'")
    assert parsed.url == "http://x/y"
    assert parsed.method == "GET"
    assert parsed.headers == {"X-A": "1"}


def test_parse_multiple_data_concatenated():
    parsed = parse_command("curl -d a=1 -d b=2 http://x")
    assert parsed.data_parts == ["a=1", "b=2"]


def test_parse_auth_and_insecure():
    parsed = parse_command("curl -u user:pass -k http://x")
    assert parsed.auth == ("user", "pass")
    assert parsed.insecure is True


def test_parse_unknown_option_rejected():
    with pytest.raises(CommandParseError):
        parse_command("curl --proxy http://evil http://x")


def test_parse_missing_url_rejected():
    with pytest.raises(CommandParseError):
        parse_command("curl -X POST")


def test_parse_malformed_header_rejected():
    with pytest.raises(CommandParseError):
        parse_command('curl -H "no-colon" http://x')


# ---------------------------------------------------------------------------
# Executor behaviour
# ---------------------------------------------------------------------------


async def test_executor_success(monkeypatch, clean_keys):
    _mock_client(monkeypatch, lambda req: httpx.Response(200, text="OK"))
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": "curl http://dev/status", "timeout_s": 5})
    result = await executor.execute(None, node, {})
    assert result == {"response": "OK", "ok": True, "status_code": 200, "done": True}


async def test_executor_http_error_status(monkeypatch, clean_keys):
    _mock_client(monkeypatch, lambda req: httpx.Response(404, text="nope"))
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": "curl http://dev/status"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert result["status_code"] == 404
    assert result["response"] == "nope"


async def test_executor_transport_error(monkeypatch, clean_keys):
    def _fail(req):
        raise httpx.ConnectError("refused", request=req)

    _mock_client(monkeypatch, _fail)
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": "curl http://dev/status"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert result["status_code"] == 0
    assert "ConnectError" in result["response"]


async def test_executor_empty_command(clean_keys):
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": ""})
    result = await executor.execute(None, node, {})
    assert result == {"response": "", "ok": False, "status_code": 0, "done": True}


async def test_executor_bad_command(clean_keys):
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": "curl --proxy x http://y"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert result["response"].startswith("Command error:")


async def test_executor_substitutes_api_key(monkeypatch, clean_keys):
    await api_key_store.create("TEST_NET_KEY", "top-secret")
    seen = {}

    def _capture(req):
        seen["auth"] = req.headers.get("Authorization")
        seen["url"] = str(req.url)
        return httpx.Response(200, text="ok")

    _mock_client(monkeypatch, _capture)
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(
        data={
            "command": 'curl -H "Authorization: Bearer ${TEST_NET_KEY}" '
            "http://dev/api?key=${TEST_NET_KEY}"
        }
    )
    result = await executor.execute(None, node, {})
    assert result["ok"] is True
    assert seen["auth"] == "Bearer top-secret"
    assert seen["url"] == "http://dev/api?key=top-secret"


async def test_executor_unknown_api_key(clean_keys):
    executor = NODE_EXECUTORS["network_request"]
    node = SimpleNamespace(data={"command": "curl -H 'k: ${NO_SUCH_KEY}' http://x"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert result["status_code"] == 0
    assert "NO_SUCH_KEY" in result["response"]


def test_node_registered_in_registry():
    registry = create_node_registry()
    meta = registry.get("network_request")
    assert meta is not None
    assert meta.category == "network"
    assert {o.name for o in meta.outputs} == {"response", "ok", "status_code", "done"}
    assert {f.name for f in meta.config_fields} == {"command", "timeout_s"}
    wol = registry.get("network_wol")
    assert wol is not None
    assert {o.name for o in wol.outputs} == {"ok", "response"}
    b2t = registry.get("bool_to_text")
    assert b2t is not None
    assert {o.name for o in b2t.outputs} == {"text"}


# ---------------------------------------------------------------------------
# Wake-on-LAN node
# ---------------------------------------------------------------------------


def test_parse_mac_notations():
    expected = bytes.fromhex("a0b339ef5745")
    assert parse_mac("a0:b3:39:ef:57:45") == expected
    assert parse_mac("A0-B3-39-EF-57-45") == expected
    assert parse_mac("a0 b3 39 ef 57 45") == expected
    assert parse_mac("a0b339ef5745") == expected


def test_parse_mac_invalid():
    with pytest.raises(ValueError):
        parse_mac("zz:zz")
    with pytest.raises(ValueError):
        parse_mac("")


async def test_wol_executor_sends_packet(monkeypatch):
    sent: dict = {}

    def _capture(mac, port):
        sent["mac"] = mac
        sent["port"] = port

    monkeypatch.setattr(network_mod, "_send_magic_packet", _capture)
    executor = NODE_EXECUTORS["network_wol"]
    node = SimpleNamespace(data={"mac": "a0:b3:39:ef:57:45", "port": 9})
    result = await executor.execute(None, node, {})
    assert result["ok"] is True
    assert sent == {"mac": bytes.fromhex("a0b339ef5745"), "port": 9}


async def test_wol_executor_invalid_mac():
    executor = NODE_EXECUTORS["network_wol"]
    node = SimpleNamespace(data={"mac": "bad-mac"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert "Invalid MAC" in result["response"]


async def test_wol_executor_send_error(monkeypatch):
    def _fail(mac, port):
        raise OSError("network down")

    monkeypatch.setattr(network_mod, "_send_magic_packet", _fail)
    executor = NODE_EXECUTORS["network_wol"]
    node = SimpleNamespace(data={"mac": "a0:b3:39:ef:57:45"})
    result = await executor.execute(None, node, {})
    assert result["ok"] is False
    assert "OSError" in result["response"]


# ---------------------------------------------------------------------------
# bool_to_text node
# ---------------------------------------------------------------------------


async def test_bool_to_text_maps_both_branches():
    executor = NODE_EXECUTORS["bool_to_text"]
    node = SimpleNamespace(data={"true_text": "Online", "false_text": "Offline"})
    assert (await executor.execute(None, node, {"value": True}))["text"] == "Online"
    assert (await executor.execute(None, node, {"value": False}))["text"] == "Offline"
    # Defaults when the texts are not configured.
    node_plain = SimpleNamespace(data={})
    assert (await executor.execute(None, node_plain, {"value": True}))["text"] == "true"
