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
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_debts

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


class FakeBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, *args, **kwargs):
        self.messages.append((args, kwargs))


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


async def _debt(
    creditor="Сбер",
    principal="1000.00",
    *,
    kind="loan",
    card_tag=None,
    next_payment_date=None,
):
    return await queries.insert_debt(
        creditor=creditor,
        principal=Decimal(principal),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
        next_payment_date=next_payment_date,
        kind=kind,
        card_tag=card_tag,
    )


async def _set_anchor(amount="10000.00"):
    await balance_service.set_anchor(
        Decimal(amount),
        date(2026, 9, 20),
        moment=datetime(2026, 9, 20, tzinfo=timezone.utc),
    )


async def _operations():
    return await connection.get_pool().fetch("SELECT * FROM operations ORDER BY id")


async def _payments():
    return await connection.get_pool().fetch("SELECT * FROM debt_payments ORDER BY id")


async def _idempotency_keys():
    rows = await connection.get_pool().fetch(
        "SELECT key FROM api_idempotency ORDER BY key"
    )
    return [row["key"] for row in rows]


async def _table_rows(*tables):
    pool = connection.get_pool()
    return {
        table: [
            dict(row)
            for row in await pool.fetch(f"SELECT * FROM {table} ORDER BY 1")
        ]
        for table in tables
    }


async def test_pay_debt_tool_listed_with_schema(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    tool = {item["name"]: item for item in tools}["finance_pay_debt"]
    assert tool["inputSchema"]["additionalProperties"] is False
    assert tool["inputSchema"]["required"] == [
        "idempotency_key", "id", "amount",
    ]
    assert set(tool["inputSchema"]["properties"]) == {
        "idempotency_key", "id", "amount", "principal_amount", "date",
        "payment_type", "cash_effect", "dry_run",
    }
    assert tool["inputSchema"]["properties"]["id"]["minimum"] == 1
    assert tool["inputSchema"]["properties"]["amount"]["type"] == "string"
    assert tool["inputSchema"]["properties"]["payment_type"]["enum"] == [
        "regular", "early",
    ]
    assert tool["inputSchema"]["properties"]["cash_effect"]["enum"] == [
        "movement", "already_in_balance",
    ]
    assert tool["annotations"] == {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
    }
    assert "cash balance changes" in tool["description"]
    assert "already_in_balance" in tool["description"]
    assert "operation_created" in tool["description"]
    assert "debt_rule_violation" in tool["description"]


async def test_write_disabled_hides_and_rejects_pay_debt(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    loan = await _debt()
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        result = await _call(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-disabled-key1",
                "id": loan["id"],
                "amount": "100.00",
            },
        )
        _assert_error(result, "write_disabled")
    assert await _operations() == []
    assert await _payments() == []
    assert await _idempotency_keys() == []
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 1
    assert "tool=finance_pay_debt outcome=rejected code=write_disabled" in lines[0]
    assert "operation_id=-" in lines[0]
    assert f"entity_id={loan['id']}" in lines[0]


async def test_pay_movement_matches_tma_route_and_changes_cash(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    tma_loan = await _debt(
        next_payment_date=date(2026, 10, 15)
    )
    mcp_loan = await _debt(
        next_payment_date=date(2026, 10, 15)
    )
    async with _client() as client:
        before = await _ok(client, "finance_get_snapshot")
        assert before["cash"]["total"] == "10000.00"
        body = {
            "amount": "250.00",
            "principal_amount": "200.00",
            "date": TODAY.isoformat(),
            "payment_type": "regular",
            "cash_effect": "movement",
        }
        route = await client.post(
            f"/api/debts/{tma_loan['id']}/pay",
            data=json.dumps({**body, "idempotency_key": "tma-pay-compare-1"}),
            headers={"Content-Type": "application/json"},
        )
        assert route.status == 200
        route_debt = await route.json()
        paid = await _ok(
            client,
            "finance_pay_debt",
            {
                **body,
                "idempotency_key": "s11-pay-compare-1",
                "id": mcp_loan["id"],
            },
        )
        after = await _ok(client, "finance_get_snapshot")

    assert paid["paid"] is True
    assert paid["operation_created"] is True
    assert paid["debt"]["balance"] == "800.00"
    assert route_debt["balance"] == paid["debt"]["balance"]
    assert route_debt["status"] == paid["debt"]["status"]
    assert route_debt["next_payment_date"] == paid["debt"]["next_payment_date"]
    assert route_debt["payment_count"] == paid["debt"]["payment_count"] == 1
    assert route_debt["history_count"] == paid["debt"]["history_count"] == 1
    assert route_debt["progress"] == paid["debt"]["progress"]
    assert paid["debt"]["next_payment_date"] == "2026-11-15"

    operations = await _operations()
    assert len(operations) == 2
    for operation in operations:
        assert operation["op_date"] == TODAY.isoformat()
        assert operation["type"] == "расход"
        assert operation["amount"] == 25000
        assert operation["category"] == "Финансовые обязательства"
        assert operation["comment"] == "Платёж по кредиту Сбер"
        assert operation["source"] == "tma-долг"
        assert operation["transfer_direction"] is None
    payments = await _payments()
    assert len(payments) == 2
    for payment in payments:
        assert payment["amount"] == 25000
        assert payment["principal_amount"] == 20000
        assert payment["payment_type"] == "regular"
        assert payment["cash_effect"] == "movement"
        assert payment["operation_id"] is not None
        assert payment["kind"] == "payment"
    assert after["cash"]["total"] == "9500.00"
    assert [op_date for _bot, op_date in calls] == [TODAY, TODAY]


async def test_pay_already_in_balance_creates_no_operation(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    loan = await _debt()
    async with _client() as client:
        before = await _ok(client, "finance_get_snapshot")
        paid = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-in-balance-1",
                "id": loan["id"],
                "amount": "150.00",
                "principal_amount": "100.00",
                "cash_effect": "already_in_balance",
            },
        )
        after = await _ok(client, "finance_get_snapshot")
    assert paid["paid"] is True
    assert paid["operation_created"] is False
    assert paid["debt"]["balance"] == "900.00"
    assert await _operations() == []
    payments = await _payments()
    assert len(payments) == 1
    assert payments[0]["cash_effect"] == "already_in_balance"
    assert payments[0]["operation_id"] is None
    assert after["cash"] == before["cash"]
    assert calls == []


async def test_pay_dry_run_previews_and_writes_nothing(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    loan = await _debt(next_payment_date=date(2026, 10, 15))
    before = await _table_rows(
        "debts", "debt_payments", "operations", "api_idempotency"
    )
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        preview = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-dry-key-0001",
                "id": loan["id"],
                "amount": "200.00",
                "principal_amount": "150.00",
                "date": TODAY.isoformat(),
                "dry_run": True,
            },
        )
        assert await _table_rows(
            "debts", "debt_payments", "operations", "api_idempotency"
        ) == before
        assert await _operations() == []
        assert await _payments() == []
        assert await _idempotency_keys() == []
        assert calls == []
        in_balance = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-dry-key-0002",
                "id": loan["id"],
                "amount": "100.00",
                "cash_effect": "already_in_balance",
                "dry_run": True,
            },
        )
        early_on_due = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-dry-key-0003",
                "id": loan["id"],
                "amount": "100.00",
                "principal_amount": "100.00",
                "date": "2026-10-15",
                "payment_type": "early",
                "dry_run": True,
            },
        )
        after_snapshot = await _ok(client, "finance_get_snapshot")

    assert preview["dry_run"] is True
    assert preview["paid"] is False
    assert preview["before"]["balance"] == "1000.00"
    assert preview["after"]["balance"] == "850.00"
    assert preview["after"]["status"] == "active"
    assert preview["before"]["next_payment_date"] == "2026-10-15"
    assert preview["after"]["next_payment_date"] == "2026-11-15"
    assert preview["operation_created"] is True
    assert in_balance["operation_created"] is False
    assert in_balance["after"]["balance"] == "1000.00"
    assert in_balance["after"]["status"] == "active"
    assert early_on_due["after"]["balance"] == "900.00"
    assert early_on_due["after"]["next_payment_date"] == "2026-10-15"
    assert early_on_due["operation_created"] is True
    assert after_snapshot["cash"] == before_snapshot["cash"]
    assert await _table_rows(
        "debts", "debt_payments", "operations", "api_idempotency"
    ) == before


async def test_pay_early_payment_type_like_tma(sqlite_database, write_enabled, today):
    await _set_anchor()
    loan = await _debt(next_payment_date=date(2026, 10, 15))
    on_due = await _debt(next_payment_date=TODAY)
    async with _client() as client:
        early = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-early-key01",
                "id": loan["id"],
                "amount": "100.00",
                "principal_amount": "100.00",
                "date": TODAY.isoformat(),
                "payment_type": "early",
            },
        )
        due_early = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-early-key02",
                "id": on_due["id"],
                "amount": "100.00",
                "principal_amount": "100.00",
                "date": TODAY.isoformat(),
                "payment_type": "early",
                "cash_effect": "already_in_balance",
            },
        )
    assert early["debt"]["balance"] == "900.00"
    assert early["debt"]["next_payment_date"] == "2026-11-15"
    assert due_early["debt"]["next_payment_date"] == TODAY.isoformat()
    history = await queries.debt_history(loan["id"])
    assert history[0]["payment_type"] == "early"
    operation = await connection.get_pool().fetchrow(
        "SELECT * FROM operations WHERE id = ?", history[0]["operation_id"]
    )
    assert operation["comment"] == "Досрочное погашение по кредиту Сбер"
    assert operation["type"] == "расход"


async def test_pay_replay_sequential_conflict_and_stored_keys(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    loan = await _debt()
    arguments = {
        "idempotency_key": "s11-replay-key1",
        "id": loan["id"],
        "amount": "100.00",
        "principal_amount": "50.00",
        "date": TODAY.isoformat(),
    }
    async with _client() as client:
        first = await _ok(client, "finance_pay_debt", arguments)
        second = await _ok(client, "finance_pay_debt", arguments)
        conflict = await _call(
            client,
            "finance_pay_debt",
            {**arguments, "amount": "90.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
    assert first["paid"] is True
    assert "replayed" not in first
    assert second["replayed"] is True
    assert second["debt"] == first["debt"]
    assert second["paid"] is True
    assert len(await _operations()) == 1
    payments = await _payments()
    assert len(payments) == 1
    assert payments[0]["idempotency_key"] == "s11-replay-key1"
    assert await _idempotency_keys() == [
        "mcp:finance_pay_debt:s11-replay-key1"
    ]
    assert len(calls) == 1


async def test_pay_parallel_identical_calls_create_one_payment(
    sqlite_database, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    loan = await _debt()
    payload = {
        "amount": "100.00",
        "principal_amount": "50.00",
        "date": TODAY.isoformat(),
    }
    results = await asyncio.gather(
        mcp_debts.pay(
            loan["id"], payload, idempotency_key="s11-parallel-01"
        ),
        mcp_debts.pay(
            loan["id"], payload, idempotency_key="s11-parallel-01"
        ),
    )
    assert sorted(result.get("replayed", False) for result in results) == [
        False, True,
    ]
    assert results[0]["debt"] == results[1]["debt"]
    assert results[0]["debt"]["balance"] == "950.00"
    assert len(await _operations()) == 1
    assert len(await _payments()) == 1
    assert await _idempotency_keys() == [
        "mcp:finance_pay_debt:s11-parallel-01"
    ]
    assert len(calls) == 1


async def test_pay_defaults_date_type_and_effect(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    loan = await _debt()
    async with _client() as client:
        paid = await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-default-001",
                "id": loan["id"],
                "amount": "50.00",
                "principal_amount": None,
            },
        )
    assert paid["paid"] is True
    assert paid["debt"]["balance"] == "1000.00"
    operations = await _operations()
    assert len(operations) == 1
    assert operations[0]["op_date"] == TODAY.isoformat()
    payments = await _payments()
    assert payments[0]["pay_date"] == TODAY.isoformat()
    assert payments[0]["payment_type"] == "regular"
    assert payments[0]["cash_effect"] == "movement"
    assert len(calls) == 1
    assert calls[0][1] == TODAY


@pytest.mark.parametrize(
    ("arguments", "detail_part"),
    [
        ({}, "amount"),
        ({"amount": None}, "amount"),
        ({"amount": 100}, "amount must be a string"),
        ({"amount": 10.5}, "amount must be a string"),
        ({"amount": True}, "amount must be a string"),
        ({"amount": "100.00", "principal_amount": 50}, "principal_amount must be a string"),
        ({"amount": "100.00", "principal_amount": 10.5}, "principal_amount must be a string"),
        ({"amount": "100.00", "principal_amount": "150.00"}, "principal_amount не может быть больше"),
        ({"amount": "-1"}, "диапазона"),
        ({"amount": "100.00", "date": "2026-02-30"}, "YYYY-MM-DD"),
        ({"amount": "100.00", "date": 20260921}, "YYYY-MM-DD"),
        ({"amount": "100.00", "payment_type": "bogus"}, "тип платежа"),
        ({"amount": "100.00", "payment_type": None}, "тип платежа"),
        ({"amount": "100.00", "cash_effect": "cash"}, "денежный эффект"),
        ({"amount": "100.00", "cash_effect": None}, "денежный эффект"),
        ({"amount": "100.00", "dry_run": "yes"}, "dry_run must be a boolean"),
        ({"amount": "100.00", "user_id": 1}, "unexpected argument"),
        ({"amount": "100.00", "extra": 1}, "unexpected argument"),
        ({"amount": "100.00", "idempotency_key": "short"}, "idempotency_key"),
        ({"amount": "100.00", "idempotency_key": "bad key 123"}, "idempotency_key"),
    ],
)
async def test_pay_rejects_bad_arguments(
    sqlite_database, write_enabled, today, arguments, detail_part
):
    loan = await _debt()
    payload = {"idempotency_key": "s11-bad-key-01", "id": loan["id"], **arguments}
    if "idempotency_key" in arguments:
        payload["idempotency_key"] = arguments["idempotency_key"]
    async with _client() as client:
        result = await _call(client, "finance_pay_debt", payload)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await _operations() == []
    assert await _payments() == []
    assert await _idempotency_keys() == []


@pytest.mark.parametrize(
    ("overrides", "detail_part"),
    [
        ({"id": 0}, "positive integer"),
        ({"id": -1}, "positive integer"),
        ({"id": True}, "positive integer"),
        ({"id": "5"}, "positive integer"),
        ({"id": None}, "positive integer"),
    ],
)
async def test_pay_rejects_bad_ids(
    sqlite_database, write_enabled, today, overrides, detail_part
):
    async with _client() as client:
        result = await _call(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-bad-id-001",
                "amount": "100.00",
                **overrides,
            },
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await _operations() == []
    assert await _payments() == []
    assert await _idempotency_keys() == []


async def test_pay_missing_debt_returns_not_found_and_keeps_key_free(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        for dry_run in (True, False):
            result = await _call(
                client,
                "finance_pay_debt",
                {
                    "idempotency_key": "s11-missing-key1",
                    "id": 999999,
                    "amount": "100.00",
                    "dry_run": dry_run,
                },
            )
            _assert_error(result, "not_found")
    assert await _idempotency_keys() == []
    assert await _operations() == []
    assert await _payments() == []


async def test_pay_rule_violations_dry_and_real(
    sqlite_database, write_enabled, today
):
    archived = await _debt("Архив", "1000.00")
    await queries.set_debt_archived(archived["id"], True)
    closed = await _debt("Закрытый", "1000.00")
    await queries.patch_debt(closed["id"], {"status": "closed"})
    card = await _debt(
        "Альфа", "1000.00", kind="credit_card", card_tag="альфа"
    )
    active = await _debt("Активный", "100.00")
    cases = [
        (archived, "100.00", None, "архивный долг нельзя оплачивать"),
        (card, "100.00", None, "кредитную карту оплачивают"),
        (closed, "100.00", None, "закрытый долг нельзя оплачивать"),
        (active, "0.00", None, "сумма платежа должна быть больше нуля"),
        (active, "150.00", "150.00", "часть платежа в тело не может быть больше остатка"),
    ]
    async with _client() as client:
        for index, (debt, amount, principal, detail_part) in enumerate(cases):
            for dry_run in (True, False):
                payload = {
                    "idempotency_key": f"s11-rule-key-{index}-{int(dry_run)}",
                    "id": debt["id"],
                    "amount": amount,
                    "date": TODAY.isoformat(),
                    "dry_run": dry_run,
                }
                if principal is not None:
                    payload["principal_amount"] = principal
                result = await _call(client, "finance_pay_debt", payload)
                _assert_error(result, "debt_rule_violation")
                assert detail_part in result["structuredContent"]["detail"]
    assert await _operations() == []
    assert await _payments() == []
    assert await _idempotency_keys() == []


async def test_pay_budget_notification_only_for_created_operations(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    await _set_anchor()
    bot = FakeBot()
    loan = await _debt()
    async with _client(bot=bot) as client:
        await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-notify-inbal",
                "id": loan["id"],
                "amount": "10.00",
                "cash_effect": "already_in_balance",
            },
        )
        await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-notify-dry1",
                "id": loan["id"],
                "amount": "10.00",
                "dry_run": True,
            },
        )
        assert calls == []
        movement = {
            "idempotency_key": "s11-notify-move1",
            "id": loan["id"],
            "amount": "20.00",
            "date": TODAY.isoformat(),
        }
        first = await _ok(client, "finance_pay_debt", movement)
        replay = await _ok(client, "finance_pay_debt", movement)
        assert first["operation_created"] is True
        assert replay["replayed"] is True
        assert calls == [(bot, TODAY)]
        later_date = date(2026, 9, 20)
        await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": "s11-notify-move2",
                "id": loan["id"],
                "amount": "20.00",
                "date": later_date.isoformat(),
            },
        )
        assert calls == [(bot, TODAY), (bot, later_date)]


async def test_pay_audit_log_format_without_sensitive_data(
    sqlite_database, write_enabled, today, caplog
):
    key = "s11-audit-key-01"
    amount = "777.77"
    creditor = "Секретный Банк"
    first_date = date(2026, 9, 20)
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    await _set_anchor()
    loan = await _debt(creditor, "5000.00")
    closed = await _debt("Другой", "1000.00")
    await queries.patch_debt(closed["id"], {"status": "closed"})
    async with _client() as client:
        await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": key,
                "id": loan["id"],
                "amount": amount,
                "date": first_date.isoformat(),
            },
        )
        await _ok(
            client,
            "finance_pay_debt",
            {
                "idempotency_key": key,
                "id": loan["id"],
                "amount": amount,
                "date": first_date.isoformat(),
            },
        )
        _assert_error(
            await _call(
                client,
                "finance_pay_debt",
                {
                    "idempotency_key": "s11-audit-miss1",
                    "id": 999999,
                    "amount": amount,
                },
            ),
            "not_found",
        )
        _assert_error(
            await _call(
                client,
                "finance_pay_debt",
                {
                    "idempotency_key": "s11-audit-clsd1",
                    "id": closed["id"],
                    "amount": amount,
                },
            ),
            "debt_rule_violation",
        )
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 4
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    assert lines[0] == (
        f"mcp_write tool=finance_pay_debt outcome=ok code=- "
        f"operation_id=- entity_id={loan['id']} key_hash={key_hash}"
    )
    assert lines[1] == (
        f"mcp_write tool=finance_pay_debt outcome=replayed code=- "
        f"operation_id=- entity_id={loan['id']} key_hash={key_hash}"
    )
    assert (
        "tool=finance_pay_debt outcome=rejected code=not_found "
        "operation_id=- entity_id=999999"
    ) in lines[2]
    assert (
        f"tool=finance_pay_debt outcome=rejected code=debt_rule_violation "
        f"operation_id=- entity_id={closed['id']}"
    ) in lines[3]
    for line in lines:
        assert amount not in line
        assert creditor not in line
        assert "5000" not in line
        assert key not in line


async def test_pay_service_defensive_paths(sqlite_database, today, monkeypatch):
    loan = await _debt()
    result = await mcp_debts.pay(
        loan["id"], "x", idempotency_key="s11-svc-key-00", dry_run=True
    )
    assert result["error"] == "invalid_tool_request"
    assert await mcp_debts._pay(0, {}, idempotency_key="x", dry_run=True) == {
        "error": "not_found"
    }
    result = await mcp_debts._pay(
        loan["id"], "x", idempotency_key="s11-svc-key-01", dry_run=True
    )
    assert result["error"] == "invalid_tool_request"
    result = await mcp_debts._pay(
        loan["id"], {"amount": 100}, idempotency_key="s11-svc-key-02", dry_run=True
    )
    assert result["error"] == "invalid_tool_request"
    result = await mcp_debts._pay(
        loan["id"],
        {"amount": "100.00", "principal_amount": 50},
        idempotency_key="s11-svc-key-03",
        dry_run=True,
    )
    assert result["error"] == "invalid_tool_request"
    result = await mcp_debts._pay(
        loan["id"],
        {"amount": "100.00", "principal_amount": None},
        idempotency_key="s11-svc-key-04",
        dry_run=True,
    )
    assert result["dry_run"] is True

    async def no_debt(*_args, **_kwargs):
        return None

    async def raise_debt(*_args, **_kwargs):
        raise queries.DebtPaymentError("bad debt rule")

    async def raise_value(*_args, **_kwargs):
        raise ValueError("bad value")

    payload = {"amount": "10.00", "date": TODAY.isoformat()}
    with monkeypatch.context() as patched:
        patched.setattr(queries, "get_debt", no_debt)
        result = await mcp_debts._pay(
            loan["id"], payload, idempotency_key="s11-svc-key-05", dry_run=True
        )
        assert result == {"error": "not_found"}
    for error_action, code in (
        (raise_debt, "debt_rule_violation"),
        (raise_value, "invalid_tool_request"),
        (no_debt, "not_found"),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(queries, "create_debt_payment", error_action)
            result = await mcp_debts._pay(
                loan["id"], payload, idempotency_key="s11-svc-key-06", dry_run=False
            )
            assert result["error"] == code

    assert mcp_debts._payment_date({"date": "2026-09-20"}) == date(2026, 9, 20)
    assert mcp_debts._payment_date({}) == TODAY
    assert mcp_debts._payment_date("x") == TODAY
