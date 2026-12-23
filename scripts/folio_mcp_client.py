"""Small JSON-RPC client for Folio's HTTP MCP endpoint."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


PROTOCOL_VERSION = "2025-03-26"


class FolioMcpError(RuntimeError):
    """An MCP transport or Folio tool error."""


class FolioMcpClient:
    def __init__(self, endpoint: str, timeout: float = 60.0) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"invalid MCP endpoint: {endpoint!r}")
        self.endpoint = endpoint
        self.timeout = timeout
        self.session_id: str | None = None
        self.request_id = 0

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.request_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        token = os.environ.get("FOLIO_AUTH_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
            headers["MCP-Protocol-Version"] = PROTOCOL_VERSION
        request = Request(
            self.endpoint,
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                session_id = response.headers.get("Mcp-Session-Id")
                if session_id:
                    self.session_id = session_id
                body = response.read().decode("utf-8")
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise FolioMcpError(f"MCP request {method} failed: {exc}") from exc
        envelope = self._decode_response(body)
        if "error" in envelope:
            raise FolioMcpError(f"MCP request {method} returned an error: {envelope['error']}")
        result = envelope.get("result")
        if not isinstance(result, dict):
            raise FolioMcpError(f"MCP request {method} returned no result")
        return result

    @staticmethod
    def _decode_response(body: str) -> dict[str, Any]:
        try:
            payload = json.loads(body)
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            pass
        data_events = [
            line[6:].strip()
            for line in body.splitlines()
            if line.startswith("data: ") and line[6:].strip()
        ]
        for event in reversed(data_events):
            try:
                payload = json.loads(event)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                return payload
        raise FolioMcpError("MCP endpoint returned neither JSON nor a JSON SSE event")

    def initialize(self) -> None:
        self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "folio-automation", "version": "1"},
            },
        )

    def read_start_here(self) -> None:
        self.request("resources/read", {"uri": "urn:semvia:mcp:start-here"})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            detail = result.get("content", [{}])
            message = detail[0].get("text", "Folio tool reported an error") if detail else "Folio tool reported an error"
            raise FolioMcpError(f"Folio tool {name} failed: {message}")
        structured = result.get("structuredContent")
        if name == "select_workspace" and structured is None:
            return {}
        if not isinstance(structured, dict):
            raise FolioMcpError(f"Folio tool {name} returned no structured content")
        return structured
