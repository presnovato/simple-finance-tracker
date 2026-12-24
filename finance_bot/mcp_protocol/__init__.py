"""Shared JSON-RPC protocol core for the Finance Tracker MCP servers."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)

LEGACY_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}
MODERN_PROTOCOL_VERSION = "2026-07-28"
DEFAULT_INSTRUCTIONS = (
    "Finance Tracker tools include read queries and, when write mode is enabled "
    "on the server, operations writes that require an idempotency_key; check "
    "tools/list for the available tools. Weekly data covers recorded "
    "operations; snapshot data is current as of its returned date."
)


def _json_result(value: object, *, is_error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
    if isinstance(value, dict):
        result["structuredContent"] = value
    if is_error:
        result["isError"] = True
    return result


def _rpc_error(request_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _modern_rpc_error(request_id: object, requested: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {
            "code": -32022,
            "message": "Unsupported protocol version",
            "data": {
                "supported": [MODERN_PROTOCOL_VERSION],
                "requested": requested,
            },
        },
    }


def _modern_result(result: dict) -> dict:
    return {"resultType": "complete", **result}


def _request_protocol_version(message: dict) -> tuple[str | None, dict | None]:
    params = message.get("params")
    if params is None:
        return None, None
    if not isinstance(params, dict):
        return None, {"code": -32602, "message": "params must be an object"}
    meta = params.get("_meta")
    if meta is None:
        return None, None
    if not isinstance(meta, dict):
        return None, {"code": -32602, "message": "_meta must be an object"}
    version = meta.get("io.modelcontextprotocol/protocolVersion")
    if version is None and "io.modelcontextprotocol/clientCapabilities" not in meta:
        # Legacy revisions may put progressToken or other metadata here without
        # per-request protocol fields.
        return None, None
    if not isinstance(version, str) or not version:
        return None, {
            "code": -32602,
            "message": "_meta.io.modelcontextprotocol/protocolVersion is required",
        }
    if not isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict):
        return None, {
            "code": -32602,
            "message": "_meta.io.modelcontextprotocol/clientCapabilities is required",
        }
    if version != MODERN_PROTOCOL_VERSION:
        return version, {"unsupported_version": True, "requested": version}
    return version, None


def _default_tool_error(exc: Exception) -> dict:
    if isinstance(exc, ValueError):
        value = {"error": "invalid_tool_request", "detail": str(exc)}
    else:
        logger.exception("MCP tool failed")
        value = {"error": "invalid_tool_request"}
    return _json_result(value, is_error=True)


class MCPServer:
    def __init__(
        self,
        tools: list[dict],
        call_tool: Callable[[str, dict], object],
        *,
        server_name: str = "finance-tracker",
        server_version: str = "0.1.0",
        instructions: str = DEFAULT_INSTRUCTIONS,
        tool_error: Callable[[Exception], dict] = _default_tool_error,
        tool_names: set[str] | None = None,
    ):
        self.tools = list(tools)
        self._tool_names = (
            set(tool_names)
            if tool_names is not None
            else {tool["name"] for tool in self.tools}
        )
        self.call_tool = call_tool
        self.server_name = server_name
        self.server_version = server_version
        self.instructions = instructions
        self.tool_error = tool_error
        self.shutdown_requested = False

    def _server_info(self) -> dict:
        return {"name": self.server_name, "version": self.server_version}

    def _prepare(self, message: dict) -> dict | None | tuple[object, str, dict, bool]:
        method = message.get("method")
        request_id = message.get("id")
        is_request = "id" in message
        version, protocol_error = _request_protocol_version(message)
        modern = version == MODERN_PROTOCOL_VERSION
        if protocol_error is not None:
            if protocol_error.get("unsupported_version"):
                return _modern_rpc_error(request_id, protocol_error["requested"])
            return _rpc_error(request_id, protocol_error["code"], protocol_error["message"])

        if method == "server/discover":
            if version is None:
                return _rpc_error(request_id, -32602, "modern request metadata is required")
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _modern_result({
                    "supportedVersions": [MODERN_PROTOCOL_VERSION],
                    "capabilities": {"tools": {"listChanged": False}},
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": self._server_info(),
                    },
                    "instructions": self.instructions,
                    "ttlMs": 3_600_000,
                    "cacheScope": "public",
                }),
            }
        if method == "initialize":
            requested = str((message.get("params") or {}).get("protocolVersion", ""))
            if requested not in LEGACY_PROTOCOL_VERSIONS:
                return _rpc_error(
                    request_id,
                    -32602,
                    "unsupported legacy protocol version; supported legacy versions: "
                    + ", ".join(sorted(LEGACY_PROTOCOL_VERSIONS)),
                )
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": requested,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": self._server_info(),
                    "instructions": self.instructions,
                },
            }
        if method in {"notifications/initialized", "notifications/cancelled"}:
            return None
        if method == "ping":
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _modern_result({}) if modern else {},
            } if is_request else None
        if method == "shutdown":
            self.shutdown_requested = True
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _modern_result({}) if modern else None,
            }
        if method == "tools/list":
            result = {"tools": self.tools}
            if modern:
                result = _modern_result(result)
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        if method == "tools/call":
            params = message.get("params") or {}
            name = params.get("name")
            if not isinstance(name, str):
                return _rpc_error(request_id, -32602, "tool name is required")
            if name not in self._tool_names:
                return _rpc_error(request_id, -32601, f"unknown tool: {name}")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _rpc_error(request_id, -32602, "tool arguments must be an object")
            return (request_id, name, arguments, modern)
        if not is_request:
            return None
        return _rpc_error(request_id, -32601, f"method not found: {method}")

    def _tool_response(
        self, request_id: object, modern: bool, result: dict
    ) -> dict:
        if modern:
            result = _modern_result(result)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def handle(self, message: dict) -> dict | None:
        prepared = self._prepare(message)
        if not isinstance(prepared, tuple):
            return prepared
        request_id, name, arguments, modern = prepared
        try:
            value = self.call_tool(name, arguments)
        except Exception as exc:
            result = self.tool_error(exc)
        else:
            if hasattr(value, "__await__"):
                close = getattr(value, "close", None)
                if callable(close):
                    close()
                raise TypeError("async tool handler requires handle_async")
            result = _json_result(value)
        return self._tool_response(request_id, modern, result)

    async def handle_async(self, message: dict) -> dict | None:
        prepared = self._prepare(message)
        if not isinstance(prepared, tuple):
            return prepared
        request_id, name, arguments, modern = prepared
        try:
            value = self.call_tool(name, arguments)
            if hasattr(value, "__await__"):
                value = await value
        except Exception as exc:
            result = self.tool_error(exc)
        else:
            result = _json_result(value)
        return self._tool_response(request_id, modern, result)
