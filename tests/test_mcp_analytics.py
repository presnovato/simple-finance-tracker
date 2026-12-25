import asyncio
import hashlib
import json
import logging
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.routes import analytics as analytics_routes
from finance_bot.api.routes import summary as summary_routes
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import crypto as crypto_service
from finance_bot.services import mcp_analytics, mcp_operations
from finance_mcp import server as stdio_server

TOKEN = "finance-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {TOKEN}"}
TODAY = date(2026, 9, 21)
READ_NAMES = [
    "finance_get_week",
    "finance_get_snapshot",
    "finance_list_operations",
    "finance_list_categories",
    "finance_get_operation",
    "finance_list_personal_debts",
    "finance_get_personal_debt",
    "finance_list_debts",
    "finance_get_debt",
    "finance_get_debts_summary",
    "finance_get_balance",
    "finance_get_balance_history",
    "finance_get_budget",
    "finance_get_budget_settings",
    "finance_list_subscriptions",
    "finance_get_upcoming",
    "finance_get_summary",
    "finance_get_category_comparison",
    "finance_search_operations",
    "finance_get_crypto",
]
WRITE_NAMES = [
    "finance_create_operation",
    "finance_update_operation",
    "finance_confirm_operation",
    "finance_delete_operation",
    "finance_restore_operation",
    "finance_create_personal_debt",
    "finance_update_personal_debt",
    "finance_set_personal_debt_archived",
    "finance_pay_personal_debt",
    "finance_create_debt",
    "finance_update_debt",
    "finance_adjust_debt_balance",
    "finance_set_debt_archived",
    "finance_pay_debt",
    "finance_set_balance_anchor",
    "finance_update_budget_settings",
    "finance_create_subscription",
    "finance_update_subscription",
    "finance_cancel_subscription",
    "finance_charge_subscription",
    "finance_create_crypto_transaction",
    "finance_set_crypto_holding",
    "finance_delete_crypto_transaction",
    "finance_set_crypto_overview_visibility",
]


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(mcp_analytics, "effective_today", lambda: TODAY)
    monkeypatch.setattr(summary_routes, "effective_today", lambda: TODAY)
    monkeypatch.setattr(analytics_routes, "effective_today", lambda: TODAY)
    return TODAY


@pytest.fixture
def write_enabled(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)


@pytest.fixture
def read_enabled(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", False)


def _client(bot=None):
    return TestClient(TestServer(create_app(AllowAuthenticator(), bot=bot)))


def _rpc(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


async def _call(client, name, arguments=None):
    response = await client.post(
        "/mcp",
        data=json.dumps(_rpc(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
        )),
        headers={**AUTH_HEADERS, "Content-Type": "application/json"},
    )
    assert response.status == 200
    return (await response.json())["result"]


async def _ok(client, name, arguments=None):
    result = await _call(client, name, arguments)
    assert "isError" not in result
    return result["structuredContent"]


async def _tools_list(client):
    response = await client.post(
        "/mcp",
        data=json.dumps(_rpc("tools/list")),
        headers={**AUTH_HEADERS, "Content-Type": "application/json"},
    )
    assert response.status == 200
    return (await response.json())["result"]["tools"]


def _assert_error(result, code):
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == code
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


def _audit_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]


def _key_hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


async def _insert(
    op_date: date,
    type_: str = "расход",
    amount: str = "10",
    *,
    category: str | None = "Еда дома",
    comment: str | None = None,
    needs_review: bool = False,
    transfer_direction: str | None = None,
) -> int:
    return await queries.insert_operation(
        op_date, type_, Decimal(amount), category, comment, None,
        "mcp-test", needs_review, transfer_direction,
    )


async def _counts(*tables: str) -> dict:
    pool = connection.get_pool()
    return {
        table: (await pool.fetchrow(f"SELECT count(*) AS c FROM {table}"))["c"]
        for table in tables
    }


async def _idempotency_keys():
    rows = await connection.get_pool().fetch(
        "SELECT key FROM api_idempotency ORDER BY key"
    )
    return [row["key"] for row in rows]


async def _holdings() -> dict:
    rows = await queries.list_crypto_holdings()
    return {row["asset"]: row for row in rows}


async def test_crypto_tools_listed_with_schemas_and_annotations(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    by_name = {tool["name"]: tool for tool in tools}

    summary = by_name["finance_get_summary"]
    assert summary["inputSchema"]["additionalProperties"] is False
    assert set(summary["inputSchema"]["properties"]) == {"month"}
    assert "month" not in summary["inputSchema"].get("required", [])
    assert "ЯКОРЬ" not in summary["description"].upper()
    comparison = by_name["finance_get_category_comparison"]
    assert set(comparison["inputSchema"]["properties"]) == {"month"}
    assert comparison["inputSchema"]["additionalProperties"] is False
    search = by_name["finance_search_operations"]
    search_schema = search["inputSchema"]
    assert search_schema["additionalProperties"] is False
    assert set(search_schema["properties"]) == {
        "date_from", "date_to", "date", "type", "category", "category_null",
        "q", "needs_review", "deleted", "cursor",
    }
    assert search_schema["properties"]["q"]["maxLength"] == 100
    assert "3660" in search["description"]
    assert by_name["finance_get_crypto"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }

    expected_required = {
        "finance_create_crypto_transaction": [
            "idempotency_key", "asset", "quantity_delta", "rub_amount",
        ],
        "finance_set_crypto_holding": [
            "idempotency_key", "asset", "quantity",
        ],
        "finance_delete_crypto_transaction": ["idempotency_key", "id"],
        "finance_set_crypto_overview_visibility": [
            "idempotency_key", "visible",
        ],
    }
    for name, required in expected_required.items():
        tool = by_name[name]
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["inputSchema"]["required"] == required
        assert "idempotency_key" in tool["inputSchema"]["properties"]
        assert "dry_run" in tool["inputSchema"]["properties"]
        assert tool["annotations"]["readOnlyHint"] is False
        assert tool["annotations"]["idempotentHint"] is True
        if name == "finance_delete_crypto_transaction":
            assert tool["annotations"]["destructiveHint"] is True
            assert "confirm true" in tool["description"]
            assert "confirmation_required" in tool["description"]
        else:
            assert tool["annotations"]["destructiveHint"] is False

    create = by_name["finance_create_crypto_transaction"]
    assert "transfer" in create["description"]
    assert "cash balance" in create["description"]
    assert "without writing anything" in create["description"]
    assert create["inputSchema"]["properties"]["asset"]["type"] == "string"
    assert create["inputSchema"]["properties"]["quantity_delta"]["type"] == "string"
    assert create["inputSchema"]["properties"]["rub_amount"]["type"] == "string"
    overview = by_name["finance_set_crypto_overview_visibility"]
    assert overview["inputSchema"]["properties"]["visible"]["type"] == "boolean"


async def test_summary_matches_api_in_month_and_anchor_modes(
    sqlite_database, read_enabled, today
):
    await _insert(date(2026, 7, 5), amount="100", category="Еда дома")
    await _insert(date(2026, 7, 10), "доход", "200", category="Зарплата")
    await _insert(
        date(2026, 7, 12), "перевод", "25", category=None,
        transfer_direction="out",
    )
    await _insert(
        date(2026, 9, 10), amount="50", category="Досуг", needs_review=True,
    )
    async with _client() as client:
        for month in ("2026-07", "2026-09"):
            route = await client.get("/api/summary", params={"month": month})
            assert route.status == 200
            payload = await route.json()
            assert await _ok(
                client, "finance_get_summary", {"month": month}
            ) == payload
        default_route = await client.get("/api/summary")
        assert default_route.status == 200
        default_payload = await default_route.json()
        assert await _ok(client, "finance_get_summary") == default_payload
        assert default_payload["month"] == "2026-09"
        assert default_payload["period_mode"] == "month"
        assert default_payload["review_count"] == 1

        for bad_month in ("2026-13", "2026-1"):
            route = await client.get("/api/summary", params={"month": bad_month})
            assert route.status == 400
            result = await _call(
                client, "finance_get_summary", {"month": bad_month}
            )
            _assert_error(result, "invalid_tool_request")
            assert "YYYY-MM" in result["structuredContent"]["detail"]
        _assert_error(
            await _call(
                client, "finance_get_summary", {"month": "2026-07", "user_id": 1}
            ),
            "invalid_tool_request",
        )

        await balance_service.set_anchor(
            Decimal("1000.00"),
            date(2026, 9, 1),
            moment=datetime(2026, 9, 1, tzinfo=timezone.utc),
        )
        anchor_route = await client.get(
            "/api/summary", params={"month": "2020-01"}
        )
        assert anchor_route.status == 200
        anchor_payload = await anchor_route.json()
        assert anchor_payload["period_mode"] == "anchor"
        assert anchor_payload["period_start"] == "2026-09-01"
        assert await _ok(
            client, "finance_get_summary", {"month": "2020-01"}
        ) == anchor_payload


async def test_category_comparison_matches_api(
    sqlite_database, read_enabled, today
):
    await _insert(date(2026, 8, 10), amount="400", category="Еда дома")
    await _insert(date(2026, 9, 5), amount="1000", category="Еда дома")
    await _insert(date(2026, 9, 6), amount="500", category="Досуг")
    async with _client() as client:
        for month in ("2026-09", None):
            params = {"month": month} if month is not None else None
            route = await client.get("/api/analytics/categories", params=params)
            assert route.status == 200
            payload = await route.json()
            arguments = {"month": month} if month is not None else None
            result = await _ok(
                client, "finance_get_category_comparison", arguments
            )
            assert result == payload
            assert payload["month"] == "2026-09"
        by_name = {
            item["category"]: item
            for item in payload["categories"]
        }
        assert by_name["Еда дома"]["change"] == "600.00"
        assert by_name["Досуг"]["appeared"] is True

        for bad_month in ("2026-13", "2026-1"):
            route = await client.get(
                "/api/analytics/categories", params={"month": bad_month}
            )
            assert route.status == 400
            result = await _call(
                client, "finance_get_category_comparison",
                {"month": bad_month},
            )
            _assert_error(result, "invalid_tool_request")
            assert "YYYY-MM" in result["structuredContent"]["detail"]
        _assert_error(
            await _call(
                client, "finance_get_category_comparison",
                {"month": "2026-09", "user_id": 1},
            ),
            "invalid_tool_request",
        )


async def test_search_operations_matches_api_and_filters(
    sqlite_database, read_enabled
):
    old_id = await _insert(
        date(2025, 1, 10), amount="10", category="Еда дома",
        comment="старая",
    )
    emoji_id = await _insert(
        date(2026, 9, 20), amount="50", category=None,
        comment="ужин 🍜 с друзьями", needs_review=True,
    )
    long_id = await _insert(
        date(2026, 9, 21), "доход", "100", category="Зарплата",
        comment="x" * 100,
    )
    deleted_id = await _insert(
        date(2026, 9, 18), amount="20", category="Досуг",
        comment="удалённая",
    )
    await queries.delete_operation(deleted_id)
    del old_id, long_id

    cases = [
        (
            {"date_from": "2025-01-01", "date_to": "2026-12-31"},
            {"date_from": "2025-01-01", "date_to": "2026-12-31"},
        ),
        ({"date": "2026-09-20"}, {"date": "2026-09-20"}),
        ({"category": "Еда дома"}, {"category": "Еда дома"}),
        ({"category_null": True}, {"category_null": "true"}),
        (
            {"category": "Без категории"},
            {"category": "Без категории"},
        ),
        ({"q": "🍜"}, {"q": "🍜"}),
        ({"q": "x" * 100}, {"q": "x" * 100}),
        ({"needs_review": True}, {"needs_review": "true"}),
        ({"deleted": True}, {"deleted": "true"}),
        ({"type": "расход"}, {"type": "расход"}),
    ]
    async with _client() as client:
        for arguments, params in cases:
            route = await client.get("/api/operations", params=params)
            assert route.status == 200
            expected = await route.json()
            actual = await _ok(
                client, "finance_search_operations", arguments
            )
            assert actual == expected
        found = await _ok(
            client, "finance_search_operations", {"q": "🍜"}
        )
        assert [item["id"] for item in found["items"]] == [emoji_id]
        deleted = await _ok(
            client, "finance_search_operations", {"deleted": True}
        )
        assert [item["id"] for item in deleted["items"]] == [deleted_id]
        wide = await _ok(
            client,
            "finance_search_operations",
            {"date_from": "2025-01-01", "date_to": "2026-12-31"},
        )
        assert wide["totals"]["total_count"] == 3

        too_long_q = await _call(
            client, "finance_search_operations", {"q": "x" * 101}
        )
        _assert_error(too_long_q, "invalid_tool_request")
        assert "100" in too_long_q["structuredContent"]["detail"]
        too_wide = await _call(
            client,
            "finance_search_operations",
            {"date_from": "2000-01-01", "date_to": "2020-01-01"},
        )
        _assert_error(too_wide, "invalid_tool_request")
        assert "3660" in too_wide["structuredContent"]["detail"]

        bad_cases = [
            {"date_from": "2026-1-1"},
            {"date_to": "20260921"},
            {"date": "2026-13-01"},
            {"date_from": "2026-09-30", "date_to": "2026-09-01"},
            {"type": "возврат"},
            {"category": ""},
            {"category": 1},
            {"category_null": "true"},
            {"q": "x" * 101},
            {"q": 123},
            {"needs_review": 1},
            {"deleted": "yes"},
            {"cursor": ""},
            {"cursor": 1},
            {"cursor": "!!!"},
            {"user_id": 1},
        ]
        for arguments in bad_cases:
            _assert_error(
                await _call(client, "finance_search_operations", arguments),
                "invalid_tool_request",
            )


async def test_search_operations_pagination_cursor_matches_api(
    sqlite_database, read_enabled
):
    for index in range(45):
        await _insert(
            date(2026, 9, 20), amount=str(index + 1), category="Еда дома",
            comment=f"операция {index}",
        )
    async with _client() as client:
        first = await _ok(
            client, "finance_search_operations", {"date": "2026-09-20"}
        )
        assert len(first["items"]) == 40
        assert first["next_cursor"]
        assert first["totals"]["total_count"] == 45
        route_first = await client.get(
            "/api/operations", params={"date": "2026-09-20"}
        )
        assert first == await route_first.json()

        second = await _ok(
            client,
            "finance_search_operations",
            {"date": "2026-09-20", "cursor": first["next_cursor"]},
        )
        assert len(second["items"]) == 5
        assert second["next_cursor"] is None
        route_second = await client.get(
            "/api/operations",
            params={"date": "2026-09-20", "before": first["next_cursor"]},
        )
        assert second == await route_second.json()


async def test_crypto_read_matches_api(sqlite_database, read_enabled):
    await queries.insert_crypto_transaction(
        asset="BTC",
        quantity_delta=Decimal("0.5"),
        rub_amount=Decimal("1000.00"),
        op_date=date(2026, 9, 20),
        comment="покупка",
    )
    await crypto_service.set_overview_visible(False)
    async with _client() as client:
        route = await client.get("/api/crypto")
        assert route.status == 200
        payload = await route.json()
        assert await _ok(client, "finance_get_crypto") == payload
        assert payload["overview_visible"] is False
        assert payload["items"][0]["asset"] == "BTC"
        assert payload["items"][0]["quantity"] == "0.5"
        assert payload["transactions"][0]["rub_amount"] == "1000.00"
        _assert_error(
            await _call(client, "finance_get_crypto", {"user_id": 1}),
            "invalid_tool_request",
        )


async def test_crypto_create_matches_tma_and_moves_money(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        tma_response = await client.post(
            "/api/crypto/transactions",
            json={
                "asset": "btc",
                "quantity_delta": "0.01",
                "rub_amount": "5000.00",
                "op_date": "2026-09-20",
                "comment": "tma",
            },
        )
        assert tma_response.status == 201
        tma_transaction = await tma_response.json()
        tma_operation = await queries.get_operation(
            tma_transaction["operation_id"]
        )

        created = await _ok(
            client,
            "finance_create_crypto_transaction",
            {
                "idempotency_key": "s14-create-key1",
                "asset": "btc",
                "quantity_delta": "0.01",
                "rub_amount": "5000.00",
                "op_date": "2026-09-20",
                "comment": "tma",
            },
        )
        assert created["created"] is True
        assert created["replayed"] is False
        assert created["transaction"]["asset"] == "BTC"
        assert created["transaction"]["quantity_delta"] == "0.01"
        assert created["transaction"]["rub_amount"] == "5000.00"
        assert created["transaction"]["comment"] == "tma"
        assert created["operation"]["id"] == (
            created["transaction"]["operation_id"]
        )
        assert created["operation"]["comment"] == "tma"
        for key in ("id", "operation_id"):
            assert created["transaction"][key] != tma_transaction[key]
        ignore_transaction = {"id", "operation_id"}
        assert {
            key: value for key, value in created["transaction"].items()
            if key not in ignore_transaction
        } == {
            key: value for key, value in tma_transaction.items()
            if key not in ignore_transaction
        }
        mcp_operation = await queries.get_operation(
            created["transaction"]["operation_id"]
        )
        ignore_operation = {"id", "created_at"}
        assert {
            key: value for key, value in mcp_operation.items()
            if key not in ignore_operation
        } == {
            key: value for key, value in tma_operation.items()
            if key not in ignore_operation
        }
        assert mcp_operation["type"] == "перевод"
        assert mcp_operation["category"] is None
        assert mcp_operation["transfer_direction"] == "out"
        assert mcp_operation["source"] == "tma-крипта"
        assert mcp_operation["needs_review"] is False
        assert (await _holdings())["BTC"]["quantity"] == Decimal("0.02")
        assert created["holding"]["quantity"] == "0.02"

        sold = await _ok(
            client,
            "finance_create_crypto_transaction",
            {
                "idempotency_key": "s14-create-sell1",
                "asset": "BTC",
                "quantity_delta": "-0.005",
                "rub_amount": "2500.00",
            },
        )
        assert sold["created"] is True
        assert sold["transaction"]["comment"] is None
        assert sold["transaction"]["op_date"] == TODAY.isoformat()
        assert sold["operation"]["comment"] == "Продажа BTC"
        assert sold["operation"]["transfer_direction"] == "in"
        assert sold["operation"]["type"] == "перевод"
        assert sold["holding"]["quantity"] == "0.015"
        assert (await _holdings())["BTC"]["quantity"] == Decimal("0.015")


async def test_crypto_create_dry_run_validation_and_idempotency(
    sqlite_database, write_enabled, today
):
    payload = {
        "asset": "btc",
        "quantity_delta": "0.01",
        "rub_amount": "5000.00",
        "op_date": "2026-09-20",
        "comment": "черновик",
    }
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_create_crypto_transaction",
            {
                **payload,
                "idempotency_key": "s14-create-dry1",
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["created"] is False
        assert preview["transaction"] == {
            "asset": "BTC",
            "quantity_delta": "0.01",
            "rub_amount": "5000.00",
            "op_date": "2026-09-20",
            "operation_id": None,
            "comment": "черновик",
        }
        assert preview["operation"] == {
            "op_date": "2026-09-20",
            "type": "перевод",
            "amount": "5000.00",
            "category": None,
            "comment": "черновик",
            "account": None,
            "transfer_direction": "out",
            "source": "tma-крипта",
            "needs_review": False,
        }
        assert preview["holding"] == {
            "asset": "BTC",
            "quantity": "0.01",
            "previous_quantity": "0",
            "created": True,
        }
        assert await _counts(
            "operations", "crypto_transactions", "crypto_holdings",
            "api_idempotency",
        ) == {
            "operations": 0,
            "crypto_transactions": 0,
            "crypto_holdings": 0,
            "api_idempotency": 0,
        }

        bad_cases = [
            ({**payload, "quantity_delta": "0"}, "нулев"),
            ({**payload, "quantity_delta": 0.5}, "строкой"),
            ({**payload, "asset": "биткоин"}, "asset"),
            ({**payload, "rub_amount": 5000}, "rub_amount must be a string"),
            ({**payload, "rub_amount": 5000.5}, "rub_amount must be a string"),
            ({**payload, "op_date": "2026-13-01"}, "YYYY-MM-DD"),
            ({**payload, "comment": "x" * 501}, "comment"),
            ({**payload, "quantity_delta": "-1"}, "нельзя продать"),
            (
                {k: v for k, v in payload.items() if k != "asset"},
                "asset",
            ),
            ({**payload, "user_id": 1}, "unexpected argument"),
            ({**payload, "dry_run": "yes"}, "dry_run must be a boolean"),
        ]
        for bad, detail_part in bad_cases:
            arguments = dict(bad)
            arguments.setdefault("idempotency_key", "s14-create-bad1")
            result = await _call(
                client, "finance_create_crypto_transaction", arguments
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        short_key = await _call(
            client,
            "finance_create_crypto_transaction",
            {**payload, "idempotency_key": "short"},
        )
        _assert_error(short_key, "invalid_tool_request")
        assert await _idempotency_keys() == []
        assert await _counts("operations", "crypto_transactions") == {
            "operations": 0,
            "crypto_transactions": 0,
        }

        key = "s14-create-idem1"
        arguments = {**payload, "idempotency_key": key}
        first = await _ok(
            client, "finance_create_crypto_transaction", arguments
        )
        assert first["created"] is True
        assert first["replayed"] is False
        transaction_id = first["transaction"]["id"]
        operation_id = first["transaction"]["operation_id"]
        assert await _idempotency_keys() == [
            f"mcp:finance_create_crypto_transaction:{key}"
        ]

        replayed = await _ok(
            client, "finance_create_crypto_transaction", arguments
        )
        assert replayed["replayed"] is True
        assert replayed["transaction"]["id"] == transaction_id
        assert replayed["transaction"]["operation_id"] == operation_id
        assert (await _holdings())["BTC"]["quantity"] == Decimal("0.01")
        assert await _counts("operations", "crypto_transactions") == {
            "operations": 1,
            "crypto_transactions": 1,
        }

        conflict = await _call(
            client,
            "finance_create_crypto_transaction",
            {**arguments, "rub_amount": "6000.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert await _counts("operations", "crypto_transactions") == {
            "operations": 1,
            "crypto_transactions": 1,
        }
        assert (await _holdings())["BTC"]["quantity"] == Decimal("0.01")

        retry_key = "s14-create-retry1"
        failed = await _call(
            client,
            "finance_create_crypto_transaction",
            {
                **payload,
                "quantity_delta": "0",
                "idempotency_key": retry_key,
            },
        )
        _assert_error(failed, "invalid_tool_request")
        retried = await _ok(
            client,
            "finance_create_crypto_transaction",
            {**payload, "quantity_delta": "0.02", "idempotency_key": retry_key},
        )
        assert retried["created"] is True
        assert await _counts("operations", "crypto_transactions") == {
            "operations": 2,
            "crypto_transactions": 2,
        }
        assert (await _holdings())["BTC"]["quantity"] == Decimal("0.03")
        assert await _idempotency_keys() == [
            f"mcp:finance_create_crypto_transaction:{key}",
            f"mcp:finance_create_crypto_transaction:{retry_key}",
        ]


async def test_set_crypto_holding_matches_tma_creates_missing_and_dry_run(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        tma_route = await client.patch(
            "/api/crypto/holdings/SOL", json={"quantity": "2.5"}
        )
        assert tma_route.status == 200
        assert (await tma_route.json())["quantity"] == "2.5"
        assert (await _holdings())["SOL"]["quantity"] == Decimal("2.5")

        preview = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-dry1",
                "asset": "doge",
                "quantity": "100",
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["updated"] is False
        assert preview["created"] is True
        assert preview["before"] is None
        assert preview["after"]["asset"] == "DOGE"
        assert preview["after"]["quantity"] == "100"
        assert preview["after"]["updated_at"] is None
        assert "DOGE" not in await _holdings()
        assert await _idempotency_keys() == []

        created = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-key1",
                "asset": "doge",
                "quantity": "100",
            },
        )
        assert created["updated"] is True
        assert created["created"] is True
        assert created["holding"]["asset"] == "DOGE"
        assert created["holding"]["quantity"] == "100"
        assert (await _holdings())["DOGE"]["quantity"] == Decimal("100")
        assert await _idempotency_keys() == [
            "mcp:finance_set_crypto_holding:s14-hold-key1"
        ]

        updated = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-key2",
                "asset": "SOL",
                "quantity": "1.5",
            },
        )
        assert updated["updated"] is True
        assert updated["created"] is False
        assert updated["holding"]["quantity"] == "1.5"

        existing_dry = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-dry2",
                "asset": "DOGE",
                "quantity": "0",
                "dry_run": True,
            },
        )
        assert existing_dry["created"] is False
        assert existing_dry["before"]["quantity"] == "100"
        assert existing_dry["after"]["quantity"] == "0"
        assert existing_dry["after"]["updated_at"] is not None
        assert (await _holdings())["DOGE"]["quantity"] == Decimal("100")

        zero = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-key3",
                "asset": "DOGE",
                "quantity": "0",
            },
        )
        assert zero["holding"]["quantity"] == "0"
        assert (await _holdings())["DOGE"]["quantity"] == Decimal("0")

        replayed = await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-key3",
                "asset": "DOGE",
                "quantity": "0",
            },
        )
        assert replayed["replayed"] is True
        conflict = await _call(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": "s14-hold-key3",
                "asset": "DOGE",
                "quantity": "5",
            },
        )
        _assert_error(conflict, "idempotency_conflict")

        bad_cases = [
            ({"asset": "биткоин", "quantity": "1"}, "asset"),
            ({"asset": "BTC", "quantity": "-1"}, "отрицательным"),
            ({"asset": "BTC", "quantity": 1.5}, "строкой"),
            ({"asset": "BTC"}, "quantity"),
            ({"asset": "BTC", "quantity": "1", "user_id": 1}, "unexpected"),
            ({"asset": "BTC", "quantity": "1", "dry_run": "yes"}, "boolean"),
        ]
        for body, detail_part in bad_cases:
            result = await _call(
                client,
                "finance_set_crypto_holding",
                {"idempotency_key": "s14-hold-bad1", **body},
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        assert (await _counts("operations"))["operations"] == 0


async def test_delete_crypto_transaction_confirmation_rollback_and_repeat(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        tma_response = await client.post(
            "/api/crypto/transactions",
            json={
                "asset": "BTC",
                "quantity_delta": "0.01",
                "rub_amount": "5000.00",
                "op_date": "2026-09-20",
            },
        )
        assert tma_response.status == 201
        tma_transaction = await tma_response.json()
        mcp_transaction = await queries.insert_crypto_transaction(
            asset="ETH",
            quantity_delta=Decimal("0.02"),
            rub_amount=Decimal("8000.00"),
            op_date=date(2026, 9, 20),
            comment="mcp",
        )
        before = {
            "holdings": await _holdings(),
            "operations": await _counts("operations", "crypto_transactions"),
        }

        no_confirm = await _call(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": "s14-del-noconf1",
                "id": mcp_transaction["id"],
            },
        )
        _assert_error(no_confirm, "confirmation_required")
        payload = no_confirm["structuredContent"]
        assert payload["transaction"]["id"] == mcp_transaction["id"]
        assert payload["transaction"]["operation_id"] == (
            mcp_transaction["operation_id"]
        )
        assert payload["holding"] == {
            "asset": "ETH",
            "quantity": "0.02",
            "new_quantity": "0",
        }
        assert await _holdings() == before["holdings"]
        assert await _counts("operations", "crypto_transactions") == (
            before["operations"]
        )
        assert await _idempotency_keys() == []

        _assert_error(
            await _call(
                client,
                "finance_delete_crypto_transaction",
                {
                    "idempotency_key": "s14-del-noconf2",
                    "id": mcp_transaction["id"],
                    "confirm": False,
                },
            ),
            "confirmation_required",
        )
        preview = await _ok(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": "s14-del-dry1",
                "id": mcp_transaction["id"],
                "confirm": True,
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["deleted"] is False
        assert preview["transaction"]["id"] == mcp_transaction["id"]
        assert preview["holding"]["new_quantity"] == "0"
        assert await _holdings() == before["holdings"]
        assert await _idempotency_keys() == []

        for arguments, code, detail_part in (
            (
                {
                    "idempotency_key": "s14-del-bad0001",
                    "id": mcp_transaction["id"],
                    "confirm": "yes",
                },
                "invalid_tool_request",
                "confirm must be a boolean",
            ),
            (
                {"idempotency_key": "s14-del-bad0001", "id": 0, "confirm": True},
                "invalid_tool_request",
                "positive integer",
            ),
            (
                {"idempotency_key": "s14-del-bad0001", "id": 9999, "confirm": True},
                "not_found",
                None,
            ),
            (
                {
                    "idempotency_key": "s14-del-bad0001",
                    "id": 10**30,
                    "confirm": True,
                },
                "not_found",
                None,
            ),
            (
                {
                    "idempotency_key": "s14-del-bad0001",
                    "id": mcp_transaction["id"],
                    "confirm": True,
                    "user_id": 1,
                },
                "invalid_tool_request",
                "unexpected argument",
            ),
        ):
            result = await _call(
                client, "finance_delete_crypto_transaction", arguments
            )
            _assert_error(result, code)
            if detail_part is not None:
                assert detail_part in result["structuredContent"]["detail"]
        assert await _idempotency_keys() == []

        key = "s14-del-key1"
        arguments = {
            "idempotency_key": key,
            "id": mcp_transaction["id"],
            "confirm": True,
        }
        deleted = await _ok(
            client, "finance_delete_crypto_transaction", arguments
        )
        assert deleted["deleted"] is True
        assert deleted["transaction"]["id"] == mcp_transaction["id"]
        assert deleted["holding"]["asset"] == "ETH"
        assert deleted["holding"]["quantity"] == "0"
        holdings = await _holdings()
        assert holdings["ETH"]["quantity"] == Decimal("0")
        assert holdings["BTC"]["quantity"] == Decimal("0.01")
        assert await queries.get_crypto_transaction(
            mcp_transaction["id"]
        ) is None
        mcp_operation = await queries.get_operation(
            mcp_transaction["operation_id"], include_deleted=True
        )
        assert mcp_operation["deleted_at"] is not None
        assert await _idempotency_keys() == [
            f"mcp:finance_delete_crypto_transaction:{key}"
        ]

        replayed = await _ok(
            client, "finance_delete_crypto_transaction", arguments
        )
        assert replayed["replayed"] is True
        assert replayed["deleted"] is True
        assert replayed["transaction"]["id"] == mcp_transaction["id"]
        assert (await _holdings())["ETH"]["quantity"] == Decimal("0")
        assert await _counts("crypto_transactions") == {
            "crypto_transactions": 1
        }

        repeat_new = await _call(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": "s14-del-repeat1",
                "id": mcp_transaction["id"],
                "confirm": True,
            },
        )
        _assert_error(repeat_new, "not_found")

        conflict = await _call(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": key,
                "id": tma_transaction["id"],
                "confirm": True,
            },
        )
        _assert_error(conflict, "idempotency_conflict")
        assert await queries.get_crypto_transaction(tma_transaction["id"])

        tma_delete = await client.delete(
            f"/api/crypto/transactions/{tma_transaction['id']}"
        )
        assert tma_delete.status == 200
        assert (await tma_delete.json())["deleted"] is True
        holdings = await _holdings()
        assert holdings["BTC"]["quantity"] == Decimal("0")
        assert await queries.get_crypto_transaction(
            tma_transaction["id"]
        ) is None
        tma_operation = await queries.get_operation(
            tma_transaction["operation_id"], include_deleted=True
        )
        assert tma_operation["deleted_at"] is not None
        assert await queries.get_operation(tma_transaction["operation_id"]) is None

        broken = await queries.insert_crypto_transaction(
            asset="SOL",
            quantity_delta=Decimal("1"),
            rub_amount=Decimal("100.00"),
            op_date=date(2026, 9, 20),
            comment=None,
        )
        await queries.patch_crypto_holding("SOL", Decimal("0"))
        rollback_error = await _call(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": "s14-del-broken1",
                "id": broken["id"],
                "confirm": True,
            },
        )
        _assert_error(rollback_error, "invalid_tool_request")
        assert "нельзя продать" in rollback_error["structuredContent"]["detail"]
        assert await queries.get_crypto_transaction(broken["id"]) is not None


async def test_crypto_overview_visibility_dry_run_replay_and_validation(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_set_crypto_overview_visibility",
            {
                "idempotency_key": "s14-over-dry1",
                "visible": False,
                "dry_run": True,
            },
        )
        assert preview == {
            "dry_run": True,
            "updated": False,
            "before": {"overview_visible": True},
            "after": {"overview_visible": False},
        }
        assert await crypto_service.is_overview_visible() is True
        assert await _idempotency_keys() == []

        for arguments, detail_part in (
            (
                {"idempotency_key": "s14-over-bad1", "visible": "false"},
                "boolean",
            ),
            ({"idempotency_key": "s14-over-bad1", "visible": 1}, "boolean"),
            ({"idempotency_key": "s14-over-bad1"}, "visible"),
            (
                {
                    "idempotency_key": "s14-over-bad1",
                    "visible": True,
                    "user_id": 1,
                },
                "unexpected argument",
            ),
        ):
            result = await _call(
                client, "finance_set_crypto_overview_visibility", arguments
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        assert await _idempotency_keys() == []

        key = "s14-over-key1"
        arguments = {"idempotency_key": key, "visible": False}
        updated = await _ok(
            client, "finance_set_crypto_overview_visibility", arguments
        )
        assert updated == {"updated": True, "overview_visible": False}
        assert await crypto_service.is_overview_visible() is False
        route = await client.get("/api/crypto/overview")
        assert await route.json() == {"overview_visible": False}
        assert await _idempotency_keys() == [
            f"mcp:finance_set_crypto_overview_visibility:{key}"
        ]

        replayed = await _ok(
            client, "finance_set_crypto_overview_visibility", arguments
        )
        assert replayed["replayed"] is True
        assert replayed["overview_visible"] is False
        assert await crypto_service.is_overview_visible() is False

        conflict = await _call(
            client,
            "finance_set_crypto_overview_visibility",
            {"idempotency_key": key, "visible": True},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert await crypto_service.is_overview_visible() is False

        restored = await _ok(
            client,
            "finance_set_crypto_overview_visibility",
            {"idempotency_key": "s14-over-key2", "visible": True},
        )
        assert restored == {"updated": True, "overview_visible": True}
        assert await crypto_service.is_overview_visible() is True


async def test_crypto_write_disabled_hides_and_rejects(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    keys = {
        "finance_create_crypto_transaction": "s14-off-create1",
        "finance_set_crypto_holding": "s14-off-hold01",
        "finance_delete_crypto_transaction": "s14-off-del001",
        "finance_set_crypto_overview_visibility": "s14-off-over01",
    }
    calls = {
        "finance_create_crypto_transaction": {
            "idempotency_key": keys["finance_create_crypto_transaction"],
            "asset": "BTC",
            "quantity_delta": "0.01",
            "rub_amount": "5000.00",
        },
        "finance_set_crypto_holding": {
            "idempotency_key": keys["finance_set_crypto_holding"],
            "asset": "BTC",
            "quantity": "1",
        },
        "finance_delete_crypto_transaction": {
            "idempotency_key": keys["finance_delete_crypto_transaction"],
            "id": 1,
            "confirm": True,
        },
        "finance_set_crypto_overview_visibility": {
            "idempotency_key": keys["finance_set_crypto_overview_visibility"],
            "visible": False,
        },
    }
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        assert not set(tool["name"] for tool in tools) & set(WRITE_NAMES)
        for name, arguments in calls.items():
            result = await _call(client, name, arguments)
            _assert_error(result, "write_disabled")
    assert await _counts(
        "operations", "crypto_transactions", "crypto_holdings",
        "api_idempotency",
    ) == {
        "operations": 0,
        "crypto_transactions": 0,
        "crypto_holdings": 0,
        "api_idempotency": 0,
    }
    assert await crypto_service.is_overview_visible() is True
    lines = _audit_lines(caplog)
    assert len(lines) == 4
    for name, arguments in calls.items():
        key = keys[name]
        entity_id = "1" if name == "finance_delete_crypto_transaction" else "-"
        assert (
            f"mcp_write tool={name} outcome=rejected code=write_disabled "
            f"operation_id=- entity_id={entity_id} key_hash={_key_hash(key)}"
        ) in lines


async def test_crypto_write_audit_lines_and_no_secrets(
    sqlite_database, write_enabled, today, caplog, monkeypatch
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    create_key = "s14-audit-create1"
    hold_key = "s14-audit-hold01"
    over_key = "s14-audit-over01"
    delete_key = "s14-audit-del001"
    bad_key = "s14-audit-bad001"
    error_key = "s14-audit-err001"
    payload = {
        "asset": "BTC",
        "quantity_delta": "0.01",
        "rub_amount": "1111.11",
        "op_date": "2026-09-20",
        "comment": "секретный комментарий",
    }
    async with _client() as client:
        await _ok(
            client,
            "finance_create_crypto_transaction",
            {**payload, "idempotency_key": create_key, "dry_run": True},
        )
        created = await _ok(
            client,
            "finance_create_crypto_transaction",
            {**payload, "idempotency_key": create_key},
        )
        tx_id = created["transaction"]["id"]
        op_id = created["transaction"]["operation_id"]
        await _ok(
            client,
            "finance_create_crypto_transaction",
            {**payload, "idempotency_key": create_key},
        )
        await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": hold_key,
                "asset": "ETH",
                "quantity": "1",
                "dry_run": True,
            },
        )
        await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": hold_key,
                "asset": "ETH",
                "quantity": "1",
            },
        )
        await _ok(
            client,
            "finance_set_crypto_holding",
            {
                "idempotency_key": hold_key,
                "asset": "ETH",
                "quantity": "1",
            },
        )
        await _ok(
            client,
            "finance_set_crypto_overview_visibility",
            {"idempotency_key": over_key, "visible": False},
        )
        _assert_error(
            await _call(
                client,
                "finance_delete_crypto_transaction",
                {"idempotency_key": delete_key, "id": tx_id},
            ),
            "confirmation_required",
        )
        await _ok(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": delete_key,
                "id": tx_id,
                "confirm": True,
            },
        )
        await _ok(
            client,
            "finance_delete_crypto_transaction",
            {
                "idempotency_key": delete_key,
                "id": tx_id,
                "confirm": True,
            },
        )
        _assert_error(
            await _call(
                client,
                "finance_create_crypto_transaction",
                {
                    **payload,
                    "quantity_delta": "0",
                    "idempotency_key": bad_key,
                },
            ),
            "invalid_tool_request",
        )
        _assert_error(
            await _call(
                client,
                "finance_create_crypto_transaction",
                {
                    **payload,
                    "rub_amount": "2222.22",
                    "idempotency_key": create_key,
                },
            ),
            "idempotency_conflict",
        )

        async def boom(*_args, **_kwargs):
            raise RuntimeError("секретная ошибка")

        monkeypatch.setattr(mcp_analytics, "set_crypto_overview_visibility", boom)
        _assert_error(
            await _call(
                client,
                "finance_set_crypto_overview_visibility",
                {"idempotency_key": error_key, "visible": True},
            ),
            "internal_error",
        )

    lines = _audit_lines(caplog)
    def ok_line(tool, key, op="-", entity="-"):
        return (
            f"mcp_write tool={tool} outcome=ok code=- operation_id={op} "
            f"entity_id={entity} key_hash={_key_hash(key)}"
        )
    assert lines == [
        ok_line("finance_create_crypto_transaction", create_key),
        ok_line(
            "finance_create_crypto_transaction", create_key, str(op_id), str(tx_id)
        ),
        (
            f"mcp_write tool=finance_create_crypto_transaction outcome=replayed "
            f"code=- operation_id={op_id} entity_id={tx_id} "
            f"key_hash={_key_hash(create_key)}"
        ),
        ok_line("finance_set_crypto_holding", hold_key),
        ok_line("finance_set_crypto_holding", hold_key),
        (
            f"mcp_write tool=finance_set_crypto_holding outcome=replayed "
            f"code=- operation_id=- entity_id=- key_hash={_key_hash(hold_key)}"
        ),
        ok_line("finance_set_crypto_overview_visibility", over_key),
        (
            f"mcp_write tool=finance_delete_crypto_transaction outcome=rejected "
            f"code=confirmation_required operation_id={op_id} "
            f"entity_id={tx_id} key_hash={_key_hash(delete_key)}"
        ),
        ok_line(
            "finance_delete_crypto_transaction",
            delete_key,
            str(op_id),
            str(tx_id),
        ),
        (
            f"mcp_write tool=finance_delete_crypto_transaction outcome=replayed "
            f"code=- operation_id={op_id} entity_id={tx_id} "
            f"key_hash={_key_hash(delete_key)}"
        ),
        (
            f"mcp_write tool=finance_create_crypto_transaction outcome=rejected "
            f"code=invalid_tool_request operation_id=- entity_id=- "
            f"key_hash={_key_hash(bad_key)}"
        ),
        (
            f"mcp_write tool=finance_create_crypto_transaction outcome=rejected "
            f"code=idempotency_conflict operation_id=- entity_id=- "
            f"key_hash={_key_hash(create_key)}"
        ),
        (
            f"mcp_write tool=finance_set_crypto_overview_visibility "
            f"outcome=error code=internal_error operation_id=- entity_id=- "
            f"key_hash={_key_hash(error_key)}"
        ),
    ]
    text = "\n".join(lines)
    for secret in (
        TOKEN, create_key, hold_key, over_key, delete_key, bad_key, error_key,
        "1111.11", "2222.22", "секретный комментарий", "секретная ошибка",
        payload["asset"],
    ):
        assert secret not in text


def test_effective_today_delegates():
    assert mcp_analytics.effective_today() == mcp_operations.effective_today()


async def test_mcp_analytics_service_guards(
    sqlite_database, monkeypatch
):
    non_object = await mcp_analytics._create_crypto_transaction(
        "x", dry_run=True
    )
    assert non_object["error"] == "invalid_tool_request"
    assert "JSON-объект" in non_object["detail"]
    numeric_amount = await mcp_analytics._create_crypto_transaction(
        {"asset": "BTC", "quantity_delta": "1", "rub_amount": 100},
        dry_run=True,
    )
    assert numeric_amount["error"] == "invalid_tool_request"
    assert "rub_amount must be a string" in numeric_amount["detail"]

    assert (
        await mcp_analytics._set_crypto_holding("x", dry_run=True)
    )["error"] == "invalid_tool_request"
    unknown = await mcp_analytics._set_crypto_holding(
        {"asset": "BTC", "quantity": "1", "extra": 1}, dry_run=True
    )
    assert unknown["error"] == "invalid_tool_request"
    assert "неизвестные поля" in unknown["detail"]

    assert (
        await mcp_analytics._set_crypto_holding(
            {"asset": "BTC", "quantity": "1"}, dry_run=True
        )
    )["dry_run"] is True

    async def patch_none(_asset, _quantity):
        return None

    original_patch = queries.patch_crypto_holding
    monkeypatch.setattr(queries, "patch_crypto_holding", patch_none)
    assert (
        await mcp_analytics._set_crypto_holding(
            {"asset": "BTC", "quantity": "1"}, dry_run=False
        )
    )["error"] == "not_found"
    monkeypatch.setattr(queries, "patch_crypto_holding", original_patch)

    assert (
        await mcp_analytics._delete_crypto_transaction(
            0, confirm=True, dry_run=True
        )
    )["error"] == "not_found"
    assert (
        await mcp_analytics._delete_crypto_transaction(
            9999, confirm=True, dry_run=True
        )
    )["error"] == "not_found"
    transaction = await queries.insert_crypto_transaction(
        asset="BTC",
        quantity_delta=Decimal("1"),
        rub_amount=Decimal("100.00"),
        op_date=date(2026, 9, 20),
        comment=None,
    )
    original_delete = queries.delete_crypto_transaction
    monkeypatch.setattr(
        queries, "delete_crypto_transaction", lambda _id: _none_async()
    )
    assert (
        await mcp_analytics._delete_crypto_transaction(
            transaction["id"], confirm=True, dry_run=False
        )
    )["error"] == "not_found"
    monkeypatch.setattr(queries, "delete_crypto_transaction", original_delete)

    assert (
        await mcp_analytics._set_crypto_overview_visibility("x", dry_run=True)
    )["error"] == "invalid_tool_request"


async def _none_async():
    return None


async def test_stdio_proxies_summary_and_crypto_tools(
    sqlite_database, write_enabled, today
):
    await crypto_service.set_overview_visible(True)
    async with _client() as client:
        base_url = str(client.make_url("/")).rstrip("/")
        stdio = stdio_server.MCPServer(
            stdio_server.FinanceClient(base_url, TOKEN)
        )
        list_message = _rpc("tools/list")
        direct_response = await client.post(
            "/mcp",
            data=json.dumps(list_message),
            headers={**AUTH_HEADERS, "Content-Type": "application/json"},
        )
        direct = await direct_response.json()
        proxied = await asyncio.to_thread(stdio.handle, list_message)
        assert proxied == direct
        names = [tool["name"] for tool in proxied["result"]["tools"]]
        for name in (
            "finance_get_summary",
            "finance_get_category_comparison",
            "finance_search_operations",
            "finance_get_crypto",
            "finance_create_crypto_transaction",
            "finance_set_crypto_holding",
            "finance_delete_crypto_transaction",
            "finance_set_crypto_overview_visibility",
        ):
            assert name in names

        call_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_crypto_transaction",
                "arguments": {
                    "idempotency_key": "s14-stdio-key1",
                    "asset": "BTC",
                    "quantity_delta": "0.01",
                    "rub_amount": "5000.00",
                    "op_date": "2026-09-20",
                },
            },
            request_id=2,
        )
        result = await asyncio.to_thread(stdio.handle, call_message)
        payload = result["result"]["structuredContent"]
        assert result["result"].get("isError") is not True
        assert payload["created"] is True
        assert payload["holding"]["quantity"] == "0.01"

        summary_message = _rpc(
            "tools/call",
            {"name": "finance_get_summary", "arguments": {"month": "2026-09"}},
            request_id=3,
        )
        summary = await asyncio.to_thread(stdio.handle, summary_message)
        assert summary["result"]["structuredContent"]["month"] == "2026-09"
    assert (await _holdings())["BTC"]["quantity"] == Decimal("0.01")
