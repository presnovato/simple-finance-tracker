import json
from datetime import date
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.server import create_app
from finance_bot.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES
from finance_bot.database import connection, queries

TOKEN = "finance-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


def _client():
    return TestClient(TestServer(create_app(AllowAuthenticator())))


async def _call(client, name, arguments=None):
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }
    response = await client.post(
        "/mcp",
        data=json.dumps(message),
        headers={**AUTH_HEADERS, "Content-Type": "application/json"},
    )
    assert response.status == 200
    return (await response.json())["result"]


async def _insert_expense(category: str, amount: str = "120.50") -> int:
    return await queries.insert_operation(
        date(2026, 9, 21), "расход", Decimal(amount), category,
        None, None, "mcp-test", False, None,
    )


def _assert_error(result, code):
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == code
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


async def test_new_read_tools_are_listed_with_read_only_schemas(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        response = await client.post(
            "/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
            headers={**AUTH_HEADERS, "Content-Type": "application/json"},
        )
        tools = {
            tool["name"]: tool
            for tool in (await response.json())["result"]["tools"]
        }
    assert list(tools) == [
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
    for name in (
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
    ):
        assert tools[name]["inputSchema"]["additionalProperties"] is False
        assert tools[name]["annotations"]["readOnlyHint"] is True
        assert tools[name]["annotations"]["destructiveHint"] is False
    assert tools["finance_list_categories"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }
    operation_schema = tools["finance_get_operation"]["inputSchema"]
    assert operation_schema["required"] == ["id"]
    assert operation_schema["properties"]["id"]["type"] == "integer"
    assert operation_schema["properties"]["id"]["minimum"] == 1
    assert operation_schema["properties"]["include_deleted"]["type"] == "boolean"


async def test_categories_match_api_route_and_include_archived(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    await _insert_expense("Старая категория")
    await _insert_expense(EXPENSE_CATEGORIES[0])
    pool = connection.get_pool()
    before = (await pool.fetchrow("SELECT count(*) AS c FROM operations"))["c"]
    async with _client() as client:
        route = await client.get("/api/categories", headers=AUTH_HEADERS)
        result = await _call(client, "finance_list_categories")
        unexpected = await _call(
            client, "finance_list_categories", {"user_id": 1}
        )
        assert route.status == 200
        route_payload = await route.json()
        assert result["structuredContent"] == route_payload
        assert json.loads(result["content"][0]["text"]) == route_payload
        assert result["structuredContent"]["expense"] == list(EXPENSE_CATEGORIES)
        assert result["structuredContent"]["income"] == list(INCOME_CATEGORIES)
        assert result["structuredContent"]["archived_expense"] == ["Старая категория"]
        assert "Старая категория" not in result["structuredContent"]["expense"]
        _assert_error(unexpected, "invalid_tool_request")
    after = (await pool.fetchrow("SELECT count(*) AS c FROM operations"))["c"]
    assert after == before


async def test_get_operation_includes_links_and_card_annotations(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    card_op, _ = await queries.post_card_operation(
        debt_id=card["id"], effect="purchase", amount=Decimal("120.50"),
        op_date=date(2026, 9, 21), category="Еда дома", comment="обед",
        source="mcp-test",
    )
    loan = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None,
    )
    loan_op_id = await _insert_expense("Еда дома", "250")
    await queries.record_debt_payment(
        loan["id"], loan_op_id, date(2026, 9, 21), Decimal("100"),
        principal_amount=Decimal("100"),
    )
    pool = connection.get_pool()
    tables = ("operations", "debts", "card_movements", "debt_payments")
    before = {
        table: (await pool.fetchrow(f"SELECT count(*) AS c FROM {table}"))["c"]
        for table in tables
    }
    async with _client() as client:
        card_result = await _call(
            client, "finance_get_operation", {"id": card_op["id"]}
        )
        loan_result = await _call(
            client, "finance_get_operation", {"id": loan_op_id}
        )
        assert card_result.get("isError") is not True
        card_payload = card_result["structuredContent"]
        assert json.loads(card_result["content"][0]["text"]) == card_payload
        assert card_payload["id"] == card_op["id"]
        assert card_payload["amount"] == "120.50"
        assert card_payload["op_date"] == "2026-09-21"
        assert isinstance(card_payload["created_at"], str)
        assert card_payload["deleted"] is False
        assert card_payload["card_effect"] == "purchase"
        assert card_payload["card_tag"] == "альфа"
        assert card_payload["card_label"] == "Альфа"
        assert card_payload["links"] == ["операция кредитной карты"]
        loan_payload = loan_result["structuredContent"]
        assert loan_payload["id"] == loan_op_id
        assert loan_payload["amount"] == "250.00"
        assert loan_payload["links"] == ["платёж по кредиту"]
        assert "card_effect" not in loan_payload
        assert loan_payload["deleted"] is False
    after = {
        table: (await pool.fetchrow(f"SELECT count(*) AS c FROM {table}"))["c"]
        for table in tables
    }
    assert after == before


async def test_get_operation_deleted_visibility(sqlite_database, monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    op_id = await _insert_expense("Еда дома")
    await queries.delete_operation(op_id)
    async with _client() as client:
        hidden = await _call(client, "finance_get_operation", {"id": op_id})
        hidden_false = await _call(
            client, "finance_get_operation",
            {"id": op_id, "include_deleted": False},
        )
        shown = await _call(
            client, "finance_get_operation",
            {"id": op_id, "include_deleted": True},
        )
        missing = await _call(client, "finance_get_operation", {"id": 999999})
        huge = await _call(client, "finance_get_operation", {"id": 10**100})
        _assert_error(hidden, "not_found")
        _assert_error(hidden_false, "not_found")
        _assert_error(missing, "not_found")
        _assert_error(huge, "not_found")
        assert shown.get("isError") is not True
        payload = shown["structuredContent"]
        assert json.loads(shown["content"][0]["text"]) == payload
        assert payload["id"] == op_id
        assert payload["deleted"] is True
        assert isinstance(payload["deleted_at"], str)


@pytest.mark.parametrize(
    ("arguments", "detail_part"),
    [
        ({}, "id"),
        ({"id": 0}, "positive integer"),
        ({"id": -1}, "positive integer"),
        ({"id": True}, "positive integer"),
        ({"id": "5"}, "positive integer"),
        ({"id": 1.5}, "positive integer"),
        ({"id": None}, "positive integer"),
        ({"id": 1, "include_deleted": "true"}, "boolean"),
        ({"id": 1, "include_deleted": None}, "boolean"),
        ({"id": 1, "user_id": 1}, "unexpected argument"),
        ({"id": 1, "extra": "x"}, "unexpected argument"),
    ],
)
async def test_get_operation_rejects_bad_arguments(
    sqlite_database, monkeypatch, arguments, detail_part
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    op_id = await _insert_expense("Еда дома")
    assert op_id == 1
    async with _client() as client:
        result = await _call(client, "finance_get_operation", arguments)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]


async def test_get_operation_unexpected_failure_is_internal_error(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)

    async def boom(*args, **kwargs):
        raise RuntimeError("secret database detail")

    monkeypatch.setattr(mcp_api.queries, "get_operation", boom)
    async with _client() as client:
        result = await _call(client, "finance_get_operation", {"id": 1})
    _assert_error(result, "internal_error")
    assert "secret database detail" not in result["content"][0]["text"]
