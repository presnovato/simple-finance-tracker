import hashlib
import json
import logging
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.routes import budget as budget_routes
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_balance_budget
from finance_bot.services import mcp_operations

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
    monkeypatch.setattr(mcp_balance_budget, "effective_today", lambda: TODAY)
    monkeypatch.setattr(budget_routes, "effective_today", lambda: TODAY)
    return TODAY


@pytest.fixture
def write_enabled(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)


@pytest.fixture
def read_enabled(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", False)


def _client():
    return TestClient(TestServer(create_app(AllowAuthenticator())))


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


async def _set_anchor(amount="1000.00"):
    await balance_service.set_anchor(
        Decimal(amount),
        date(2026, 9, 20),
        moment=datetime(2026, 9, 20, tzinfo=timezone.utc),
    )


async def _settings_rows():
    rows = await connection.get_pool().fetch(
        "SELECT key, value FROM settings ORDER BY key"
    )
    return [dict(row) for row in rows]


async def _budget_rows():
    pool = connection.get_pool()
    return {
        "template": [
            dict(row) for row in await pool.fetch(
                "SELECT * FROM weekly_budget_template ORDER BY id"
            )
        ],
        "template_categories": [
            dict(row) for row in await pool.fetch(
                "SELECT * FROM weekly_budget_template_categories ORDER BY rowid"
            )
        ],
        "weeks": [
            dict(row) for row in await pool.fetch(
                "SELECT * FROM weekly_budget_weeks ORDER BY week_start"
            )
        ],
        "week_categories": [
            dict(row) for row in await pool.fetch(
                "SELECT * FROM weekly_budget_week_categories ORDER BY week_start, rowid"
            )
        ],
    }


async def _idempotency_keys():
    rows = await connection.get_pool().fetch(
        "SELECT key FROM api_idempotency ORDER BY key"
    )
    return [row["key"] for row in rows]


async def _insert_expense(
    amount: str, op_date: date, category: str = "Еда дома"
) -> int:
    return await queries.insert_operation(
        op_date, "расход", Decimal(amount), category, None, None,
        "mcp-test", False, None,
    )


async def test_balance_budget_tools_listed_with_schemas(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    by_name = {tool["name"]: tool for tool in tools}
    for name in READ_NAMES[10:]:
        tool = by_name[name]
        assert tool["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
        }
        assert tool["inputSchema"]["additionalProperties"] is False
    assert by_name["finance_get_balance"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }
    assert by_name["finance_get_budget_settings"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }
    history = by_name["finance_get_balance_history"]["inputSchema"]
    assert history["required"] == ["date_from", "date_to"]
    assert history["properties"]["date_from"]["format"] == "date"
    budget = by_name["finance_get_budget"]
    assert budget["inputSchema"]["properties"]["week_start"]["format"] == "date"
    assert "may create the current weekly budget snapshot" in budget["description"]

    for name in WRITE_NAMES[14:20]:
        tool = by_name[name]
        assert tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        }
        assert tool["inputSchema"]["additionalProperties"] is False
        assert "idempotency_key" in tool["inputSchema"]["required"]
    anchor = by_name["finance_set_balance_anchor"]
    assert anchor["inputSchema"]["required"] == ["idempotency_key", "amount"]
    assert set(anchor["inputSchema"]["properties"]) == {
        "idempotency_key", "amount", "anchor_date", "dry_run",
    }
    assert anchor["inputSchema"]["properties"]["amount"]["type"] == "string"
    assert "changes the reference point for the current cash balance" in (
        anchor["description"]
    )
    assert "without writing anything" in anchor["description"]
    settings = by_name["finance_update_budget_settings"]
    assert settings["inputSchema"]["required"] == [
        "idempotency_key", "overall_limit",
    ]
    assert set(settings["inputSchema"]["properties"]) == {
        "idempotency_key", "overall_limit", "categories", "dry_run",
    }
    items = settings["inputSchema"]["properties"]["categories"]["items"]
    assert items["additionalProperties"] is False
    assert items["required"] == ["category"]
    assert "invalid_tool_request" in settings["description"]
    assert "can create the current week's snapshot" in settings["description"]


async def test_balance_read_matches_route_without_and_with_anchor(
    sqlite_database, read_enabled
):
    async with _client() as client:
        route = await client.get("/api/balance")
        assert route.status == 200
        assert await _ok(client, "finance_get_balance") == {
            "has_anchor": False
        }
        assert await route.json() == {"has_anchor": False}

        await _set_anchor("1000.00")
        await _insert_expense("125.50", date(2026, 9, 21))
        await _insert_expense("50.00", date(2026, 9, 22))
        route = await client.get("/api/balance")
        payload = await route.json()
        result = await _ok(client, "finance_get_balance")
        assert result == payload
        assert result["has_anchor"] is True
        assert result["anchor_date"] == "2026-09-20"
        assert result["anchor_amount"] == "1000.00"
        assert result["amount"] == "824.50"

        for arguments in ({"user_id": 1}, {"extra": True}):
            _assert_error(
                await _call(client, "finance_get_balance", arguments),
                "invalid_tool_request",
            )


async def test_balance_history_matches_route_and_enforces_bounds(
    sqlite_database, read_enabled
):
    await queries.upsert_balance_snapshot(date(2026, 9, 1), Decimal("100.00"))
    await queries.upsert_balance_snapshot(date(2026, 9, 15), Decimal("250.50"))
    await queries.upsert_balance_snapshot(date(2027, 1, 1), Decimal("400.00"))
    async with _client() as client:
        for date_from, date_to in (
            ("2026-09-01", "2026-09-30"),
            ("2026-09-01", "2027-01-01"),
            ("2026-09-10", "2026-09-10"),
            ("2026-01-01", "2027-01-01"),
        ):
            route = await client.get(
                "/api/balance/history",
                params={"date_from": date_from, "date_to": date_to},
            )
            assert route.status == 200
            expected = await route.json()
            result = await _ok(
                client,
                "finance_get_balance_history",
                {"date_from": date_from, "date_to": date_to},
            )
            assert result == expected

        for date_from, date_to in (
            ("2026-01-01", "2027-01-02"),
            ("2026-09-30", "2026-09-01"),
            ("2026-09-01", "2026-13-01"),
            ("bad", "2026-09-01"),
        ):
            route = await client.get(
                "/api/balance/history",
                params={"date_from": date_from, "date_to": date_to},
            )
            assert route.status == 400
            result = await _call(
                client,
                "finance_get_balance_history",
                {"date_from": date_from, "date_to": date_to},
            )
            _assert_error(result, "invalid_tool_request")

        for arguments in (
            {},
            {"date_from": "2026-09-01"},
            {"date_to": "2026-09-30"},
            {
                "date_from": "2026-09-01",
                "date_to": "2026-09-30",
                "user_id": 1,
            },
        ):
            _assert_error(
                await _call(
                    client, "finance_get_balance_history", arguments
                ),
                "invalid_tool_request",
            )


async def test_budget_reads_match_routes_and_validate_week_start(
    sqlite_database, read_enabled, today
):
    await budget_service.save_settings(
        Decimal("5000.00"),
        [
            {"category": "Еда дома", "limit": Decimal("2000.00")},
            {"category": "Транспорт", "limit": None},
        ],
        today=TODAY,
    )
    await _insert_expense("300.00", date(2026, 9, 21), "Еда дома")
    await _insert_expense("100.00", date(2026, 9, 21), "Жильё")
    await _insert_expense("50.00", date(2026, 9, 20), "Еда дома")
    async with _client() as client:
        route = await client.get("/api/budget")
        assert route.status == 200
        payload = await route.json()
        result = await _ok(client, "finance_get_budget")
        assert result == payload
        assert result["configured"] is True
        assert result["week_start"] == "2026-09-21"
        assert result["selected_spent"] == "300.00"
        assert result["total_spent"] == "400.00"
        assert result["outside_spent"] == "100.00"

        explicit = await _ok(
            client, "finance_get_budget", {"week_start": "2026-09-21"}
        )
        assert explicit == payload

        previous_route = await client.get(
            "/api/budget", params={"week_start": "2026-09-14"}
        )
        previous = await previous_route.json()
        previous_mcp = await _ok(
            client, "finance_get_budget", {"week_start": "2026-09-14"}
        )
        assert previous_mcp == previous
        assert previous_mcp["configured"] is False

        for week_start in ("2026-09-22", "2026-09-28", "2026-02-30", 123):
            result = await _call(
                client, "finance_get_budget", {"week_start": week_start}
            )
            _assert_error(result, "invalid_tool_request")
        _assert_error(
            await _call(
                client, "finance_get_budget", {"week_start": None, "user_id": 1}
            ),
            "invalid_tool_request",
        )

        settings_route = await client.get("/api/budget/settings")
        assert settings_route.status == 200
        settings_payload = await settings_route.json()
        assert await _ok(client, "finance_get_budget_settings") == settings_payload
        for arguments in ({"user_id": 1}, {"x": 1}):
            _assert_error(
                await _call(client, "finance_get_budget_settings", arguments),
                "invalid_tool_request",
            )

        await connection.get_pool().execute(
            "DELETE FROM weekly_budget_template_categories"
        )
        await connection.get_pool().execute(
            "DELETE FROM weekly_budget_template"
        )
        empty_route = await client.get("/api/budget/settings")
        assert await empty_route.json() == {
            "overall_limit": None, "categories": [],
        }
        assert await _ok(client, "finance_get_budget_settings") == {
            "overall_limit": None, "categories": [],
        }


async def test_budget_read_creates_current_week_snapshot_only(
    sqlite_database, read_enabled, today
):
    await budget_service.save_settings(
        Decimal("3000.00"),
        [{"category": "Еда дома", "limit": Decimal("1500.00")}],
        today=date(2026, 9, 14),
    )
    assert [
        row["week_start"] for row in (await _budget_rows())["weeks"]
    ] == ["2026-09-14"]
    async with _client() as client:
        old_week = await _ok(
            client, "finance_get_budget", {"week_start": "2026-09-07"}
        )
        assert old_week["configured"] is False
        assert [
            row["week_start"] for row in (await _budget_rows())["weeks"]
        ] == ["2026-09-14"]

        current = await _ok(client, "finance_get_budget")
        assert current["configured"] is True
        assert current["week_start"] == "2026-09-21"
        weeks = (await _budget_rows())["weeks"]
        assert [row["week_start"] for row in weeks] == [
            "2026-09-14", "2026-09-21",
        ]
        current_row = weeks[1]
        assert current_row["overall_limit"] == 300000
        categories = (await _budget_rows())["week_categories"]
        current_categories = [
            row for row in categories if row["week_start"] == "2026-09-21"
        ]
        assert current_categories == [
            {
                "week_start": "2026-09-21",
                "category": "Еда дома",
                "weekly_limit": 150000,
            }
        ]


async def test_set_anchor_dry_run_apply_replay_and_conflict(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-dry-1",
                "amount": "250.50",
                "anchor_date": "2026-09-21",
                "dry_run": True,
            },
        )
        assert preview == {
            "dry_run": True,
            "updated": False,
            "before": {"has_anchor": False},
            "after": {
                "amount": "250.50",
                "anchor_date": "2026-09-21",
                "anchor_amount": "250.50",
                "has_anchor": True,
            },
        }
        assert await _settings_rows() == []
        assert await _idempotency_keys() == []

        arguments = {
            "idempotency_key": "s12-anchor-key-1",
            "amount": "250.50",
            "anchor_date": "2026-09-21",
        }
        applied = await _ok(client, "finance_set_balance_anchor", arguments)
        assert applied == {
            "updated": True,
            "balance": {
                "amount": "250.50",
                "anchor_date": "2026-09-21",
                "anchor_amount": "250.50",
                "has_anchor": True,
            },
        }
        route = await client.get("/api/balance")
        assert await route.json() == applied["balance"]
        stored = await _settings_rows()
        assert await _idempotency_keys() == [
            "mcp:finance_set_balance_anchor:s12-anchor-key-1"
        ]

        replayed = await _ok(client, "finance_set_balance_anchor", arguments)
        assert replayed["replayed"] is True
        assert replayed["balance"] == applied["balance"]
        assert await _settings_rows() == stored

        conflict = await _call(
            client,
            "finance_set_balance_anchor",
            {**arguments, "amount": "300.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert await _settings_rows() == stored

        negative = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-neg-1",
                "amount": "-50.25",
                "anchor_date": "2026-09-20",
            },
        )
        assert negative["balance"]["anchor_amount"] == "-50.25"
        assert negative["balance"]["amount"] == "-50.25"
        route = await client.get("/api/balance")
        assert await route.json() == negative["balance"]


async def test_anchor_matches_tma_route_and_defaults_date(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        route = await client.patch(
            "/api/balance",
            json={"amount": "300.00", "anchor_date": "2026-09-20"},
        )
        assert route.status == 200
        tma_payload = await route.json()
        result = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-tma-01",
                "amount": "300.00",
                "anchor_date": "2026-09-20",
            },
        )
        assert result["balance"] == tma_payload

        defaulted = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-tma-02",
                "amount": "100.00",
            },
        )
        assert defaulted["balance"]["anchor_date"] == TODAY.isoformat()

        await _set_anchor("1000.00")
        await _insert_expense("60.00", date(2026, 9, 22))
        preview = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-calc1",
                "amount": "500.00",
                "anchor_date": "2026-09-21",
                "dry_run": True,
            },
        )
        assert preview["before"]["amount"] == "940.00"
        assert preview["after"]["amount"] == "440.00"
        assert preview["after"]["anchor_amount"] == "500.00"
        assert preview["after"]["anchor_date"] == "2026-09-21"


@pytest.mark.parametrize(
    ("overrides", "detail_part"),
    [
        ({"anchor_date": "2026-09-22"}, "будущем"),
        ({"amount": 100}, "amount must be a string"),
        ({"amount": 10.5}, "amount must be a string"),
        ({"amount": True}, "amount must be a string"),
        ({"amount": "abc"}, "некорректное поле"),
        ({"anchor_date": "2026-02-30"}, "YYYY-MM-DD"),
        ({"anchor_date": 20260921}, "YYYY-MM-DD"),
        ({"dry_run": "yes"}, "dry_run must be a boolean"),
        ({"user_id": 1}, "unexpected argument"),
        ({"idempotency_key": "short"}, "idempotency_key"),
    ],
)
async def test_set_anchor_rejects_bad_arguments(
    sqlite_database, write_enabled, today, overrides, detail_part
):
    arguments = {
        "idempotency_key": "s12-anchor-bad1",
        "amount": "100.00",
        "anchor_date": "2026-09-21",
    }
    arguments.update(overrides)
    async with _client() as client:
        result = await _call(
            client, "finance_set_balance_anchor", arguments
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await _settings_rows() == []
    assert await _idempotency_keys() == []


async def test_set_anchor_missing_amount_and_validation_keeps_key(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        missing = await _call(
            client,
            "finance_set_balance_anchor",
            {"idempotency_key": "s12-anchor-miss1"},
        )
        _assert_error(missing, "invalid_tool_request")
        missing_amount = await _call(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-miss2",
                "anchor_date": "2026-09-21",
            },
        )
        _assert_error(missing_amount, "invalid_tool_request")
        assert "amount" in missing_amount["structuredContent"]["detail"]

        failed = await _call(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-retry1",
                "amount": "100.00",
                "anchor_date": "2026-09-22",
            },
        )
        _assert_error(failed, "invalid_tool_request")
        assert await _idempotency_keys() == []
        applied = await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": "s12-anchor-retry1",
                "amount": "100.00",
                "anchor_date": "2026-09-21",
            },
        )
        assert applied["updated"] is True


async def test_update_budget_settings_dry_run_route_replay_and_conflict(
    sqlite_database, write_enabled, today
):
    arguments = {
        "idempotency_key": "s12-budget-set-1",
        "overall_limit": "50000.00",
        "categories": [
            {"category": "Транспорт", "limit": None},
            {"category": "Еда дома", "limit": "10000.00"},
        ],
    }
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_update_budget_settings",
            {**arguments, "dry_run": True},
        )
        assert preview == {
            "dry_run": True,
            "updated": False,
            "before": {"overall_limit": None, "categories": []},
            "after": {
                "overall_limit": "50000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "10000.00"},
                    {"category": "Транспорт", "limit": None},
                ],
            },
        }
        assert await _budget_rows() == {
            "template": [],
            "template_categories": [],
            "weeks": [],
            "week_categories": [],
        }
        assert await _idempotency_keys() == []

        route = await client.put(
            "/api/budget/settings",
            json={
                "overall_limit": "40000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "9000.00"},
                ],
            },
        )
        assert route.status == 200
        tma_settings = await route.json()
        same_arguments = {
            "idempotency_key": "s12-budget-tma-1",
            "overall_limit": "40000.00",
            "categories": [
                {"category": "Еда дома", "limit": "9000.00"},
            ],
        }
        result = await _ok(
            client, "finance_update_budget_settings", same_arguments
        )
        assert result == {"updated": True, "settings": tma_settings}
        route = await client.get("/api/budget/settings")
        assert await route.json() == tma_settings
        stored = await _budget_rows()
        assert await _idempotency_keys() == [
            "mcp:finance_update_budget_settings:s12-budget-tma-1"
        ]

        replayed = await _ok(
            client, "finance_update_budget_settings", same_arguments
        )
        assert replayed["replayed"] is True
        assert replayed["settings"] == tma_settings
        assert await _budget_rows() == stored

        conflict = await _call(
            client,
            "finance_update_budget_settings",
            {**same_arguments, "overall_limit": "41000.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert await _budget_rows() == stored

        applied = await _ok(
            client, "finance_update_budget_settings", arguments
        )
        assert applied["settings"] == preview["after"]
        assert await _idempotency_keys() == [
            "mcp:finance_update_budget_settings:s12-budget-set-1",
            "mcp:finance_update_budget_settings:s12-budget-tma-1",
        ]


async def test_budget_settings_table_exists_dry_run_does_not_write(
    sqlite_database, write_enabled, today
):
    await budget_service.save_settings(
        Decimal("1000.00"),
        [{"category": "Еда дома", "limit": Decimal("500.00")}],
        today=TODAY,
    )
    before = await _budget_rows()
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_update_budget_settings",
            {
                "idempotency_key": "s12-budget-dry-1",
                "overall_limit": "2000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "700.00"},
                ],
                "dry_run": True,
            },
        )
    assert preview["before"] == {
        "overall_limit": "1000.00",
        "categories": [{"category": "Еда дома", "limit": "500.00"}],
    }
    assert preview["after"] == {
        "overall_limit": "2000.00",
        "categories": [{"category": "Еда дома", "limit": "700.00"}],
    }
    assert await _budget_rows() == before
    assert await _idempotency_keys() == []


@pytest.mark.parametrize(
    ("payload", "detail_part"),
    [
        ({"overall_limit": 5000}, "должен быть строкой с числом"),
        ({"overall_limit": "abc"}, "некорректная сумма"),
        ({"overall_limit": "", "categories": []}, "некорректная сумма"),
        ({"overall_limit": "1000.00", "categories": "x"}, "должен быть списком"),
        (
            {"overall_limit": "1000.00", "categories": ["x"]},
            "ожидается JSON-объект",
        ),
        (
            {
                "overall_limit": "1000.00",
                "categories": [{"category": "Еда дома", "limit": 100}],
            },
            "должен быть строкой с числом",
        ),
        (
            {
                "overall_limit": "1000.00",
                "categories": [{"limit": "100.00"}],
            },
            "категория обязательна",
        ),
        (
            {
                "overall_limit": "1000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "100.00", "extra": 1}
                ],
            },
            "неизвестные поля",
        ),
        (
            {"overall_limit": "1000.00", "user_id": 1},
            "unexpected argument",
        ),
        (
            {"overall_limit": "1000.00", "dry_run": "yes"},
            "dry_run must be a boolean",
        ),
        (
            {"overall_limit": "1000.00", "idempotency_key": "short"},
            "idempotency_key",
        ),
    ],
)
async def test_update_budget_settings_rejects_bad_arguments(
    sqlite_database, write_enabled, today, payload, detail_part
):
    arguments = {"idempotency_key": "s12-budget-bad1", **payload}
    async with _client() as client:
        result = await _call(
            client, "finance_update_budget_settings", arguments
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await _budget_rows() == {
        "template": [],
        "template_categories": [],
        "weeks": [],
        "week_categories": [],
    }
    assert await _idempotency_keys() == []


async def test_budget_settings_categories_archived_and_unknown(
    sqlite_database, write_enabled, today
):
    await budget_service.save_settings(
        Decimal("1000.00"),
        [
            {"category": "Старая категория", "limit": Decimal("300.00")},
            {"category": "Еда дома", "limit": Decimal("500.00")},
        ],
        today=TODAY,
    )
    async with _client() as client:
        missing = await _call(
            client,
            "finance_update_budget_settings",
            {"idempotency_key": "s12-budget-miss1", "categories": []},
        )
        _assert_error(missing, "invalid_tool_request")
        assert "overall_limit" in missing["structuredContent"]["detail"]

        unknown_args = {
            "idempotency_key": "s12-budget-arch1",
            "overall_limit": "1000.00",
            "categories": [
                {"category": "Новая категория", "limit": "100.00"},
            ],
        }
        for dry_run in (True, False):
            result = await _call(
                client,
                "finance_update_budget_settings",
                {**unknown_args, "dry_run": dry_run},
            )
            _assert_error(result, "invalid_tool_request")
            assert "активной категории" in result["structuredContent"]["detail"]
        duplicate = await _call(
            client,
            "finance_update_budget_settings",
            {
                "idempotency_key": "s12-budget-arch1",
                "overall_limit": "1000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "100.00"},
                    {"category": "Еда дома", "limit": "200.00"},
                ],
            },
        )
        _assert_error(duplicate, "invalid_tool_request")
        assert "уникальными" in duplicate["structuredContent"]["detail"]
        assert await _idempotency_keys() == []

        kept = await _ok(
            client,
            "finance_update_budget_settings",
            {
                "idempotency_key": "s12-budget-arch1",
                "overall_limit": "1500.00",
                "categories": [
                    {"category": "Старая категория", "limit": "400.00"},
                    {"category": "Еда дома", "limit": "600.00"},
                ],
            },
        )
        assert kept["settings"]["categories"] == [
            {"category": "Еда дома", "limit": "600.00"},
            {"category": "Старая категория", "limit": "400.00"},
        ]

        removed = await _ok(
            client,
            "finance_update_budget_settings",
            {
                "idempotency_key": "s12-budget-arch2",
                "overall_limit": "1200.00",
                "categories": [
                    {"category": "Еда дома", "limit": "700.00"},
                ],
            },
        )
        assert removed["settings"]["categories"] == [
            {"category": "Еда дома", "limit": "700.00"},
        ]
        assert await _idempotency_keys() == [
            "mcp:finance_update_budget_settings:s12-budget-arch1",
            "mcp:finance_update_budget_settings:s12-budget-arch2",
        ]


async def test_balance_budget_write_disabled_hides_and_rejects(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        calls = [
            (
                "finance_set_balance_anchor",
                {
                    "idempotency_key": "s12-disabled-a1",
                    "amount": "100.00",
                    "anchor_date": "2026-09-21",
                },
            ),
            (
                "finance_update_budget_settings",
                {
                    "idempotency_key": "s12-disabled-b1",
                    "overall_limit": "1000.00",
                },
            ),
        ]
        for name, arguments in calls:
            result = await _call(client, name, arguments)
            _assert_error(result, "write_disabled")
    assert await _settings_rows() == []
    assert await _budget_rows() == {
        "template": [],
        "template_categories": [],
        "weeks": [],
        "week_categories": [],
    }
    assert await _idempotency_keys() == []
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 2
    assert all(
        "outcome=rejected code=write_disabled" in line
        and "operation_id=-" in line
        for line in lines
    )


async def test_mcp_balance_budget_service_guards(
    sqlite_database, monkeypatch
):
    assert mcp_balance_budget.effective_today() == mcp_operations.effective_today()

    non_object = await mcp_balance_budget._set_anchor("x", dry_run=True)
    assert non_object["error"] == "invalid_tool_request"
    assert "JSON-объект" in non_object["detail"]

    numeric_amount = await mcp_balance_budget._set_anchor(
        {"amount": 100}, dry_run=True
    )
    assert numeric_amount["error"] == "invalid_tool_request"
    assert "amount must be a string" in numeric_amount["detail"]

    budget_non_object = await mcp_balance_budget._update_budget_settings(
        "x", dry_run=True
    )
    assert budget_non_object["error"] == "invalid_tool_request"
    assert "JSON-объект" in budget_non_object["detail"]

    async def no_snapshot():
        return None

    async def no_write(*args, **kwargs):
        return None

    monkeypatch.setattr(balance_service, "get_snapshot", no_snapshot)
    monkeypatch.setattr(balance_service, "set_anchor", no_write)
    with pytest.raises(RuntimeError):
        await mcp_balance_budget._set_anchor(
            {
                "amount": "1.00",
                "anchor_date": mcp_balance_budget.effective_today().isoformat(),
            },
            dry_run=False,
        )


async def test_balance_budget_write_audit_lines(
    sqlite_database, write_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    anchor_key = "s12-audit-anchor1"
    budget_key = "s12-audit-budget1"
    async with _client() as client:
        await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": anchor_key,
                "amount": "1234.56",
                "anchor_date": "2026-09-21",
                "dry_run": True,
            },
        )
        await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": anchor_key,
                "amount": "1234.56",
                "anchor_date": "2026-09-21",
            },
        )
        await _ok(
            client,
            "finance_set_balance_anchor",
            {
                "idempotency_key": anchor_key,
                "amount": "1234.56",
                "anchor_date": "2026-09-21",
            },
        )
        _assert_error(
            await _call(
                client,
                "finance_set_balance_anchor",
                {
                    "idempotency_key": "s12-audit-anchor2",
                    "amount": "100.00",
                    "anchor_date": "2026-09-22",
                },
            ),
            "invalid_tool_request",
        )
        await _ok(
            client,
            "finance_update_budget_settings",
            {
                "idempotency_key": budget_key,
                "overall_limit": "7000.00",
                "categories": [
                    {"category": "Еда дома", "limit": "3000.00"},
                ],
            },
        )
        _assert_error(
            await _call(
                client,
                "finance_update_budget_settings",
                {
                    "idempotency_key": "s12-audit-budget2",
                    "overall_limit": "1000.00",
                    "categories": [
                        {"category": "Новая категория", "limit": "100.00"},
                    ],
                },
            ),
            "invalid_tool_request",
        )
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    anchor_hash = hashlib.sha256(anchor_key.encode("utf-8")).hexdigest()[:8]
    budget_hash = hashlib.sha256(budget_key.encode("utf-8")).hexdigest()[:8]
    assert lines[0] == (
        f"mcp_write tool=finance_set_balance_anchor outcome=ok code=- "
        f"operation_id=- key_hash={anchor_hash}"
    )
    assert lines[1] == (
        f"mcp_write tool=finance_set_balance_anchor outcome=ok code=- "
        f"operation_id=- key_hash={anchor_hash}"
    )
    assert lines[2] == (
        f"mcp_write tool=finance_set_balance_anchor outcome=replayed code=- "
        f"operation_id=- key_hash={anchor_hash}"
    )
    assert lines[3] == (
        "mcp_write tool=finance_set_balance_anchor outcome=rejected "
        "code=invalid_tool_request operation_id=- key_hash="
        + hashlib.sha256(b"s12-audit-anchor2").hexdigest()[:8]
    )
    assert lines[4] == (
        f"mcp_write tool=finance_update_budget_settings outcome=ok code=- "
        f"operation_id=- key_hash={budget_hash}"
    )
    assert lines[5] == (
        "mcp_write tool=finance_update_budget_settings outcome=rejected "
        "code=invalid_tool_request operation_id=- key_hash="
        + hashlib.sha256(b"s12-audit-budget2").hexdigest()[:8]
    )
    assert "1234.56" not in "\n".join(lines)
    assert "7000.00" not in "\n".join(lines)
    assert "Еда дома" not in "\n".join(lines)
    assert anchor_key not in "\n".join(lines)
    assert budget_key not in "\n".join(lines)
