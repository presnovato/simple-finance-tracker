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
from finance_bot.mcp_tools import (
    READ_TOOLS,
    WRITE_TOOLS,
    WRITE_TOOL_NAMES,
)
from finance_bot.mcp_protocol import (
    LEGACY_PROTOCOL_VERSIONS,
    MODERN_PROTOCOL_VERSION,
    MCPServer,
    _json_result,
    _rpc_error,
)
from finance_bot.services import (
    mcp_analytics,
    mcp_balance_budget,
    mcp_debts,
    mcp_operations,
    mcp_personal_debts,
    mcp_subscriptions,
)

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
    "finance_list_personal_debts": {"status", "archived"},
    "finance_get_personal_debt": {"id"},
    "finance_list_debts": {"status", "archived"},
    "finance_get_debt": {"id"},
    "finance_get_debts_summary": set(),
    "finance_get_balance": set(),
    "finance_get_balance_history": {"date_from", "date_to"},
    "finance_get_budget": {"week_start"},
    "finance_get_budget_settings": set(),
    "finance_list_subscriptions": {"status"},
    "finance_get_upcoming": set(),
    "finance_get_summary": {"month"},
    "finance_get_category_comparison": {"month"},
    "finance_search_operations": {
        "date_from", "date_to", "date", "type", "category", "category_null",
        "q", "needs_review", "deleted", "cursor",
    },
    "finance_get_crypto": set(),
}

_DEBT_MONEY_FIELDS = ("principal", "min_payment", "next_payment_amount")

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
    operation.update(
        (await queries.personal_debt_annotations([op_id])).get(op_id, {})
    )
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

    if name == "finance_create_personal_debt":
        if "principal" in arguments and not isinstance(arguments["principal"], str):
            raise ValueError("principal must be a string")
        dry_run = _bool_argument(arguments, "dry_run")
        payload = {
            field: value
            for field, value in arguments.items()
            if field not in {"idempotency_key", "dry_run"}
        }
        return await mcp_personal_debts.create(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_update_personal_debt":
        debt_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        changes = arguments.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("changes must be an object")
        for field in ("principal", "balance"):
            if field in changes and not isinstance(changes[field], str):
                raise ValueError(f"{field} must be a string")
        expected = arguments.get("expected")
        if expected is not None:
            if not isinstance(expected, dict):
                raise ValueError("expected must be an object")
            for field in ("principal", "balance"):
                if field in expected and not isinstance(expected[field], str):
                    raise ValueError(f"{field} must be a string")
        return await mcp_personal_debts.update(
            debt_id,
            changes,
            idempotency_key=key,
            expected=expected,
            dry_run=dry_run,
        )
    if name == "finance_set_personal_debt_archived":
        debt_id = _require_id(arguments)
        archived = arguments.get("archived")
        if not isinstance(archived, bool):
            raise ValueError("archived must be a boolean")
        dry_run = _bool_argument(arguments, "dry_run")
        return await mcp_personal_debts.set_archived(
            debt_id, archived, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_pay_personal_debt":
        debt_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        if "amount" in arguments and not isinstance(arguments["amount"], str):
            raise ValueError("amount must be a string")
        payload = {
            field: value
            for field, value in arguments.items()
            if field not in {"idempotency_key", "dry_run", "id"}
        }
        return await mcp_personal_debts.pay(
            debt_id, payload, idempotency_key=key, dry_run=dry_run
        )

    if name == "finance_create_debt":
        if "principal" in arguments and not isinstance(arguments["principal"], str):
            raise ValueError("principal must be a string")
        dry_run = _bool_argument(arguments, "dry_run")
        payload = {
            field: value
            for field, value in arguments.items()
            if field not in {"idempotency_key", "dry_run"}
        }
        return await mcp_debts.create(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_update_debt":
        debt_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        changes = arguments.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("changes must be an object")
        for field in _DEBT_MONEY_FIELDS:
            if (
                field in changes
                and changes[field] is not None
                and not isinstance(changes[field], str)
            ):
                raise ValueError(f"{field} must be a string")
        expected = arguments.get("expected")
        if expected is not None:
            if not isinstance(expected, dict):
                raise ValueError("expected must be an object")
            for field in _DEBT_MONEY_FIELDS:
                if (
                    field in expected
                    and expected[field] is not None
                    and not isinstance(expected[field], str)
                ):
                    raise ValueError(f"{field} must be a string")
        return await mcp_debts.update(
            debt_id,
            changes,
            idempotency_key=key,
            expected=expected,
            dry_run=dry_run,
        )
    if name == "finance_adjust_debt_balance":
        debt_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        if "balance" in arguments and not isinstance(arguments["balance"], str):
            raise ValueError("balance must be a string")
        payload = {
            field: arguments[field]
            for field in ("balance", "date", "reason")
            if field in arguments
        }
        return await mcp_debts.adjust(
            debt_id, payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_set_debt_archived":
        debt_id = _require_id(arguments)
        archived = arguments.get("archived")
        if not isinstance(archived, bool):
            raise ValueError("archived must be a boolean")
        dry_run = _bool_argument(arguments, "dry_run")
        return await mcp_debts.set_archived(
            debt_id, archived, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_pay_debt":
        debt_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        if "amount" in arguments and not isinstance(arguments["amount"], str):
            raise ValueError("amount must be a string")
        if (
            "principal_amount" in arguments
            and arguments["principal_amount"] is not None
            and not isinstance(arguments["principal_amount"], str)
        ):
            raise ValueError("principal_amount must be a string")
        payload = {
            field: arguments[field]
            for field in (
                "amount", "principal_amount", "date", "payment_type",
                "cash_effect",
            )
            if field in arguments
        }
        return await mcp_debts.pay(
            debt_id,
            payload,
            idempotency_key=key,
            dry_run=dry_run,
            bot=bot,
        )
    if name == "finance_set_balance_anchor":
        dry_run = _bool_argument(arguments, "dry_run")
        if "amount" in arguments and not isinstance(arguments["amount"], str):
            raise ValueError("amount must be a string")
        payload = {
            field: arguments[field]
            for field in ("amount", "anchor_date")
            if field in arguments
        }
        return await mcp_balance_budget.set_anchor(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_update_budget_settings":
        dry_run = _bool_argument(arguments, "dry_run")
        payload = {
            field: arguments[field]
            for field in ("overall_limit", "categories")
            if field in arguments
        }
        return await mcp_balance_budget.update_budget_settings(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_create_subscription":
        dry_run = _bool_argument(arguments, "dry_run")
        if "amount" in arguments and not isinstance(arguments["amount"], str):
            raise ValueError("amount must be a string")
        payload = {
            field: arguments[field]
            for field in (
                "title", "amount", "period", "next_charge", "category",
                "comment",
            )
            if field in arguments
        }
        return await mcp_subscriptions.create(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_update_subscription":
        subscription_id = _require_id(arguments)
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
            if (
                "amount" in expected
                and not isinstance(expected["amount"], str)
            ):
                raise ValueError("amount must be a string")
        return await mcp_subscriptions.update(
            subscription_id,
            changes,
            idempotency_key=key,
            expected=expected,
            dry_run=dry_run,
        )
    if name == "finance_cancel_subscription":
        subscription_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        return await mcp_subscriptions.cancel(
            subscription_id, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_charge_subscription":
        subscription_id = _require_id(arguments)
        confirmed = arguments.get("confirmed")
        if not isinstance(confirmed, bool):
            raise ValueError("confirmed должен быть логическим значением")
        dry_run = _bool_argument(arguments, "dry_run")
        return await mcp_subscriptions.charge(
            subscription_id,
            confirmed=confirmed,
            expected_next_charge=arguments.get("expected_next_charge"),
            idempotency_key=key,
            dry_run=dry_run,
            bot=bot,
        )
    if name == "finance_create_crypto_transaction":
        dry_run = _bool_argument(arguments, "dry_run")
        payload = {
            field: arguments[field]
            for field in (
                "asset", "quantity_delta", "rub_amount", "op_date", "comment",
            )
            if field in arguments
        }
        return await mcp_analytics.create_crypto_transaction(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_set_crypto_holding":
        dry_run = _bool_argument(arguments, "dry_run")
        payload = {
            field: arguments[field]
            for field in ("asset", "quantity")
            if field in arguments
        }
        return await mcp_analytics.set_crypto_holding(
            payload, idempotency_key=key, dry_run=dry_run
        )
    if name == "finance_delete_crypto_transaction":
        transaction_id = _require_id(arguments)
        dry_run = _bool_argument(arguments, "dry_run")
        confirm = arguments.get("confirm")
        if confirm is not None and not isinstance(confirm, bool):
            raise ValueError("confirm must be a boolean")
        return await mcp_analytics.delete_crypto_transaction(
            transaction_id,
            confirm=confirm,
            idempotency_key=key,
            dry_run=dry_run,
        )
    if name == "finance_set_crypto_overview_visibility":
        dry_run = _bool_argument(arguments, "dry_run")
        return await mcp_analytics.set_crypto_overview_visibility(
            arguments.get("visible"), idempotency_key=key, dry_run=dry_run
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


PERSONAL_DEBT_WRITE_TOOLS = {
    "finance_create_personal_debt",
    "finance_update_personal_debt",
    "finance_set_personal_debt_archived",
    "finance_pay_personal_debt",
}
DEBT_WRITE_TOOLS = {
    "finance_create_debt",
    "finance_update_debt",
    "finance_adjust_debt_balance",
    "finance_set_debt_archived",
    "finance_pay_debt",
}
SUBSCRIPTION_WRITE_TOOLS = {
    "finance_create_subscription",
    "finance_update_subscription",
    "finance_cancel_subscription",
    "finance_charge_subscription",
}
CRYPTO_WRITE_TOOLS = {
    "finance_create_crypto_transaction",
    "finance_set_crypto_holding",
    "finance_delete_crypto_transaction",
    "finance_set_crypto_overview_visibility",
}


def _valid_entity_id(value: object) -> int | None:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 < value <= MAX_SQLITE_INT
    ):
        return value
    return None


def _audit_entity_id(arguments: dict, result: dict) -> object:
    for container in (result.get("debt"), result.get("after")):
        if isinstance(container, dict):
            candidate = _valid_entity_id(container.get("id"))
            if candidate is not None:
                return candidate
    candidate = _valid_entity_id(arguments.get("id"))
    return candidate if candidate is not None else "-"


def _audit_write(name: str, arguments: dict, result: dict) -> None:
    if "error" in result:
        code = result["error"]
        outcome = "error" if code == "internal_error" else "rejected"
    else:
        code = "-"
        outcome = "replayed" if result.get("replayed") is True else "ok"
    if name in SUBSCRIPTION_WRITE_TOOLS:
        op_id = _valid_entity_id(result.get("operation_id"))
        logger.info(
            "mcp_write tool=%s outcome=%s code=%s operation_id=%s key_hash=%s",
            name,
            outcome,
            code,
            op_id if op_id is not None else "-",
            _key_hash(arguments),
        )
        return
    if name in PERSONAL_DEBT_WRITE_TOOLS or name in DEBT_WRITE_TOOLS:
        logger.info(
            "mcp_write tool=%s outcome=%s code=%s operation_id=- entity_id=%s "
            "key_hash=%s",
            name,
            outcome,
            code,
            _audit_entity_id(arguments, result),
            _key_hash(arguments),
        )
        return
    if name in CRYPTO_WRITE_TOOLS:
        transaction = result.get("transaction")
        op_id = _valid_entity_id(result.get("operation_id"))
        if op_id is None and isinstance(transaction, dict):
            op_id = _valid_entity_id(transaction.get("operation_id"))
        entity_id = _valid_entity_id(arguments.get("id"))
        if entity_id is None and isinstance(transaction, dict):
            entity_id = _valid_entity_id(transaction.get("id"))
        logger.info(
            "mcp_write tool=%s outcome=%s code=%s operation_id=%s entity_id=%s "
            "key_hash=%s",
            name,
            outcome,
            code,
            op_id if op_id is not None else "-",
            entity_id if entity_id is not None else "-",
            _key_hash(arguments),
        )
        return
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
    if name == "finance_list_personal_debts":
        status = arguments.get("status")
        if status is not None and (
            not isinstance(status, str) or status not in {"open", "closed"}
        ):
            raise ValueError("неизвестный статус личного долга")
        archived = _bool_argument(arguments, "archived")
        return await mcp_personal_debts.list_debts(status, archived=archived)
    if name == "finance_get_personal_debt":
        debt_id = _require_id(arguments)
        if debt_id > MAX_SQLITE_INT:
            raise _ToolError(TOOL_NOT_FOUND)
        result = await mcp_personal_debts.get_debt(debt_id)
        if result is None:
            raise _ToolError(TOOL_NOT_FOUND)
        return result
    if name == "finance_list_debts":
        status = arguments.get("status")
        if status is not None and (
            not isinstance(status, str) or status not in {"active", "closed"}
        ):
            raise ValueError("неизвестный статус кредита")
        archived = _bool_argument(arguments, "archived")
        return await mcp_debts.list_debts(status, archived=archived)
    if name == "finance_get_debt":
        debt_id = _require_id(arguments)
        if debt_id > MAX_SQLITE_INT:
            raise _ToolError(TOOL_NOT_FOUND)
        result = await mcp_debts.get_debt(debt_id)
        if result is None:
            raise _ToolError(TOOL_NOT_FOUND)
        return result
    if name == "finance_get_debts_summary":
        return await mcp_debts.get_summary()
    if name == "finance_get_balance":
        return await mcp_balance_budget.get_balance()
    if name == "finance_get_balance_history":
        return await mcp_balance_budget.get_balance_history(
            arguments.get("date_from"), arguments.get("date_to")
        )
    if name == "finance_get_budget":
        return await mcp_balance_budget.get_budget(arguments.get("week_start"))
    if name == "finance_get_budget_settings":
        return await mcp_balance_budget.get_settings()
    if name == "finance_list_subscriptions":
        status = arguments.get("status")
        if status is None:
            status = "active"
        if not isinstance(status, str) or status not in {"active", "cancelled"}:
            raise ValueError("неизвестный статус подписки")
        return await mcp_subscriptions.list_subscriptions(status)
    if name == "finance_get_upcoming":
        return await mcp_subscriptions.get_upcoming()
    if name == "finance_get_summary":
        return await mcp_analytics.get_summary(arguments.get("month"))
    if name == "finance_get_category_comparison":
        return await mcp_analytics.get_category_comparison(
            arguments.get("month")
        )
    if name == "finance_search_operations":
        return await mcp_analytics.search_operations(
            date_from=arguments.get("date_from"),
            date_to=arguments.get("date_to"),
            date=arguments.get("date"),
            type_=arguments.get("type"),
            category=arguments.get("category"),
            category_null=arguments.get("category_null"),
            q=arguments.get("q"),
            needs_review=arguments.get("needs_review"),
            deleted=arguments.get("deleted"),
            cursor=arguments.get("cursor"),
        )
    if name == "finance_get_crypto":
        return await mcp_analytics.get_crypto()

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
