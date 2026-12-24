"""Stateless Streamable HTTP MCP endpoint ``/mcp``."""

import hashlib
import json
import logging
from time import monotonic

from aiohttp import web

from finance_bot.api.auth import require_agent_token
from finance_bot.api.context import BUDGET_BOT_KEY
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
    FINANCE_MCP_WRITE_ENABLED,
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
from finance_bot.services import mcp_operations

logger = logging.getLogger(__name__)
MAX_SQLITE_INT = 2**63 - 1

MAX_REQUEST_BYTES = 64 * 1024
RATE_LIMIT = 60
RATE_WINDOW_SECONDS = 60
SUPPORTED_PROTOCOL_VERSIONS = LEGACY_PROTOCOL_VERSIONS | {MODERN_PROTOCOL_VERSION}

READ_ONLY_INSTRUCTIONS = (
    "Finance Tracker write tools are disabled by server configuration; only "
    "read-only tools are available. Weekly data covers recorded operations; "
    "snapshot data is current as of its returned date."
)
WRITE_INSTRUCTIONS = (
    "Finance Tracker tools can read data and create, update, confirm, soft-delete "
    "and restore operations when write mode is enabled. Writes change real "
    "financial data and require an idempotency_key; dry_run previews without "
    "writing. Weekly data covers recorded operations; snapshot data is current "
    "as of its returned date."
)

READ_TOOLS = [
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

_IDEMPOTENCY_KEY_SCHEMA = {
    "type": "string",
    "minLength": 8,
    "maxLength": 100,
    "pattern": "^[A-Za-z0-9._:-]{8,100}$",
    "description": (
        "Required idempotency key: 8-100 characters from A-Za-z0-9._:-. "
        "The same key with the same arguments replays the stored result; "
        "the same key with different arguments returns idempotency_conflict."
    ),
}
_OPERATION_ID_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "description": "Operation id.",
}
_DRY_RUN_SCHEMA = {
    "type": "boolean",
    "description": (
        "When true, validate and preview the result without writing anything "
        "or storing the idempotency key."
    ),
}
_PATCH_PROPERTIES = {
    "amount": {
        "type": "string",
        "description": "Positive money amount as a string, e.g. \"1500.00\".",
    },
    "category": {
        "type": ["string", "null"],
        "description": "Must be an active expense/income category when the final type is not перевод.",
    },
    "op_date": {
        "type": "string",
        "format": "date",
        "description": "Date in YYYY-MM-DD format.",
    },
    "type": {
        "type": "string",
        "enum": ["расход", "доход", "перевод"],
    },
    "comment": {
        "type": ["string", "null"],
        "description": "Free text up to 500 characters.",
    },
    "account": {
        "type": ["string", "null"],
        "description": "Account label up to 100 characters.",
    },
    "note": {
        "type": ["string", "null"],
        "description": "Internal note up to 1000 characters.",
    },
    "transfer_direction": {
        "type": ["string", "null"],
        "enum": ["in", "out", "self", None],
        "description": "Required for transfers, forbidden otherwise.",
    },
}

WRITE_TOOLS = [
    {
        "name": "finance_create_operation",
        "description": (
            "Create a Finance Tracker operation (расход, доход or перевод) with the "
            "same validation as the Telegram Mini App. Requires idempotency_key. If a "
            "likely duplicate is found, nothing is created and possible_duplicate is "
            "returned with duplicate_id and duplicate; retry with allow_duplicate true "
            "to create it anyway. A comment containing #кредитка_ goes through the "
            "credit-card path and moves that card's debt (unknown card returns "
            "card_not_found, invalid card rule returns debt_rule_violation). dry_run "
            "true validates and previews without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "type": {"type": "string", "enum": ["расход", "доход", "перевод"]},
                "amount": {
                    "type": "string",
                    "description": "Positive money amount as a string, e.g. \"1500.00\". Rounded to kopecks.",
                },
                "category": {
                    "type": ["string", "null"],
                    "description": "Required for расход/доход and must be an active category; omitted for перевод.",
                },
                "op_date": {
                    "type": "string",
                    "format": "date",
                    "description": "Date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Up to 500 characters. Containing #кредитка_ moves that credit card's debt.",
                },
                "account": {
                    "type": ["string", "null"],
                    "description": "Account label up to 100 characters.",
                },
                "transfer_direction": {
                    "type": ["string", "null"],
                    "enum": ["in", "out", "self", None],
                    "description": "Required for перевод, forbidden otherwise.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
                "allow_duplicate": {
                    "type": "boolean",
                    "description": "Set true to create even when a likely duplicate exists.",
                },
            },
            "required": ["idempotency_key", "type", "amount"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_operation",
        "description": (
            "Update an active operation by id. Requires idempotency_key and changes "
            "with at least one of amount, category, op_date, type, comment, account, "
            "note, transfer_direction. The final date must not be in the future and "
            "the final expense/income category must be active; an unknown category "
            "or an empty changes object returns invalid_tool_request. If expected is "
            "given, every listed field must match the current value or conflict is "
            "returned without changes. dry_run true validates and previews without "
            "writing anything. Missing or deleted operations return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
                "changes": {
                    "type": "object",
                    "properties": _PATCH_PROPERTIES,
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "expected": {
                    "type": ["object", "null"],
                    "properties": _PATCH_PROPERTIES,
                    "additionalProperties": False,
                    "description": "Optional current values that must match before updating.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "changes"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_confirm_operation",
        "description": (
            "Mark an operation as reviewed (needs_review false) by id. Requires "
            "idempotency_key; repeating the call is safe and replays the stored "
            "result for the same key. Missing or deleted operations return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_delete_operation",
        "description": (
            "Soft-delete an operation by id; it can be restored and is not physically "
            "removed. Requires idempotency_key. You must pass confirm true; without it "
            "nothing is deleted and confirmation_required is returned with a preview "
            "operation and links when any exist. Links warn that related debt or "
            "crypto records may need separate edits. Deleting an already deleted "
            "operation is safe (already_deleted true). Unknown ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true to delete; omitted or false returns confirmation_required preview.",
                },
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_restore_operation",
        "description": (
            "Restore a soft-deleted operation by id. Requires idempotency_key. If the "
            "operation is already active, nothing changes and restored false with "
            "already_active true is returned. Unknown ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
]

WRITE_TOOL_NAMES = {tool["name"] for tool in WRITE_TOOLS}
_WRITE_ALLOWED = {
    tool["name"]: set(tool["inputSchema"]["properties"]) for tool in WRITE_TOOLS
}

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


class _ToolResultError(Exception):
    def __init__(self, result: dict):
        self.result = result
        super().__init__(result.get("error", "error"))


def _tool_error(exc: Exception) -> dict:
    if isinstance(exc, _ToolResultError):
        return _json_result(exc.result, is_error=True)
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


def _bool_argument(arguments: dict, name: str, *, default: bool = False) -> bool:
    value = arguments.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_id(arguments: dict) -> int:
    value = arguments.get("id")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("id must be a positive integer")
    return value


async def _write_tool_result(name: str, arguments: dict, *, bot) -> dict:
    if not FINANCE_MCP_WRITE_ENABLED:
        return {"error": "write_disabled"}
    if set(arguments) - _WRITE_ALLOWED[name]:
        raise ValueError("unexpected argument")
    key = arguments.get("idempotency_key")
    if name == "finance_create_operation":
        if "amount" in arguments and not isinstance(arguments["amount"], str):
            raise ValueError("amount must be a string")
        dry_run = _bool_argument(arguments, "dry_run")
        allow_duplicate = _bool_argument(arguments, "allow_duplicate")
        payload = {
            field: value
            for field, value in arguments.items()
            if field not in {"idempotency_key", "dry_run", "allow_duplicate"}
        }
        return await mcp_operations.create(
            payload,
            idempotency_key=key,
            dry_run=dry_run,
            allow_duplicate=allow_duplicate,
            bot=bot,
        )

    op_id = _require_id(arguments)
    if name == "finance_update_operation":
        dry_run = _bool_argument(arguments, "dry_run")
        changes = arguments.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("changes must be an object")
        if "amount" in changes and not isinstance(changes["amount"], str):
            raise ValueError("amount must be a string")
        expected = arguments.get("expected")
        if expected is not None:
            if not isinstance(expected, dict):
                raise ValueError("expected must be an object")
            if "amount" in expected and not isinstance(expected["amount"], str):
                raise ValueError("amount must be a string")
        return await mcp_operations.update(
            op_id,
            changes,
            idempotency_key=key,
            expected=expected,
            dry_run=dry_run,
        )
    if name == "finance_confirm_operation":
        return await mcp_operations.confirm(op_id, idempotency_key=key)
    if name == "finance_delete_operation":
        confirm = arguments.get("confirm")
        if confirm is not None and not isinstance(confirm, bool):
            raise ValueError("confirm must be a boolean")
        return await mcp_operations.delete(op_id, idempotency_key=key, confirm=confirm)
    return await mcp_operations.restore(op_id, idempotency_key=key)


def _key_hash(arguments: dict) -> str:
    key = arguments.get("idempotency_key")
    if not isinstance(key, str) or not key:
        return "-"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def _audit_operation_id(arguments: dict, result: dict) -> object:
    for candidate in (
        result.get("id"),
        result.get("operation", {}).get("id")
        if isinstance(result.get("operation"), dict)
        else None,
        arguments.get("id"),
    ):
        if (
            isinstance(candidate, int)
            and not isinstance(candidate, bool)
            and candidate > 0
        ):
            return candidate
    return "-"


def _audit_write(name: str, arguments: dict, result: dict) -> None:
    if "error" in result:
        code = result["error"]
        outcome = "error" if code == "internal_error" else "rejected"
    else:
        code = "-"
        outcome = "replayed" if result.get("replayed") is True else "ok"
    logger.info(
        "mcp_write tool=%s outcome=%s code=%s operation_id=%s key_hash=%s",
        name,
        outcome,
        code,
        _audit_operation_id(arguments, result),
        _key_hash(arguments),
    )


async def _call_write_tool(name: str, arguments: dict, *, bot) -> dict:
    try:
        result = await _write_tool_result(name, arguments, bot=bot)
    except ValueError as exc:
        result = {"error": "invalid_tool_request", "detail": str(exc)}
    except Exception as exc:
        logger.error("MCP write tool failed: %s", type(exc).__name__)
        result = {"error": "internal_error"}
    _audit_write(name, arguments, result)
    if "error" in result:
        raise _ToolResultError(result)
    return result


async def _call_tool(name: str, arguments: dict, *, bot=None) -> dict:
    if name in WRITE_TOOL_NAMES:
        return await _call_write_tool(name, arguments, bot=bot)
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
    write_enabled = FINANCE_MCP_WRITE_ENABLED
    tools = READ_TOOLS + (WRITE_TOOLS if write_enabled else [])
    all_names = {tool["name"] for tool in READ_TOOLS} | WRITE_TOOL_NAMES
    bot = app.get(BUDGET_BOT_KEY)

    async def call_tool(name: str, arguments: dict) -> dict:
        return await _call_tool(name, arguments, bot=bot)

    app[MCP_SERVER_KEY] = MCPServer(
        tools,
        call_tool,
        tool_error=_tool_error,
        tool_names=all_names,
        instructions=WRITE_INSTRUCTIONS if write_enabled else READ_ONLY_INSTRUCTIONS,
    )
    app[RATE_LIMITER_KEY] = RateLimiter()
    app.router.add_post("/mcp", mcp_post)
    app.router.add_get("/mcp", _unsupported_method)
    app.router.add_delete("/mcp", _unsupported_method)
