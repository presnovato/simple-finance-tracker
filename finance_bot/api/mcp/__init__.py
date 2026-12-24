"""Stateless Streamable HTTP MCP endpoint ``/mcp``."""

import json
import logging
from time import monotonic

from aiohttp import web

from finance_bot.api.auth import require_agent_token
from finance_bot.api.routes.integrations import (
    _mcp_json_value,
    mcp_operations_result,
    mcp_snapshot_result,
    mcp_week_result,
)
from finance_bot.config import (
    EXPENSE_CATEGORIES,
    FINANCE_MCP_ALLOWED_ORIGINS,
    FINANCE_MCP_HTTP_ENABLED,
    INCOME_CATEGORIES,
)
from finance_bot.database import queries
from finance_bot.mcp_protocol import (
    LEGACY_PROTOCOL_VERSIONS,
    MODERN_PROTOCOL_VERSION,
    MCPServer,
    _json_result,
    _rpc_error,
)

logger = logging.getLogger(__name__)
MAX_SQLITE_INT = 2**63 - 1

MAX_REQUEST_BYTES = 64 * 1024
RATE_LIMIT = 60
RATE_WINDOW_SECONDS = 60
SUPPORTED_PROTOCOL_VERSIONS = LEGACY_PROTOCOL_VERSIONS | {MODERN_PROTOCOL_VERSION}

TOOLS = [
    {
        "name": "finance_get_week",
        "description": (
            "Read recorded Finance Tracker totals for one Monday-to-Sunday week. "
            "This does not confirm that every real-world transaction was recorded."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "week_start": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional Monday in YYYY-MM-DD format; defaults to the current finance week.",
                }
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_snapshot",
        "description": (
            "Read current dated cash-anchor and debt snapshot. Missing or untracked "
            "values remain null with an explanation."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_operations",
        "description": (
            "Read a page of recorded active operations for a date range of at most "
            "31 days. Use only when weekly aggregates need investigation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "format": "date"},
                "date_to": {"type": "string", "format": "date"},
                "type": {"type": "string", "enum": ["расход", "доход", "перевод"]},
                "category": {"type": "string"},
                "needs_review": {"type": "boolean"},
                "cursor": {"type": "string"},
            },
            "required": ["date_from", "date_to"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_categories",
        "description": (
            "List allowed expense and income categories, including archived "
            "expense categories that still appear in historical records."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_operation",
        "description": (
            "Read one recorded operation by id with its links and credit card "
            "annotations. Deleted operations require include_deleted true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Operation id.",
                },
                "include_deleted": {
                    "type": "boolean",
                    "description": "Return a soft-deleted operation when true; defaults to false.",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
]

_ALLOWED_ARGUMENTS = {
    "finance_get_week": {"week_start"},
    "finance_get_snapshot": set(),
    "finance_list_operations": {
        "date_from", "date_to", "type", "category", "needs_review", "cursor"
    },
    "finance_list_categories": set(),
    "finance_get_operation": {"id", "include_deleted"},
}

TOOL_NOT_FOUND = "not_found"


class _ToolError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _tool_error(exc: Exception) -> dict:
    if isinstance(exc, _ToolError):
        return _json_result({"error": exc.code}, is_error=True)
    if isinstance(exc, ValueError):
        return _json_result(
            {"error": "invalid_tool_request", "detail": str(exc)}, is_error=True
        )
    logger.exception("MCP tool failed")
    return _json_result({"error": "internal_error"}, is_error=True)


class RateLimiter:
    def __init__(self, limit: int = RATE_LIMIT, window_seconds: float = RATE_WINDOW_SECONDS):
        self.limit = limit
        self.window_seconds = window_seconds
        self.window_start: float | None = None
        self.count = 0

    def allow(self, now: float) -> bool:
        if self.window_start is None or now - self.window_start >= self.window_seconds:
            self.window_start = now
            self.count = 0
        if self.count >= self.limit:
            return False
        self.count += 1
        return True


async def _operation_result(arguments: dict) -> dict:
    op_id = arguments.get("id")
    if isinstance(op_id, bool) or not isinstance(op_id, int) or op_id <= 0:
        raise ValueError("id must be a positive integer")
    include_deleted = arguments.get("include_deleted", False)
    if not isinstance(include_deleted, bool):
        raise ValueError("include_deleted must be a boolean")
    if op_id > MAX_SQLITE_INT:
        raise _ToolError(TOOL_NOT_FOUND)
    operation = await queries.get_operation(op_id, include_deleted=include_deleted)
    if operation is None:
        raise _ToolError(TOOL_NOT_FOUND)
    operation.update((await queries.card_annotations([op_id])).get(op_id, {}))
    deleted = operation["deleted_at"] is not None
    result = _mcp_json_value(operation)
    result["links"] = await queries.operation_links(op_id)
    result["deleted"] = deleted
    return result


async def _call_tool(name: str, arguments: dict) -> dict:
    if set(arguments) - _ALLOWED_ARGUMENTS[name]:
        raise ValueError("unexpected argument")
    if name == "finance_get_week":
        return await mcp_week_result(arguments.get("week_start"))
    if name == "finance_get_snapshot":
        return await mcp_snapshot_result()
    if name == "finance_list_categories":
        archived = await queries.archived_expense_categories(EXPENSE_CATEGORIES)
        return {
            "expense": list(EXPENSE_CATEGORIES),
            "income": list(INCOME_CATEGORIES),
            "archived_expense": archived,
        }
    if name == "finance_get_operation":
        return await _operation_result(arguments)

    type_ = arguments.get("type")
    category = arguments.get("category")
    cursor = arguments.get("cursor")
    needs_review = arguments.get("needs_review")
    if needs_review is not None and not isinstance(needs_review, bool):
        raise ValueError("needs_review must be a boolean")
    for key, value in (("type", type_), ("category", category), ("cursor", cursor)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{key} must be a non-empty string")
    return await mcp_operations_result(
        date_from=arguments.get("date_from"),
        date_to=arguments.get("date_to"),
        type_=type_,
        category=category,
        needs_review=needs_review,
        cursor=cursor,
    )


RATE_LIMITER_KEY = web.AppKey("mcp_rate_limiter", RateLimiter)
MCP_SERVER_KEY = web.AppKey("mcp_server", MCPServer)


def _disabled() -> bool:
    return not FINANCE_MCP_HTTP_ENABLED


async def _unsupported_method(_: web.Request) -> web.Response:
    if _disabled():
        return web.Response(status=404)
    return web.json_response({"error": "method_not_allowed"}, status=405)


async def mcp_post(request: web.Request) -> web.Response:
    if _disabled():
        return web.Response(status=404)
    if not request.app[RATE_LIMITER_KEY].allow(monotonic()):
        return web.json_response({"error": "rate_limited"}, status=429)

    rejected = require_agent_token(request)
    if rejected is not None:
        return rejected

    origin = request.headers.get("Origin")
    if origin is not None and origin not in FINANCE_MCP_ALLOWED_ORIGINS:
        return web.json_response({"error": "origin_not_allowed"}, status=403)

    if request.content_type != "application/json":
        return web.json_response({"error": "unsupported_media_type"}, status=415)

    if request.content_length is not None and request.content_length > MAX_REQUEST_BYTES:
        return web.json_response({"error": "request_too_large"}, status=413)
    body = await request.content.read(MAX_REQUEST_BYTES + 1)
    if len(body) > MAX_REQUEST_BYTES:
        return web.json_response({"error": "request_too_large"}, status=413)

    protocol_version = request.headers.get("MCP-Protocol-Version")
    if protocol_version is not None and protocol_version.strip() not in SUPPORTED_PROTOCOL_VERSIONS:
        return web.json_response({"error": "unsupported_protocol_version"}, status=400)

    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return web.json_response(_rpc_error(None, -32700, "parse error"), status=400)
    if not isinstance(message, dict):
        return web.json_response(
            _rpc_error(None, -32600, "JSON-RPC message must be an object"), status=400
        )
    if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return web.json_response(
            _rpc_error(None, -32600, "invalid JSON-RPC request"), status=400
        )
    if "id" not in message:
        return web.Response(status=202)

    response = await request.app[MCP_SERVER_KEY].handle_async(message)
    if response is None:
        return web.Response(status=202)
    return web.json_response(response)


def register(app: web.Application) -> None:
    app[MCP_SERVER_KEY] = MCPServer(TOOLS, _call_tool, tool_error=_tool_error)
    app[RATE_LIMITER_KEY] = RateLimiter()
    app.router.add_post("/mcp", mcp_post)
    app.router.add_get("/mcp", _unsupported_method)
    app.router.add_delete("/mcp", _unsupported_method)
