import hashlib
import json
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
from finance_bot.services import mcp_analytics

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


async def test_crypto_tools_are_removed(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
        response = await client.post(
            "/mcp",
            data=json.dumps(_rpc("tools/call", {
                "name": "finance_create_crypto_transaction",
                "arguments": {
                    "idempotency_key": "removed-tool-key", "asset": "BTC",
                },
            })),
            headers={**AUTH_HEADERS, "Content-Type": "application/json"},
        )
        retired_call = await response.json()
    names = {tool["name"] for tool in tools}
    assert not any("crypto" in name for name in names)
    assert names == set(READ_NAMES + WRITE_NAMES)
    assert retired_call["error"]["code"] == -32601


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
