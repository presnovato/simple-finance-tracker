import hashlib
import json
import logging
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth, schemas
from finance_bot.api import mcp as mcp_api
from finance_bot.api.server import create_app
from finance_bot.core.dates import effective_today
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import mcp_debts, mcp_operations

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
DEBT_PATCH_FIELDS = {
    "creditor", "loan_name", "contract_ref", "principal", "rate",
    "min_payment", "minimum_payment_percent", "next_payment_amount", "opened_at", "next_payment_date",
    "priority", "due_date", "maturity_date", "status",
}


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(mcp_debts, "effective_today", lambda: TODAY)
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


async def _debt(
    creditor="Сбер",
    principal="1000.00",
    *,
    kind="loan",
    card_tag=None,
    rate=None,
    min_payment=None,
    due_date=None,
):
    return await queries.insert_debt(
        creditor=creditor,
        principal=Decimal(principal),
        rate=Decimal(rate) if rate is not None else None,
        min_payment=Decimal(min_payment) if min_payment is not None else None,
        priority=None,
        due_date=due_date,
        kind=kind,
        card_tag=card_tag,
    )


async def _card(
    creditor="Альфа",
    card_tag="альфа",
    principal="1000.00",
):
    return await _debt(
        creditor, principal, kind="credit_card", card_tag=card_tag
    )


async def _set_anchor(amount="10000.00"):
    await balance_service.set_anchor(
        Decimal(amount),
        date(2026, 9, 20),
        moment=datetime(2026, 9, 20, tzinfo=timezone.utc),
    )


async def _table_rows(*tables):
    pool = connection.get_pool()
    return {
        table: [
            dict(row)
            for row in await pool.fetch(f"SELECT * FROM {table} ORDER BY 1")
        ]
        for table in tables
    }


async def _operations():
    return await connection.get_pool().fetch("SELECT * FROM operations ORDER BY id")


async def _idempotency_keys():
    rows = await connection.get_pool().fetch(
        "SELECT key FROM api_idempotency ORDER BY key"
    )
    return [row["key"] for row in rows]


async def _create_args(key="s10-create-key1", **overrides):
    arguments = {
        "idempotency_key": key,
        "creditor": "Сбер",
        "principal": "100000.00",
        "kind": "loan",
        "rate": "12.50",
        "min_payment": "5000.00",
        "opened_at": "2026-09-01",
        "next_payment_date": "2026-10-15",
        "priority": 2,
        "due_date": "2027-09-01",
    }
    arguments.update(overrides)
    return arguments


async def _card_create_args(key="s10-card-key1", **overrides):
    arguments = {
        "idempotency_key": key,
        "kind": "credit_card",
        "creditor": "Альфа",
        "card_tag": "альфа",
        "principal": "1000.00",
    }
    arguments.update(overrides)
    return arguments


async def test_debt_tools_listed_with_schemas(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    by_name = {tool["name"]: tool for tool in tools}
    for name in (
        "finance_list_debts",
        "finance_get_debt",
        "finance_get_debts_summary",
        "finance_get_balance",
        "finance_get_balance_history",
        "finance_get_budget",
        "finance_get_budget_settings",
    ):
        assert by_name[name]["annotations"]["readOnlyHint"] is True
        assert by_name[name]["annotations"]["destructiveHint"] is False
        assert by_name[name]["inputSchema"]["additionalProperties"] is False
    for name in WRITE_NAMES[9:20]:
        tool = by_name[name]
        assert tool["inputSchema"]["additionalProperties"] is False
        assert "user_id" not in tool["inputSchema"]["properties"]
        assert "idempotency_key" in tool["inputSchema"]["required"]
        assert tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        }
    assert not any("delete" in name and "debt" in name for name in by_name)
    list_schema = by_name["finance_list_debts"]["inputSchema"]
    assert list_schema["properties"]["status"]["enum"] == ["active", "closed"]
    assert list_schema["properties"]["archived"]["type"] == "boolean"
    get_schema = by_name["finance_get_debt"]["inputSchema"]
    assert get_schema["required"] == ["id"]
    assert get_schema["properties"]["id"]["minimum"] == 1
    assert by_name["finance_get_debts_summary"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }
    create = by_name["finance_create_debt"]
    assert create["inputSchema"]["properties"]["kind"]["enum"] == [
        "loan", "credit_card",
    ]
    assert create["inputSchema"]["required"] == [
        "idempotency_key", "creditor", "principal",
    ]
    assert "does not change the cash balance" in create["description"]
    update = by_name["finance_update_debt"]
    changes = update["inputSchema"]["properties"]["changes"]
    assert changes["additionalProperties"] is False
    assert changes["minProperties"] == 1
    assert set(changes["properties"]) == DEBT_PATCH_FIELDS
    assert update["inputSchema"]["properties"]["expected"][
        "additionalProperties"
    ] is False
    assert "does not change the cash balance" in update["description"]
    adjust = by_name["finance_adjust_debt_balance"]
    assert adjust["inputSchema"]["required"] == [
        "idempotency_key", "id", "balance", "reason",
    ]
    assert "creates no operations" in adjust["description"]
    archive = by_name["finance_set_debt_archived"]
    assert archive["inputSchema"]["properties"]["archived"]["type"] == "boolean"
    assert archive["inputSchema"]["required"] == [
        "idempotency_key", "id", "archived",
    ]


async def test_list_debts_matches_api_route_for_status_and_archived(
    sqlite_database, read_enabled
):
    loan = await _debt("Сбер", "100000.00")
    await queries.create_debt_payment(
        loan["id"], date(2026, 9, 10), Decimal("1000.00"),
        cash_effect="already_in_balance",
        principal_amount=Decimal("800.00"),
    )
    closed = await _debt("ВТБ", "5000.00")
    await queries.patch_debt(closed["id"], {"status": "closed"})
    card = await _card("Альфа", "альфа", "1500.00")
    archived = await _card("Т-Банк", "тбанк", "2000.00")
    await queries.set_debt_archived(archived["id"], True)
    archived_closed = await _debt("Газпром", "3000.00")
    await queries.patch_debt(archived_closed["id"], {"status": "closed"})
    await queries.set_debt_archived(archived_closed["id"], True)
    before = await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    )

    async with _client() as client:
        for query, arguments in (
            ("", {}),
            ("status=active&archived=0", {"status": "active"}),
            ("status=closed&archived=0", {"status": "closed"}),
            ("archived=1", {"archived": True}),
            ("status=active&archived=1", {"status": "active", "archived": True}),
            ("status=closed&archived=1", {"status": "closed", "archived": True}),
        ):
            route = await client.get(f"/api/debts?{query}")
            assert route.status == 200
            payload = await route.json()
            result = await _ok(client, "finance_list_debts", arguments)
            assert result == payload
            assert json.loads(
                (await _call(client, "finance_list_debts", arguments))[
                    "content"
                ][0]["text"]
            ) == payload
        default_items = (await _ok(client, "finance_list_debts"))["items"]
        assert {item["id"] for item in default_items} == {
            loan["id"], closed["id"], card["id"],
        }
        by_id = {item["id"]: item for item in default_items}
        assert by_id[loan["id"]]["balance"] == "99200.00"
        assert by_id[loan["id"]]["payment_count"] == 1
        assert by_id[loan["id"]]["progress"] == "0.80"
        assert by_id[card["id"]]["kind"] == "credit_card"
        assert by_id[card["id"]]["maturity_date"] is None
        assert by_id[card["id"]]["progress"] is None
        archived_items = (
            await _ok(client, "finance_list_debts", {"archived": True})
        )["items"]
        assert {item["id"] for item in archived_items} == {
            archived["id"], archived_closed["id"],
        }
        for arguments in (
            {"status": "open"},
            {"status": "archived"},
            {"status": ""},
            {"status": 1},
            {"archived": "1"},
            {"archived": 1},
            {"archived": None},
            {"user_id": 1},
            {"extra": 1},
        ):
            result = await _call(client, "finance_list_debts", arguments)
            _assert_error(result, "invalid_tool_request")
    assert await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    ) == before


async def test_get_debt_has_forecast_history_and_matches_payments_route(
    sqlite_database, read_enabled
):
    loan = await _debt("Сбер", "10000.00")
    for pay_day, principal in ((date(2026, 8, 10), "1000.00"),
                               (date(2026, 9, 10), "1000.00")):
        await queries.create_debt_payment(
            loan["id"], pay_day, Decimal("1100.00"),
            cash_effect="already_in_balance",
            principal_amount=Decimal(principal),
        )
    card = await _card("Альфа", "альфа", "1000.00")
    await queries.set_debt_archived(card["id"], True)
    before = await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    )
    async with _client() as client:
        listed = {
            item["id"]: item
            for item in (await _ok(client, "finance_list_debts"))["items"]
        }
        result = await _ok(client, "finance_get_debt", {"id": loan["id"]})
        route = await client.get(f"/api/debts/{loan['id']}/payments")
        assert route.status == 200
        route_items = (await route.json())["items"]
        history = result.pop("history")
        assert history == route_items
        assert result == listed[loan["id"]]
        assert result["balance"] == "8000.00"
        assert result["payment_count"] == 2
        assert result["history_count"] == 2
        assert result["forecast_date"] is not None
        assert len(history) == 2
        assert history[0]["kind"] == "payment"

        card_result = await _ok(client, "finance_get_debt", {"id": card["id"]})
        assert card_result["archived"] is True
        assert card_result["kind"] == "credit_card"
        assert card_result["maturity_date"] is None
        assert card_result["forecast_date"] is None
        assert card_result["progress"] is None
        assert card_result["history"] == []

        for missing in (999999, 10**100):
            _assert_error(
                await _call(client, "finance_get_debt", {"id": missing}),
                "not_found",
            )
        for arguments in (
            {},
            {"id": 0},
            {"id": -1},
            {"id": True},
            {"id": "5"},
            {"id": 1.5},
            {"id": None},
            {"id": loan["id"], "user_id": 1},
            {"id": loan["id"], "extra": 1},
        ):
            result = await _call(client, "finance_get_debt", arguments)
            _assert_error(result, "invalid_tool_request")
    assert await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    ) == before


async def test_debts_summary_matches_api_route_and_reads_do_not_write(
    sqlite_database, read_enabled
):
    loan = await _debt("Сбер", "10000.00")
    await queries.create_debt_payment(
        loan["id"], date(2026, 9, 10), Decimal("1000.00"),
        cash_effect="already_in_balance",
        principal_amount=Decimal("800.00"),
    )
    await _card("Альфа", "альфа", "1500.00")
    before = await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    )
    async with _client() as client:
        route = await client.get("/api/debts/summary")
        assert route.status == 200
        payload = await route.json()
        result = await _ok(client, "finance_get_debts_summary")
        assert result == payload
        assert result["total_principal"] == "10000.00"
        assert result["total_balance"] == "10700.00"
        assert result["card_balance"] == "1500.00"
        assert result["total_paid"] == "800.00"
        assert result["active_count"] == 2
        assert len(result["curve"]) == 181
        today = next(point for point in result["curve"] if point["date"] == effective_today().isoformat())
        assert today["loans_actual"] == "9200.00"
        assert today["cards_actual"] == "1500.00"
        assert today["loans_forecast"] is None
        assert today["cards_forecast"] is None
        for arguments in ({"extra": 1}, {"status": "active"}):
            _assert_error(
                await _call(client, "finance_get_debts_summary", arguments),
                "invalid_tool_request",
            )
    assert await _table_rows(
        "debts", "debt_payments", "card_movements", "operations",
        "api_idempotency",
    ) == before


async def test_write_disabled_hides_and_rejects_debt_writes(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    loan = await _debt("Сбер", "10000.00")
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        listed = await _ok(client, "finance_list_debts")
        assert [item["id"] for item in listed["items"]] == [loan["id"]]
        calls = [
            ("finance_create_debt", await _create_args(key="s10-disabled-c1")),
            (
                "finance_update_debt",
                {
                    "idempotency_key": "s10-disabled-u1",
                    "id": loan["id"],
                    "changes": {"creditor": "ВТБ"},
                },
            ),
            (
                "finance_adjust_debt_balance",
                {
                    "idempotency_key": "s10-disabled-a1",
                    "id": loan["id"],
                    "balance": "900.00",
                    "reason": "сверка",
                },
            ),
            (
                "finance_set_debt_archived",
                {
                    "idempotency_key": "s10-disabled-r1",
                    "id": loan["id"],
                    "archived": True,
                },
            ),
        ]
        for name, arguments in calls:
            result = await _call(client, name, arguments)
            _assert_error(result, "write_disabled")
        assert await _operations() == []
        assert await connection.get_pool().fetch("SELECT * FROM debt_payments") == []
        assert await _idempotency_keys() == []
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 4
    assert all(
        "outcome=rejected code=write_disabled" in line
        and "operation_id=-" in line
        for line in lines
    )
    assert "tool=finance_create_debt" in lines[0]
    assert "entity_id=-" in lines[0]
    assert "tool=finance_update_debt" in lines[1]
    assert f"entity_id={loan['id']}" in lines[1]


async def test_create_debt_dry_run_replay_conflict_and_no_money_movement(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    before = await _table_rows("debts", "operations", "api_idempotency")
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = await _create_args(key="s10-create-key1")
        preview = await _ok(
            client, "finance_create_debt", {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["created"] is False
        assert preview["debt"]["creditor"] == "Сбер"
        assert preview["debt"]["kind"] == "loan"
        assert preview["debt"]["principal"] == "100000.00"
        assert preview["debt"]["balance"] == "100000.00"
        assert preview["debt"]["rate"] == "12.50"
        assert preview["debt"]["opened_at"] == "2026-09-01"
        assert preview["debt"]["due_date"] == "2027-09-01"
        assert preview["debt"]["priority"] == 2
        assert preview["debt"]["status"] == "active"
        assert preview["debt"]["archived"] is False
        assert "id" not in preview["debt"]
        assert await _table_rows(
            "debts", "operations", "api_idempotency"
        ) == before

        created = await _ok(client, "finance_create_debt", arguments)
        assert created["created"] is True
        assert created["replayed"] is False
        debt = created["debt"]
        assert isinstance(debt["id"], int)
        assert debt["principal"] == "100000.00"
        assert debt["balance"] == "100000.00"
        assert debt["maturity_date"] == "2027-09-01"
        assert debt["payment_count"] == 0
        assert debt["progress"] == "0.00"
        assert debt["archived"] is False
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        assert await _idempotency_keys() == [
            "mcp:finance_create_debt:s10-create-key1"
        ]

        replayed = await _ok(client, "finance_create_debt", arguments)
        assert replayed["created"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == debt
        assert len(await queries.list_debts()) == 1

        conflict = await _call(
            client, "finance_create_debt",
            {**arguments, "creditor": "Другой банк"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.list_debts()) == 1
        assert await _idempotency_keys() == [
            "mcp:finance_create_debt:s10-create-key1"
        ]


async def test_create_credit_card_duplicate_tag_conflict_and_bad_tag(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = await _card_create_args(key="s10-card-key1")
        preview = await _ok(
            client, "finance_create_debt", {**arguments, "dry_run": True},
        )
        assert preview["created"] is False
        assert preview["debt"]["kind"] == "credit_card"
        assert preview["debt"]["card_tag"] == "альфа"
        assert preview["debt"]["balance"] == "1000.00"
        assert await queries.list_debts() == []

        created = await _ok(client, "finance_create_debt", arguments)
        assert created["created"] is True
        card = created["debt"]
        assert card["kind"] == "credit_card"
        assert card["card_tag"] == "альфа"
        assert card["balance"] == "1000.00"
        assert card["maturity_date"] is None
        assert card["forecast_date"] is None
        assert card["progress"] is None
        assert card["payment_count"] == 0
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]

        duplicate = await _call(
            client, "finance_create_debt",
            await _card_create_args(key="s10-card-key2", creditor="Альфа 2"),
        )
        _assert_error(duplicate, "conflict")
        assert duplicate["structuredContent"]["detail"] == (
            "карта с таким тегом уже есть"
        )
        assert len(await queries.list_debts()) == 1
        assert "mcp:finance_create_debt:s10-card-key2" not in (
            await _idempotency_keys()
        )

        for overrides, detail_part in (
            ({"card_tag": "плохой тег!"}, "тег"),
            ({"card_tag": " "}, "тег"),
            ({"card_tag": None}, "тег"),
            ({"card_tag": 123}, "card_tag must be a string"),
        ):
            result = await _call(
                client, "finance_create_debt",
                await _card_create_args(key="s10-card-bad1", **overrides),
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        assert len(await queries.list_debts()) == 1
        assert await _operations() == []


@pytest.mark.parametrize(
    ("overrides", "detail_part"),
    [
        ({"principal": 100}, "principal must be a string"),
        ({"principal": 10.5}, "principal must be a string"),
        ({"principal": "0"}, "диапазона"),
        ({"principal": "bad"}, "сумма"),
        ({"creditor": None}, "creditor"),
        ({"creditor": "x" * 121}, "creditor"),
        ({"kind": "credit"}, "вид долга"),
        ({"rate": 12}, "rate must be a string"),
        ({"rate": "abc"}, "ставка"),
        ({"min_payment": 100}, "min_payment must be a string"),
        ({"min_payment": "bad"}, "сумма"),
        ({"next_payment_amount": 100}, "next_payment_amount must be a string"),
        ({"opened_at": "2026-02-30"}, "YYYY-MM-DD"),
        ({"next_payment_date": "bad"}, "next_payment_date"),
        ({"due_date": "bad"}, "YYYY-MM-DD"),
        (
            {"due_date": "2027-01-01", "maturity_date": "2027-02-01"},
            "совпадать",
        ),
        ({"priority": 0}, "priority"),
        ({"priority": 1000}, "priority"),
        ({"priority": "abc"}, "priority"),
        ({"loan_name": 1}, "loan_name must be a string"),
        ({"dry_run": "yes"}, "dry_run must be a boolean"),
        ({"user_id": 1}, "unexpected argument"),
        ({"extra": 1}, "unexpected argument"),
        ({"idempotency_key": "short"}, "idempotency_key"),
        ({"idempotency_key": "bad key 123"}, "idempotency_key"),
    ],
)
async def test_create_debt_rejects_bad_arguments(
    sqlite_database, write_enabled, today, overrides, detail_part
):
    arguments = await _create_args()
    arguments.update(overrides)
    if "idempotency_key" in overrides:
        arguments["idempotency_key"] = overrides["idempotency_key"]
    async with _client() as client:
        result = await _call(client, "finance_create_debt", arguments)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await queries.list_debts() == []
    assert await _idempotency_keys() == []


async def test_create_debt_bad_schema_does_not_consume_key(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        failed = await _call(
            client, "finance_create_debt",
            await _create_args(key="s10-retry-key1", kind="bad"),
        )
        _assert_error(failed, "invalid_tool_request")
        created = await _ok(
            client, "finance_create_debt",
            await _create_args(key="s10-retry-key1"),
        )
    assert created["created"] is True


async def test_update_debt_dry_run_expected_conflict_and_validation(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    loan = await _debt("Сбер", "10000.00")
    await queries.create_debt_payment(
        loan["id"], date(2026, 9, 10), Decimal("6000.00"),
        cash_effect="already_in_balance",
        principal_amount=Decimal("6000.00"),
    )
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = {
            "idempotency_key": "s10-update-key1",
            "id": loan["id"],
            "changes": {
                "creditor": "Сбер Банк",
                "principal": "9000.00",
                "next_payment_amount": "2500.00",
                "next_payment_date": "2026-10-15",
                "priority": 1,
                "maturity_date": "2027-01-01",
                "due_date": "2027-01-01",
                "status": "closed",
            },
        }
        preview = await _ok(
            client, "finance_update_debt", {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["updated"] is False
        assert preview["before"]["creditor"] == "Сбер"
        assert preview["before"]["balance"] == "4000.00"
        assert preview["after"]["creditor"] == "Сбер Банк"
        assert preview["after"]["principal"] == "9000.00"
        assert preview["after"]["balance"] == "4000.00"
        assert preview["after"]["next_payment_amount"] == "2500.00"
        assert preview["after"]["next_payment_date"] == "2026-10-15"
        assert preview["after"]["priority"] == 1
        assert preview["after"]["status"] == "closed"
        stored = await queries.get_debt(loan["id"])
        assert stored["creditor"] == "Сбер"
        assert stored["balance"] == Decimal("4000.00")
        assert await _idempotency_keys() == []

        updated = await _ok(client, "finance_update_debt", arguments)
        assert updated["updated"] is True
        assert updated["debt"]["creditor"] == "Сбер Банк"
        assert updated["debt"]["principal"] == "9000.00"
        assert updated["debt"]["balance"] == "4000.00"
        assert updated["debt"]["next_payment_amount"] == "2500.00"
        assert updated["debt"]["next_payment_date"] == "2026-10-15"
        assert updated["debt"]["priority"] == 1
        assert updated["debt"]["maturity_date"] == "2027-01-01"
        assert updated["debt"]["status"] == "closed"
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        assert await _idempotency_keys() == [
            "mcp:finance_update_debt:s10-update-key1"
        ]

        replayed = await _ok(client, "finance_update_debt", arguments)
        assert replayed["updated"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == updated["debt"]

        conflict = await _call(
            client, "finance_update_debt",
            {**arguments, "changes": {"creditor": "Другой"}},
        )
        _assert_error(conflict, "idempotency_conflict")

        expected_ok = await _ok(
            client, "finance_update_debt",
            {
                "idempotency_key": "s10-update-key2",
                "id": loan["id"],
                "changes": {"creditor": "Сбер Плюс"},
                "expected": {
                    "creditor": "Сбер Банк",
                    "loan_name": None,
                    "contract_ref": None,
                    "principal": "9000.00",
                    "rate": None,
                    "min_payment": None,
                    "next_payment_amount": "2500.00",
                    "opened_at": None,
                    "next_payment_date": "2026-10-15",
                    "priority": 1,
                    "due_date": "2027-01-01",
                    "maturity_date": "2027-01-01",
                    "status": "closed",
                },
            },
        )
        assert expected_ok["debt"]["creditor"] == "Сбер Плюс"

        conflict_expected = await _call(
            client, "finance_update_debt",
            {
                "idempotency_key": "s10-update-key3",
                "id": loan["id"],
                "changes": {"creditor": "Не должно"},
                "expected": {"principal": "10000.00"},
            },
        )
        _assert_error(conflict_expected, "conflict")
        stored = await queries.get_debt(loan["id"])
        assert stored["creditor"] == "Сбер Плюс"
        assert stored["balance"] == Decimal("4000.00")
        assert await _idempotency_keys() == [
            "mcp:finance_update_debt:s10-update-key1",
            "mcp:finance_update_debt:s10-update-key2",
        ]


async def test_update_debt_rejects_bad_arguments(
    sqlite_database, write_enabled, today
):
    loan = await _debt("Сбер", "10000.00")
    await queries.create_debt_payment(
        loan["id"], date(2026, 9, 10), Decimal("6000.00"),
        cash_effect="already_in_balance",
        principal_amount=Decimal("6000.00"),
    )
    arguments = {
        "idempotency_key": "s10-update-bad1",
        "id": loan["id"],
        "changes": {"creditor": "ВТБ"},
    }
    cases = [
        ({**arguments, "changes": {}}, "нет полей"),
        (
            {**arguments, "changes": {"principal": "3000.00"}},
            "principal не может быть меньше",
        ),
        (
            {**arguments, "changes": {"principal": 9000}},
            "principal must be a string",
        ),
        (
            {**arguments, "changes": {"min_payment": 100}},
            "min_payment must be a string",
        ),
        (
            {**arguments, "changes": {"rate": 12}},
            "rate must be a string",
        ),
        (
            {
                **arguments,
                "changes": {
                    "due_date": "2027-01-01",
                    "maturity_date": "2027-02-01",
                },
            },
            "совпадать",
        ),
        (
            {**arguments, "changes": {"status": "paused"}},
            "неизвестный статус кредита",
        ),
        (
            {**arguments, "changes": {"unknown": 1}},
            "неизвестные поля",
        ),
        (
            {**arguments, "expected": {"balance": "4000.00"}},
            "неизвестные поля expected",
        ),
        (
            {**arguments, "expected": {"principal": 9000}},
            "principal must be a string",
        ),
        (
            {**arguments, "expected": {"status": "paused"}},
            "неизвестный статус кредита",
        ),
        (
            {**arguments, "expected": {"rate": "bad"}},
            "ставка",
        ),
        (
            {**arguments, "expected": {"rate": 12}},
            "rate must be a string",
        ),
        (
            {**arguments, "expected": {"priority": True}},
            "priority",
        ),
        (
            {**arguments, "expected": {"priority": "abc"}},
            "priority",
        ),
        (
            {**arguments, "expected": {"priority": 0}},
            "priority",
        ),
        (
            {**arguments, "expected": {"due_date": "bad"}},
            "YYYY-MM-DD",
        ),
        (
            {**arguments, "expected": {"creditor": 12}},
            "creditor must be a string",
        ),
        ({**arguments, "changes": "x"}, "changes must be an object"),
        ({**arguments, "expected": "x"}, "expected"),
        ({**arguments, "dry_run": "yes"}, "dry_run must be a boolean"),
        ({**arguments, "user_id": 1}, "unexpected argument"),
        ({**arguments, "id": 0}, "id must be a positive integer"),
        ({**arguments, "id": True}, "id must be a positive integer"),
        ({**arguments, "id": "1"}, "id must be a positive integer"),
        ({**arguments, "id": 1.5}, "id must be a positive integer"),
        ({**arguments, "idempotency_key": "short"}, "idempotency_key"),
    ]
    async with _client() as client:
        for payload, detail_part in cases:
            result = await _call(client, "finance_update_debt", payload)
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        for missing in (999999, 10**100):
            _assert_error(
                await _call(
                    client, "finance_update_debt", {**arguments, "id": missing}
                ),
                "not_found",
            )
    stored = await queries.get_debt(loan["id"])
    assert stored["creditor"] == "Сбер"
    assert stored["balance"] == Decimal("4000.00")
    assert await _idempotency_keys() == []


async def test_adjust_credit_card_matches_statement_with_one_adjustment(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    card = await _card("Альфа", "альфа", "1000.00")
    await queries.patch_debt(card["id"], {"minimum_payment_percent": Decimal("5")})
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = {
            "idempotency_key": "s10-adjust-key1",
            "id": card["id"],
            "balance": "2500.50",
            "date": "2026-09-20",
            "reason": "Сверил с выпиской",
        }
        preview = await _ok(
            client, "finance_adjust_debt_balance",
            {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["adjusted"] is False
        assert preview["before"]["balance"] == "1000.00"
        assert preview["after"]["balance"] == "2500.50"
        assert preview["after"]["next_payment_amount"] == "126.00"
        assert preview["before"]["status"] == "active"
        assert preview["after"]["status"] == "active"
        assert preview["difference"] == "1500.50"
        assert await connection.get_pool().fetch(
            "SELECT * FROM debt_payments"
        ) == []
        assert await _idempotency_keys() == []

        adjusted = await _ok(client, "finance_adjust_debt_balance", arguments)
        assert adjusted["adjusted"] is True
        assert adjusted["debt"]["balance"] == "2500.50"
        assert adjusted["debt"]["next_payment_amount"] == "126.00"
        assert adjusted["debt"]["status"] == "active"
        assert adjusted["difference"] == "1500.50"
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        history = await queries.debt_history(card["id"])
        assert len(history) == 1
        assert history[0]["kind"] == "adjustment"
        assert history[0]["amount"] == Decimal("2500.50")
        assert history[0]["reason"] == "Сверил с выпиской"
        assert history[0]["pay_date"] == date(2026, 9, 20)
        assert await _idempotency_keys() == [
            "mcp:finance_adjust_debt_balance:s10-adjust-key1"
        ]

        replayed = await _ok(client, "finance_adjust_debt_balance", arguments)
        assert replayed["adjusted"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == adjusted["debt"]
        assert replayed["difference"] == "1500.50"
        assert len(await queries.debt_history(card["id"])) == 1

        conflict = await _call(
            client, "finance_adjust_debt_balance",
            {**arguments, "balance": "2600.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.debt_history(card["id"])) == 1


async def test_adjust_loan_ceiling_archive_rule_and_closing(
    sqlite_database, write_enabled, today
):
    loan = await _debt("Сбер", "1000.00")
    archived = await _debt("ВТБ", "500.00")
    await queries.set_debt_archived(archived["id"], True)
    async with _client() as client:
        for payload, detail_part in (
            (
                {
                    "idempotency_key": "s10-loan-over1",
                    "id": loan["id"],
                    "balance": "1000.01",
                    "reason": "ошибка",
                },
                "больше первоначальной суммы",
            ),
        ):
            for dry_run in (False, True):
                result = await _call(
                    client, "finance_adjust_debt_balance",
                    {**payload, "dry_run": dry_run},
                )
                _assert_error(result, "invalid_tool_request")
                assert detail_part in result["structuredContent"]["detail"]

        for dry_run in (False, True):
            result = await _call(
                client, "finance_adjust_debt_balance",
                {
                    "idempotency_key": "s10-arch-adjust1",
                    "id": archived["id"],
                    "balance": "100.00",
                    "reason": "сверка",
                    "dry_run": dry_run,
                },
            )
            _assert_error(result, "debt_rule_violation")
            assert "архивный" in result["structuredContent"]["detail"]
        assert await connection.get_pool().fetch(
            "SELECT * FROM debt_payments"
        ) == []

        closed = await _ok(
            client, "finance_adjust_debt_balance",
            {
                "idempotency_key": "s10-loan-close1",
                "id": loan["id"],
                "balance": "0",
                "reason": "Кредит закрыт",
            },
        )
        assert closed["debt"]["balance"] == "0.00"
        assert closed["debt"]["status"] == "closed"
        assert closed["difference"] == "-1000.00"
        assert await _operations() == []

        reopened = await _ok(
            client, "finance_adjust_debt_balance",
            {
                "idempotency_key": "s10-loan-reopen1",
                "id": loan["id"],
                "balance": "500.00",
                "reason": "Уточнение",
                "date": "2026-09-21",
            },
        )
        assert reopened["debt"]["balance"] == "500.00"
        assert reopened["debt"]["status"] == "active"
        assert len(await queries.debt_history(loan["id"])) == 2


async def test_adjust_debt_rejects_bad_arguments(
    sqlite_database, write_enabled, today
):
    card = await _card("Альфа", "альфа", "1000.00")
    arguments = {
        "idempotency_key": "s10-adjust-bad1",
        "id": card["id"],
        "balance": "1500.00",
        "reason": "сверка",
    }
    cases = [
        ({**arguments, "balance": 100}, "balance must be a string"),
        ({**arguments, "balance": "bad"}, "некорректное поле balance"),
        ({**arguments, "balance": "-1"}, "диапазона"),
        ({**arguments, "balance": None}, "balance must be a string"),
        ({**arguments, "reason": None}, "reason"),
        ({**arguments, "reason": "x" * 301}, "reason"),
        ({**arguments, "date": "bad"}, "YYYY-MM-DD"),
        ({**arguments, "date": 20260920}, "YYYY-MM-DD"),
        (
            {key: value for key, value in arguments.items() if key != "reason"},
            "reason",
        ),
        (
            {key: value for key, value in arguments.items() if key != "balance"},
            "balance",
        ),
        ({**arguments, "dry_run": "yes"}, "dry_run must be a boolean"),
        ({**arguments, "user_id": 1}, "unexpected argument"),
        ({**arguments, "date": "2026-09-20", "extra": 1}, "unexpected argument"),
        ({**arguments, "id": 0}, "id must be a positive integer"),
        ({**arguments, "id": None}, "id must be a positive integer"),
        ({**arguments, "idempotency_key": "short"}, "idempotency_key"),
    ]
    async with _client() as client:
        for payload, detail_part in cases:
            result = await _call(client, "finance_adjust_debt_balance", payload)
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        for missing in (999999, 10**100):
            _assert_error(
                await _call(
                    client, "finance_adjust_debt_balance",
                    {**arguments, "id": missing},
                ),
                "not_found",
            )
    assert await connection.get_pool().fetch("SELECT * FROM debt_payments") == []
    assert await _idempotency_keys() == []


async def test_set_debt_archived_dry_run_replay_restore_and_history_unchanged(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    loan = await _debt("Сбер", "1000.00")
    await queries.adjust_debt_balance(
        loan["id"], Decimal("750.00"), TODAY, "сверка"
    )
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        before_history = [
            dict(row) for row in await connection.get_pool().fetch(
                "SELECT * FROM debt_payments ORDER BY id"
            )
        ]
        arguments = {
            "idempotency_key": "s10-archive-key1",
            "id": loan["id"],
            "archived": True,
        }
        preview = await _ok(
            client, "finance_set_debt_archived", {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["archived"] is True
        assert preview["before"]["archived"] is False
        assert preview["after"]["archived"] is True
        assert preview["before"]["balance"] == "750.00"
        assert preview["after"]["balance"] == "750.00"
        assert (await queries.get_debt(loan["id"]))["archived"] is False
        assert await _idempotency_keys() == []

        archived = await _ok(client, "finance_set_debt_archived", arguments)
        assert archived["archived"] is True
        assert archived["debt"]["archived"] is True
        assert archived["debt"]["balance"] == "750.00"
        assert archived["debt"]["status"] == "active"
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        after_history = [
            dict(row) for row in await connection.get_pool().fetch(
                "SELECT * FROM debt_payments ORDER BY id"
            )
        ]
        assert after_history == before_history

        replayed = await _ok(client, "finance_set_debt_archived", arguments)
        assert replayed["replayed"] is True
        assert replayed["archived"] is True
        assert replayed["debt"] == archived["debt"]
        assert len(await queries.list_debts(archived=True)) == 1

        repeat = await _ok(
            client, "finance_set_debt_archived",
            {
                "idempotency_key": "s10-archive-key2",
                "id": loan["id"],
                "archived": True,
            },
        )
        assert repeat == {"archived": True, "already_archived": True}
        repeat_preview = await _ok(
            client, "finance_set_debt_archived",
            {
                "idempotency_key": "s10-archive-key3",
                "id": loan["id"],
                "archived": True,
                "dry_run": True,
            },
        )
        assert repeat_preview["already_archived"] is True
        assert repeat_preview["dry_run"] is True

        restored = await _ok(
            client, "finance_set_debt_archived",
            {
                "idempotency_key": "s10-archive-key4",
                "id": loan["id"],
                "archived": False,
            },
        )
        assert restored["archived"] is False
        assert restored["debt"]["archived"] is False
        assert restored["debt"]["balance"] == "750.00"
        active_preview = await _ok(
            client, "finance_set_debt_archived",
            {
                "idempotency_key": "s10-archive-key5",
                "id": loan["id"],
                "archived": False,
                "dry_run": True,
            },
        )
        assert active_preview["already_active"] is True
        assert await _operations() == []
    assert await _idempotency_keys() == [
        "mcp:finance_set_debt_archived:s10-archive-key1",
        "mcp:finance_set_debt_archived:s10-archive-key2",
        "mcp:finance_set_debt_archived:s10-archive-key4",
    ]


async def test_set_debt_archived_rejects_bad_arguments(
    sqlite_database, write_enabled, today
):
    loan = await _debt("Сбер", "1000.00")
    arguments = {
        "idempotency_key": "s10-archive-bad1",
        "id": loan["id"],
        "archived": True,
    }
    cases = [
        ({**arguments, "archived": "true"}, "archived must be a boolean"),
        ({**arguments, "archived": 1}, "archived must be a boolean"),
        ({**arguments, "archived": None}, "archived must be a boolean"),
        (
            {key: value for key, value in arguments.items() if key != "archived"},
            "archived must be a boolean",
        ),
        ({**arguments, "dry_run": "yes"}, "dry_run must be a boolean"),
        ({**arguments, "user_id": 1}, "unexpected argument"),
        ({**arguments, "id": 0}, "id must be a positive integer"),
        ({**arguments, "id": True}, "id must be a positive integer"),
        ({**arguments, "idempotency_key": "short"}, "idempotency_key"),
    ]
    async with _client() as client:
        for payload, detail_part in cases:
            result = await _call(client, "finance_set_debt_archived", payload)
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        for missing in (999999, 10**100):
            _assert_error(
                await _call(
                    client, "finance_set_debt_archived",
                    {**arguments, "id": missing},
                ),
                "not_found",
            )
    assert (await queries.get_debt(loan["id"]))["archived"] is False
    assert await _idempotency_keys() == []


def test_debt_service_helper_validators_and_today(monkeypatch):
    assert mcp_debts._rate_expected(None) is None
    assert mcp_debts._rate_expected("") is None
    assert mcp_debts._rate_expected("12.5") == Decimal("12.50")
    with pytest.raises(schemas.ValidationError, match="ставка"):
        mcp_debts._rate_expected("bad")
    assert mcp_debts._priority_expected(None) is None
    assert mcp_debts._priority_expected("2") == 2
    assert mcp_debts._priority_expected(3) == 3
    for bad in (True, "abc", 0, 1000):
        with pytest.raises(schemas.ValidationError, match="priority"):
            mcp_debts._priority_expected(bad)
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    assert mcp_debts.effective_today() == TODAY


async def test_debt_service_defensive_error_paths(
    sqlite_database, monkeypatch, today
):
    loan = await _debt("Сбер", "1000.00")
    payload = {"creditor": "Сбер", "principal": "1000.00"}

    result = await mcp_debts._create(payload, dry_run=False)
    assert result["created"] is True

    for error, code in (
        (queries.DebtPaymentError("bad"), "debt_rule_violation"),
        (ValueError("bad"), "invalid_tool_request"),
    ):
        async def raise_error(*_args, _error=error, **_kwargs):
            raise _error

        with monkeypatch.context() as patched:
            patched.setattr(queries, "insert_debt", raise_error)
            result = await mcp_debts._create(payload, dry_run=False)
            assert result["error"] == code

    result = await mcp_debts._update(
        loan["id"], "x", expected=None, dry_run=True
    )
    assert result["error"] == "invalid_tool_request"
    result = await mcp_debts._update(
        loan["id"], {"creditor": "ВТБ"}, expected="x", dry_run=True
    )
    assert result["error"] == "invalid_tool_request"

    async def no_debt(*_args, **_kwargs):
        return None

    with monkeypatch.context() as patched:
        patched.setattr(queries, "patch_debt", no_debt)
        result = await mcp_debts._update(
            loan["id"], {"creditor": "ВТБ"}, expected=None, dry_run=False
        )
        assert result == {"error": "not_found"}

    adjust_payload = {"balance": "500.00", "reason": "сверка"}
    result = await mcp_debts.adjust(
        loan["id"], "x", idempotency_key="s10-svc-adjust1"
    )
    assert result["error"] == "invalid_tool_request"
    result = await mcp_debts.adjust(
        loan["id"],
        {"balance": 100, "reason": "сверка"},
        idempotency_key="s10-svc-adjust2",
    )
    assert result["error"] == "invalid_tool_request"
    for error, code in (
        (queries.DebtPaymentError("bad"), "debt_rule_violation"),
        (ValueError("bad"), "invalid_tool_request"),
    ):
        async def raise_error(*_args, _error=error, **_kwargs):
            raise _error

        with monkeypatch.context() as patched:
            patched.setattr(queries, "adjust_debt_balance", raise_error)
            result = await mcp_debts._adjust(
                loan["id"], adjust_payload, dry_run=False
            )
            assert result["error"] == code
    with monkeypatch.context() as patched:
        patched.setattr(queries, "adjust_debt_balance", no_debt)
        result = await mcp_debts._adjust(
            loan["id"], adjust_payload, dry_run=False
        )
        assert result == {"error": "not_found"}

    result = await mcp_debts._set_archived(loan["id"], "yes", dry_run=True)
    assert result["error"] == "invalid_tool_request"

    async def raise_value(*_args, **_kwargs):
        raise ValueError("bad")

    with monkeypatch.context() as patched:
        patched.setattr(queries, "set_debt_archived", raise_value)
        result = await mcp_debts._set_archived(
            loan["id"], True, dry_run=False
        )
        assert result["error"] == "invalid_tool_request"
    with monkeypatch.context() as patched:
        patched.setattr(queries, "set_debt_archived", no_debt)
        result = await mcp_debts._set_archived(
            loan["id"], True, dry_run=False
        )
        assert result == {"error": "not_found"}


async def test_debt_write_audit_uses_entity_id_and_hides_values(
    sqlite_database, write_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    key = "s10-audit-key1"
    async with _client() as client:
        created = await _ok(client, "finance_create_debt", await _create_args(key))
        card = await _ok(
            client, "finance_create_debt",
            await _card_create_args(key="s10-audit-card1"),
        )
        loan_id = created["debt"]["id"]
        card_id = card["debt"]["id"]
        await _ok(
            client, "finance_update_debt",
            {
                "idempotency_key": "s10-audit-upd1",
                "id": loan_id,
                "changes": {"creditor": "Сбер Банк"},
            },
        )
        await _ok(
            client, "finance_adjust_debt_balance",
            {
                "idempotency_key": "s10-audit-adj1",
                "id": card_id,
                "balance": "1500.00",
                "reason": "сверка",
            },
        )
        await _ok(
            client, "finance_set_debt_archived",
            {
                "idempotency_key": "s10-audit-arc1",
                "id": loan_id,
                "archived": True,
            },
        )
        _assert_error(
            await _call(
                client, "finance_set_debt_archived",
                {
                    "idempotency_key": "s10-audit-err1",
                    "id": 999999,
                    "archived": True,
                },
            ),
            "not_found",
        )
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 6
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    assert lines[0] == (
        f"mcp_write tool=finance_create_debt outcome=ok code=- "
        f"operation_id=- entity_id={loan_id} key_hash={key_hash}"
    )
    assert (
        f"tool=finance_update_debt outcome=ok code=- operation_id=- "
        f"entity_id={loan_id}"
    ) in lines[2]
    assert (
        f"tool=finance_adjust_debt_balance outcome=ok code=- operation_id=- "
        f"entity_id={card_id}"
    ) in lines[3]
    assert (
        f"tool=finance_set_debt_archived outcome=ok code=- operation_id=- "
        f"entity_id={loan_id}"
    ) in lines[4]
    assert "tool=finance_set_debt_archived outcome=rejected code=not_found" in lines[5]
    assert "entity_id=999999" in lines[5]
    for line in lines:
        assert "operation_id=-" in line
        assert "100000" not in line
        assert "Сбер" not in line
        assert "сверка" not in line
        assert key not in line


@pytest.mark.parametrize("minimum", [None, Decimal("500.00")])
async def test_clear_card_percent_previews_stored_payment(
    sqlite_database, write_enabled, today, minimum
):
    card = await queries.insert_debt(
        creditor="Bank", principal=Decimal("1000"), rate=None, min_payment=minimum,
        next_payment_amount=Decimal("700"), minimum_payment_percent=Decimal("5"),
        priority=None, due_date=None, kind="credit_card", card_tag="bank",
    )
    args = {
        "id": card["id"], "idempotency_key": "s26-clear-percent",
        "expected": {"minimum_payment_percent": "5", "next_payment_amount": "50"},
        "changes": {"minimum_payment_percent": None},
    }
    async with _client() as client:
        preview = await _ok(client, "finance_update_debt", {**args, "dry_run": True})
        updated = await _ok(client, "finance_update_debt", args)
    assert preview["before"]["next_payment_amount"] == "50.00"
    assert preview["after"]["next_payment_amount"] == updated["debt"]["next_payment_amount"] == "700.00"
