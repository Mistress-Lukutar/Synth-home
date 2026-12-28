"""
File:   network.py
Brief:  network_request executor: parses a curl-like command line (no
        shell), substitutes ${NAME} API key placeholders and performs the
        HTTP request, emitting response/ok/status_code outputs.
Author: Mistress-Lukutar
Date:   2026-12-28
Version: v1.0.0
"""

from __future__ import annotations

import asyncio
import shlex
import socket
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog

from app.services.api_key_store import UnknownApiKey, api_key_store
from app.services.node_executors.base import (
    ExecutionContext,
    NodeExecutor,
    field_value,
    register_executor,
)

logger = structlog.get_logger(__name__)

# Cap on the response body forwarded to downstream nodes (characters).
MAX_RESPONSE_CHARS = 65536

# curl options that carry a separate value token.
_VALUE_OPTS = {
    "-X": "method",
    "--request": "method",
    "-H": "header",
    "--header": "header",
    "-d": "data",
    "--data": "data",
    "--data-raw": "data",
    "--data-binary": "data",
    "-m": "max_time",
    "--max-time": "max_time",
    "-u": "user",
    "--user": "user",
}

# curl options that are accepted and silently ignored (cosmetic only).
_IGNORED_OPTS = {"-s", "--silent", "-S", "--show-error"}


class CommandParseError(ValueError):
    """Raised when a curl-like command cannot be parsed."""


@dataclass
class ParsedCommand:
    """The subset of curl semantics the node supports."""

    method: str = "GET"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    data_parts: list[str] = field(default_factory=list)
    follow_redirects: bool = False
    timeout_s: float | None = None
    auth: tuple[str, str] | None = None
    insecure: bool = False


def parse_command(command: str) -> ParsedCommand:
    """Parse a curl-like command line into a ParsedCommand.

    Tokenizes with POSIX quoting (shlex) — no shell is involved. Supported
    options: -X/--request, -H/--header, -d/--data(+--data-raw/--data-binary),
    -L/--location, -m/--max-time, -u/--user, -k/--insecure; -s/-S are
    ignored. Multiple -d values are concatenated with '&' like curl does.
    The optional leading "curl" token is dropped.

    Args:
        command: Raw command text from the node configuration.

    Returns:
        The parsed request description.

    Raises:
        CommandParseError: On an unsupported option, a malformed header or
            a missing URL.
    """
    tokens = shlex.split(command, comments=True)
    if tokens and tokens[0] == "curl":
        tokens = tokens[1:]
    parsed = ParsedCommand()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in _VALUE_OPTS:
            opt = _VALUE_OPTS[token]
            if i + 1 >= len(tokens):
                raise CommandParseError(f"option {token} requires a value")
            value = tokens[i + 1]
            if opt == "method":
                parsed.method = value.upper()
            elif opt == "header":
                name, sep, val = value.partition(":")
                if not sep or not name.strip():
                    raise CommandParseError(f"malformed header: {value!r}")
                parsed.headers[name.strip()] = val.strip()
            elif opt == "data":
                parsed.data_parts.append(value)
            elif opt == "max_time":
                try:
                    parsed.timeout_s = float(value)
                except ValueError:
                    raise CommandParseError(f"--max-time needs a number, got {value!r}")
                if parsed.timeout_s <= 0:
                    raise CommandParseError("--max-time must be positive")
            elif opt == "user":
                user, sep, password = value.partition(":")
                if not sep:
                    raise CommandParseError(f"-u needs user:password, got {value!r}")
                parsed.auth = (user, password)
            i += 2
            continue
        if token in ("-L", "--location"):
            parsed.follow_redirects = True
        elif token in ("-k", "--insecure"):
            parsed.insecure = True
        elif token in _IGNORED_OPTS:
            pass
        elif token.startswith("-"):
            raise CommandParseError(f"unsupported option: {token}")
        elif parsed.url:
            raise CommandParseError("only one URL is supported")
        else:
            parsed.url = token
        i += 1
    if not parsed.url:
        raise CommandParseError("missing URL")
    return parsed


def _build_client(timeout: float, follow_redirects: bool, verify: bool) -> httpx.AsyncClient:
    """Create the HTTP client (module seam so tests can inject a mock)."""
    return httpx.AsyncClient(timeout=timeout, follow_redirects=follow_redirects, verify=verify)


@register_executor
class NetworkRequestExecutor(NodeExecutor):
    """Execute a curl-like command on trigger and emit the response."""

    node_type = "network_request"

    async def execute(
        self,
        ctx: ExecutionContext,
        node: Any,
        inputs: dict[str, Any],
    ) -> dict[str, Any]:
        """Parse the configured command, substitute keys and send the request.

        Outputs: ``response`` (body text), ``ok`` (HTTP 2xx), ``status_code``
        (0 when the request never completed) and ``done`` (trigger — fires on
        every run, success or failure, so downstream widgets refresh).
        Failures never raise: the node reports them through ``ok``/``response``
        so automations can branch.
        """
        template = str(field_value(inputs, node, "command", "") or "")
        timeout_cfg = float(field_value(inputs, node, "timeout_s", 10) or 10)
        if not template.strip():
            return {"response": "", "ok": False, "status_code": 0, "done": True}

        try:
            parsed = parse_command(template)
        except CommandParseError as exc:
            logger.warning("network_command_parse_failed", error=str(exc))
            return {
                "response": f"Command error: {exc}",
                "ok": False,
                "status_code": 0,
                "done": True,
            }

        # Placeholders resolve against the encrypted store; the error lists
        # unknown names only — secret values never reach logs or outputs.
        try:
            url = api_key_store.substitute(parsed.url)
            headers = {k: api_key_store.substitute(v) for k, v in parsed.headers.items()}
            data = (
                api_key_store.substitute("&".join(parsed.data_parts)) if parsed.data_parts else None
            )
        except UnknownApiKey as exc:
            logger.warning("network_unknown_api_key", keys=exc.names)
            return {
                "response": f"Unknown API key(s): {', '.join(exc.names)}",
                "ok": False,
                "status_code": 0,
                "done": True,
            }

        timeout = parsed.timeout_s if parsed.timeout_s is not None else timeout_cfg
        try:
            async with _build_client(
                timeout, parsed.follow_redirects, not parsed.insecure
            ) as client:
                resp = await client.request(
                    parsed.method,
                    url,
                    headers=headers,
                    content=data,
                    auth=parsed.auth,
                )
        except httpx.HTTPError as exc:
            # httpx embeds the resolved URL (possibly carrying secrets) in
            # exception text — log/report the template and type name only.
            logger.warning(
                "network_request_failed",
                method=parsed.method,
                url_template=parsed.url,
                error_type=type(exc).__name__,
            )
            return {
                "response": f"Request failed: {type(exc).__name__}",
                "ok": False,
                "status_code": 0,
                "done": True,
            }

        ok = 200 <= resp.status_code < 300
        logger.info(
            "network_request_done",
            method=parsed.method,
            url_template=parsed.url,
            status=resp.status_code,
            ok=ok,
        )
        return {
            "response": resp.text[:MAX_RESPONSE_CHARS],
            "ok": ok,
            "status_code": resp.status_code,
            "done": True,
        }


def parse_mac(raw: str) -> bytes:
    """Parse a MAC address in any common notation into six bytes.

    Accepts colon-, hyphen-, space- or dot-separated hex pairs as well as a
    bare 12-digit hex string; case-insensitive.

    Raises:
        ValueError: If the address does not contain exactly 12 hex digits.
    """
    cleaned = raw.strip().replace(":", "").replace("-", "").replace(" ", "").replace(".", "")
    if len(cleaned) != 12 or not all(c in "0123456789abcdefABCDEF" for c in cleaned):
        raise ValueError(f"not a MAC address: {raw!r}")
    return bytes.fromhex(cleaned)


def _send_magic_packet(mac: bytes, port: int) -> None:
    """Send a WoL magic packet to the LAN broadcast address.

    Module-level seam so tests can capture the packet without touching the
    network.
    """
    packet = b"\xff" * 6 + mac * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, ("255.255.255.255", port))


@register_executor
class NetworkWakeOnLANExecutor(NodeExecutor):
    """Send a Wake-on-LAN magic packet when triggered."""

    node_type = "network_wol"

    async def execute(self, ctx: ExecutionContext, node: Any, inputs: dict[str, Any]):
        """Emit ``ok``/``response`` after broadcasting the magic packet.

        Failures (bad MAC, socket error) are reported through the outputs,
        they never raise.
        """
        mac_raw = str(field_value(inputs, node, "mac", "") or "")
        port = int(field_value(inputs, node, "port", 9) or 9)
        try:
            mac = parse_mac(mac_raw)
        except ValueError as exc:
            logger.warning("wol_invalid_mac", mac=mac_raw)
            return {"ok": False, "response": f"Invalid MAC: {exc}"}
        try:
            await asyncio.to_thread(_send_magic_packet, mac, port)
        except OSError as exc:
            logger.warning("wol_send_failed", mac=mac_raw, error_type=type(exc).__name__)
            return {"ok": False, "response": f"Send failed: {type(exc).__name__}"}
        logger.info("wol_packet_sent", mac=mac_raw, port=port)
        return {"ok": True, "response": f"Magic packet sent to {mac_raw}"}
