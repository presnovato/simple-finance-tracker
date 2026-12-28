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
from finance_bot.services import mcp_personal_debts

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
    monkeypatch.setattr(mcp_personal_debts, "effective_today", lambda: TODAY)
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
    person="Анна",
    direction="owed_to_me",
    principal="100",
    *,
    opened_at=TODAY,
    due_date=None,
    comment=None,
):
    return await queries.insert_personal_debt(
        person=person,
        direction=direction,
        principal=Decimal(principal),
        opened_at=opened_at,
        due_date=due_date,
        comment=comment,
        operation_id=None,
    )


async def _set_anchor(amount="1000.00"):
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


async def _payments():
    return await connection.get_pool().fetch(
        "SELECT * FROM personal_debt_payments "
        "WHERE kind = 'payment' ORDER BY id"
    )


async def _create_args(key="s09-create-key1", **overrides):
    arguments = {
        "idempotency_key": key,
        "person": "Анна",
        "direction": "owed_to_me",
        "principal": "1500.50",
        "opened_at": "2026-09-20",
        "due_date": "2026-10-01",
        "comment": "обед",
    }
    arguments.update(overrides)
    return arguments


async def test_personal_debt_tools_listed_with_schemas(write_enabled):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    by_name = {tool["name"]: tool for tool in tools}
    for name in (
        "finance_list_personal_debts",
        "finance_get_personal_debt",
    ):
        assert by_name[name]["annotations"]["readOnlyHint"] is True
        assert by_name[name]["annotations"]["destructiveHint"] is False
        assert by_name[name]["inputSchema"]["additionalProperties"] is False
    for name in WRITE_NAMES[5:20]:
        tool = by_name[name]
        assert tool["inputSchema"]["additionalProperties"] is False
        assert "user_id" not in tool["inputSchema"]["properties"]
        assert "idempotency_key" in tool["inputSchema"]["required"]
        assert tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        }
    assert not any("delete" in name and "personal_debt" in name for name in by_name)
    list_schema = by_name["finance_list_personal_debts"]["inputSchema"]
    assert list_schema["properties"]["status"]["enum"] == ["open", "closed"]
    assert list_schema["properties"]["archived"]["type"] == "boolean"
    get_schema = by_name["finance_get_personal_debt"]["inputSchema"]
    assert get_schema["required"] == ["id"]
    assert get_schema["properties"]["id"]["minimum"] == 1
    update = by_name["finance_update_personal_debt"]
    changes = update["inputSchema"]["properties"]["changes"]
    assert changes["additionalProperties"] is False
    assert changes["minProperties"] == 1
    assert set(changes["properties"]) == {
        "person", "direction", "principal", "balance", "opened_at",
        "due_date", "comment", "status",
    }
    assert update["inputSchema"]["properties"]["expected"]["additionalProperties"] is False
    assert "without touching the cash balance" in update["description"]
    assert "does not change the cash balance" in by_name[
        "finance_create_personal_debt"
    ]["description"]
    assert "without touching the cash balance" in by_name[
        "finance_set_personal_debt_archived"
    ]["description"]
    pay = by_name["finance_pay_personal_debt"]
    assert "cash balance changes" in pay["description"]
    assert "already_in_balance" in pay["description"]
    assert pay["inputSchema"]["properties"]["amount"]["type"] == "string"


async def test_list_matches_api_route_for_status_and_archived(
    sqlite_database, read_enabled
):
    open_debt = await _debt("Анна", "owed_to_me", "100")
    open_owe = await _debt("Борис", "i_owe", "200", comment="верну")
    closed = await _debt("Вера", "owed_to_me", "300")
    await queries.patch_personal_debt(closed["id"], {"status": "closed"})
    archived = await _debt("Глеб", "owed_to_me", "400")
    await queries.set_personal_debt_archived(archived["id"], True)
    archived_closed = await _debt("Дина", "i_owe", "500")
    await queries.patch_personal_debt(archived_closed["id"], {"status": "closed"})
    await queries.set_personal_debt_archived(archived_closed["id"], True)
    before = await _table_rows(
        "personal_debts", "operations", "personal_debt_payments",
        "api_idempotency",
    )

    async with _client() as client:
        for query, arguments in (
            ("", {}),
            ("status=open&archived=0", {"status": "open"}),
            ("status=closed&archived=0", {"status": "closed"}),
            ("archived=1", {"archived": True}),
            ("status=open&archived=1", {"status": "open", "archived": True}),
            ("status=closed&archived=1", {"status": "closed", "archived": True}),
        ):
            route = await client.get(f"/api/personal-debts?{query}")
            assert route.status == 200
            payload = await route.json()
            result = await _ok(client, "finance_list_personal_debts", arguments)
            assert result == payload
            assert json.loads(
                (await _call(client, "finance_list_personal_debts", arguments))[
                    "content"
                ][0]["text"]
            ) == payload
        default_items = (await _ok(client, "finance_list_personal_debts"))["items"]
        assert [item["id"] for item in default_items] == [
            open_debt["id"], open_owe["id"], closed["id"]
        ]
        assert default_items[0]["principal"] == "100.00"
        assert default_items[0]["balance"] == "100.00"
        assert default_items[0]["opened_at"] == TODAY.isoformat()
        archived_items = (
            await _ok(client, "finance_list_personal_debts", {"archived": True})
        )["items"]
        assert [item["id"] for item in archived_items] == [
            archived["id"], archived_closed["id"]
        ]
        for arguments in (
            {"status": "archived"},
            {"status": ""},
            {"status": 1},
            {"archived": "1"},
            {"archived": 1},
            {"archived": None},
            {"user_id": 1},
            {"extra": 1},
        ):
            result = await _call(client, "finance_list_personal_debts", arguments)
            _assert_error(result, "invalid_tool_request")
    assert await _table_rows(
        "personal_debts", "operations", "personal_debt_payments", "api_idempotency"
    ) == before


async def test_get_personal_debt_includes_payments_and_reads_archived(
    sqlite_database, read_enabled
):
    debt = await _debt("Анна", "owed_to_me", "100", comment="долг")
    await queries.create_personal_debt_payment(
        debt["id"], TODAY, Decimal("25"), "tma-pay-key-1"
    )
    await queries.set_personal_debt_archived(debt["id"], True)
    async with _client() as client:
        result = await _ok(client, "finance_get_personal_debt", {"id": debt["id"]})
        route = await client.get(
            f"/api/personal-debts/{debt['id']}/payments"
        )
        assert route.status == 200
        route_items = (await route.json())["items"]
        assert result["id"] == debt["id"]
        assert result["person"] == "Анна"
        assert result["principal"] == "100.00"
        assert result["balance"] == "75.00"
        assert result["opened_at"] == TODAY.isoformat()
        assert result["archived"] is True
        assert result["status"] == "open"
        assert result["payments"] == route_items
        assert len(result["payments"]) == 2
        payment, advance = result["payments"]
        assert payment["amount"] == "25.00"
        assert payment["pay_date"] == TODAY.isoformat()
        assert payment["kind"] == "payment"
        assert payment["direction"] == "in"
        assert payment["cash_effect"] == "movement"
        assert isinstance(payment["operation_id"], int)
        assert advance["amount"] == "100.00"
        assert advance["kind"] == "advance"
        assert advance["direction"] == "out"
        assert advance["cash_effect"] == "already_in_balance"
        assert advance["operation_id"] is None

        for missing in (999999, 10**100):
            _assert_error(
                await _call(client, "finance_get_personal_debt", {"id": missing}),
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
            {"id": debt["id"], "user_id": 1},
            {"id": debt["id"], "extra": 1},
        ):
            result = await _call(client, "finance_get_personal_debt", arguments)
            _assert_error(result, "invalid_tool_request")


async def test_write_disabled_hides_and_rejects_personal_debt_writes(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        listed = await _ok(client, "finance_list_personal_debts")
        assert [item["id"] for item in listed["items"]] == [debt["id"]]
        calls = [
            ("finance_create_personal_debt", await _create_args()),
            (
                "finance_update_personal_debt",
                {
                    "idempotency_key": "s09-disabled-u1",
                    "id": debt["id"],
                    "changes": {"comment": "x"},
                },
            ),
            (
                "finance_set_personal_debt_archived",
                {
                    "idempotency_key": "s09-disabled-a1",
                    "id": debt["id"],
                    "archived": True,
                },
            ),
            (
                "finance_pay_personal_debt",
                {
                    "idempotency_key": "s09-disabled-p1",
                    "id": debt["id"],
                    "amount": "10.00",
                },
            ),
        ]
        for name, arguments in calls:
            result = await _call(client, name, arguments)
            _assert_error(result, "write_disabled")
        assert await _operations() == []
        assert await _payments() == []
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []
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


async def test_create_personal_debt_dry_run_replay_and_conflict(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    before = await _table_rows(
        "personal_debts", "operations", "api_idempotency"
    )
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = await _create_args(key="s09-create-key1")
        preview = await _ok(
            client, "finance_create_personal_debt",
            {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["created"] is False
        assert preview["debt"]["person"] == "Анна"
        assert preview["debt"]["direction"] == "owed_to_me"
        assert preview["debt"]["principal"] == "1500.50"
        assert preview["debt"]["balance"] == "1500.50"
        assert preview["debt"]["opened_at"] == "2026-09-20"
        assert preview["debt"]["due_date"] == "2026-10-01"
        assert preview["debt"]["comment"] == "обед"
        assert preview["debt"]["status"] == "open"
        assert preview["debt"]["archived"] is False
        assert "id" not in preview["debt"]
        assert await _table_rows(
            "personal_debts", "operations", "api_idempotency"
        ) == before

        created = await _ok(client, "finance_create_personal_debt", arguments)
        assert created["created"] is True
        assert created["replayed"] is False
        debt = created["debt"]
        assert isinstance(debt["id"], int)
        assert debt["principal"] == "1500.50"
        assert debt["balance"] == "1500.50"
        assert debt["archived"] is False
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        rows = await connection.get_pool().fetch("SELECT key FROM api_idempotency")
        assert [row["key"] for row in rows] == [
            "mcp:finance_create_personal_debt:s09-create-key1"
        ]

        replayed = await _ok(client, "finance_create_personal_debt", arguments)
        assert replayed["created"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == debt
        assert len(await queries.list_personal_debts()) == 1

        conflict = await _call(
            client, "finance_create_personal_debt",
            {**arguments, "principal": "1600.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.list_personal_debts()) == 1

        defaulted = await _ok(
            client, "finance_create_personal_debt",
            {
                "idempotency_key": "s09-create-key2",
                "person": "Борис",
                "direction": "i_owe",
                "principal": "50",
            },
        )
        assert defaulted["debt"]["opened_at"] == TODAY.isoformat()
        assert defaulted["debt"]["due_date"] is None
        assert defaulted["debt"]["principal"] == "50.00"


@pytest.mark.parametrize(
    ("overrides", "detail_part"),
    [
        ({"principal": 100}, "principal must be a string"),
        ({"principal": 10.5}, "principal must be a string"),
        ({"principal": "0"}, "диапазона"),
        ({"direction": "friend"}, "направление"),
        ({"person": "x" * 121}, "person"),
        ({"person": None}, "person"),
        ({"opened_at": "2026-02-30"}, "YYYY-MM-DD"),
        ({"due_date": "bad"}, "due_date"),
        ({"comment": "x" * 501}, "comment"),
        ({"comment": 1}, "comment"),
        ({"dry_run": "yes"}, "dry_run must be a boolean"),
        ({"user_id": 1}, "unexpected argument"),
        ({"idempotency_key": "short"}, "idempotency_key"),
        ({"idempotency_key": "bad key 123"}, "idempotency_key"),
    ],
)
async def test_create_personal_debt_rejects_bad_arguments(
    sqlite_database, write_enabled, today, overrides, detail_part
):
    arguments = await _create_args()
    arguments.update(overrides)
    if "idempotency_key" in overrides:
        arguments["idempotency_key"] = overrides["idempotency_key"]
    async with _client() as client:
        result = await _call(client, "finance_create_personal_debt", arguments)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await queries.list_personal_debts() == []
    rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
    assert rows == []


async def test_create_personal_debt_bad_schema_does_not_consume_key(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        failed = await _call(
            client, "finance_create_personal_debt",
            await _create_args(key="s09-retry-key1", direction="bad"),
        )
        _assert_error(failed, "invalid_tool_request")
        created = await _ok(
            client, "finance_create_personal_debt",
            await _create_args(key="s09-retry-key1"),
        )
    assert created["created"] is True


async def test_update_personal_debt_dry_run_replay_expected_and_closing(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    debt = await _debt("Анна", "owed_to_me", "1000", comment="старый")
    before_snapshot = None
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        arguments = {
            "idempotency_key": "s09-update-key1",
            "id": debt["id"],
            "changes": {
                "person": "Анна П.",
                "principal": "900.00",
                "balance": "400.00",
                "comment": "новый",
            },
        }
        preview = await _ok(
            client, "finance_update_personal_debt",
            {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["updated"] is False
        assert preview["before"]["person"] == "Анна"
        assert preview["before"]["balance"] == "1000.00"
        assert preview["after"]["person"] == "Анна П."
        assert preview["after"]["principal"] == "900.00"
        assert preview["after"]["balance"] == "400.00"
        assert preview["after"]["comment"] == "новый"
        stored = await queries.get_personal_debt(debt["id"])
        assert stored["person"] == "Анна"
        assert stored["balance"] == Decimal("1000.00")
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []

        updated = await _ok(client, "finance_update_personal_debt", arguments)
        assert updated["updated"] is True
        assert updated["debt"]["person"] == "Анна П."
        assert updated["debt"]["principal"] == "900.00"
        assert updated["debt"]["balance"] == "400.00"
        assert await _operations() == []
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert len(rows) == 1

        replayed = await _ok(client, "finance_update_personal_debt", arguments)
        assert replayed["updated"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == updated["debt"]

        conflict = await _call(
            client, "finance_update_personal_debt",
            {**arguments, "changes": {"comment": "другой"}},
        )
        _assert_error(conflict, "idempotency_conflict")

        expected_ok = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-update-key2",
                "id": debt["id"],
                "changes": {"comment": "после сверки"},
                "expected": {
                    "person": "Анна П.",
                    "direction": "owed_to_me",
                    "principal": "900.00",
                    "balance": "400.00",
                    "opened_at": TODAY.isoformat(),
                    "due_date": None,
                    "comment": "новый",
                    "status": "open",
                },
            },
        )
        assert expected_ok["debt"]["comment"] == "после сверки"

        conflict_expected = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-update-key3",
                "id": debt["id"],
                "changes": {"comment": "не должно"},
                "expected": {"balance": "999.00"},
            },
        )
        _assert_error(conflict_expected, "conflict")
        assert (await queries.get_personal_debt(debt["id"]))["comment"] == "после сверки"
        rows = await connection.get_pool().fetch("SELECT key FROM api_idempotency")
        assert [row["key"] for row in rows] == [
            "mcp:finance_update_personal_debt:s09-update-key1",
            "mcp:finance_update_personal_debt:s09-update-key2",
        ]

        closed = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-update-key4",
                "id": debt["id"],
                "changes": {"status": "closed", "balance": "0.00"},
            },
        )
        assert closed["debt"]["status"] == "closed"
        assert closed["debt"]["balance"] == "0.00"
        assert await _operations() == []
        still_same = await _ok(client, "finance_get_snapshot")
        assert still_same["cash"] == before_snapshot["cash"]
        assert [
            item["id"] for item in (
                await _ok(client, "finance_list_personal_debts", {"status": "open"})
            )["items"]
        ] == []
        assert [
            item["id"] for item in (
                await _ok(client, "finance_list_personal_debts")
            )["items"]
        ] == [debt["id"]]
        closed_items = (
            await _ok(client, "finance_list_personal_debts", {"status": "closed"})
        )["items"]
        assert [item["id"] for item in closed_items] == [debt["id"]]


async def test_update_closing_only_by_status_keeps_balance_if_not_given(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        result = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-status-only1",
                "id": debt["id"],
                "changes": {"status": "closed"},
            },
        )
    assert result["debt"]["status"] == "closed"
    assert result["debt"]["balance"] == "100.00"
    assert await _operations() == []


async def test_update_zero_balance_without_status_closes_debt(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        preview = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-zero-key1",
                "id": debt["id"],
                "changes": {"balance": "0.00"},
                "dry_run": True,
            },
        )
        assert preview["after"]["status"] == "closed"
        result = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-zero-key1",
                "id": debt["id"],
                "changes": {"balance": "0.00"},
            },
        )
    assert result["debt"]["status"] == "closed"
    assert result["debt"]["balance"] == "0.00"


async def test_update_sets_open_when_balance_becomes_positive_without_status(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    await queries.patch_personal_debt(debt["id"], {"status": "closed"})
    async with _client() as client:
        result = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-reopen-key1",
                "id": debt["id"],
                "changes": {"balance": "50.00"},
            },
        )
    assert result["debt"]["status"] == "open"


async def test_update_principal_below_balance_is_invalid(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "1000")
    await queries.patch_personal_debt(debt["id"], {"balance": Decimal("400.00")})
    async with _client() as client:
        result = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-below-key1",
                "id": debt["id"],
                "changes": {"principal": "300.00"},
                "dry_run": True,
            },
        )
        _assert_error(result, "invalid_tool_request")
        assert "principal" in result["structuredContent"]["detail"]
    assert (await queries.get_personal_debt(debt["id"]))["principal"] == Decimal(
        "1000.00"
    )


@pytest.mark.parametrize(
    ("changes", "detail_part"),
    [
        ({}, "нет полей"),
        ({"unknown": "x"}, "неизвестные поля"),
        ({"principal": 100}, "principal must be a string"),
        ({"balance": 100}, "balance must be a string"),
        ({"principal": "abc"}, "сумма"),
        ({"balance": "-1"}, "диапазона"),
        ({"opened_at": "bad"}, "YYYY-MM-DD"),
        ({"due_date": "bad"}, "due_date"),
        ({"status": "archived"}, "статус"),
        ({"direction": "bad"}, "направление"),
        ({"comment": 1}, "comment"),
        ({"comment": "x" * 501}, "comment"),
        ({"user_id": 1}, "неизвестные поля"),
    ],
)
async def test_update_personal_debt_rejects_bad_changes(
    sqlite_database, write_enabled, today, changes, detail_part
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        result = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-bad-change1",
                "id": debt["id"],
                "changes": changes,
            },
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
    assert rows == []


@pytest.mark.parametrize(
    ("expected", "detail_part"),
    [
        ("100", "expected must be an object"),
        ({"unknown": "x"}, "неизвестные поля expected"),
        ({"principal": 100}, "principal must be a string"),
        ({"balance": 100}, "balance must be a string"),
        ({"principal": "abc"}, "сумма"),
        ({"balance": "-1"}, "диапазона"),
        ({"opened_at": "bad"}, "YYYY-MM-DD"),
        ({"due_date": "bad"}, "YYYY-MM-DD"),
        ({"comment": 1}, "comment должно быть строкой"),
        ({"person": 1}, "person должно быть строкой"),
        ({"direction": "bad"}, "направление"),
        ({"status": "bad"}, "статус"),
    ],
)
async def test_update_personal_debt_rejects_bad_expected(
    sqlite_database, write_enabled, today, expected, detail_part
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        result = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-bad-exp-001",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": expected,
            },
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]


async def test_update_expected_matches_nullable_fields_and_mismatch(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100", due_date=None, comment=None)
    async with _client() as client:
        mismatch_due = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis1",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"due_date": "2026-10-01"},
            },
        )
        _assert_error(mismatch_due, "conflict")
        mismatch_comment = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis2",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"comment": "не пусто"},
            },
        )
        _assert_error(mismatch_comment, "conflict")
        mismatch_person = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis3",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"person": "Борис"},
            },
        )
        _assert_error(mismatch_person, "conflict")
        mismatch_status = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis4",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"status": "closed"},
            },
        )
        _assert_error(mismatch_status, "conflict")
        mismatch_direction = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis5",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"direction": "i_owe"},
            },
        )
        _assert_error(mismatch_direction, "conflict")
        mismatch_opened = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-mis6",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {"opened_at": "2026-09-20"},
            },
        )
        _assert_error(mismatch_opened, "conflict")
        matched = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-exp-ok-01",
                "id": debt["id"],
                "changes": {"comment": "x"},
                "expected": {
                    "person": "Анна",
                    "direction": "owed_to_me",
                    "principal": "100.00",
                    "balance": "100.00",
                    "opened_at": TODAY.isoformat(),
                    "due_date": None,
                    "comment": None,
                    "status": "open",
                },
            },
        )
    assert matched["debt"]["comment"] == "x"


@pytest.mark.parametrize(
    ("changes", "detail_part"),
    [
        ("x", "changes must be an object"),
        (["x"], "changes must be an object"),
    ],
)
async def test_update_personal_debt_requires_object_changes(
    sqlite_database, write_enabled, today, changes, detail_part
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        result = await _call(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-changes-obj",
                "id": debt["id"],
                "changes": changes,
            },
        )
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]


@pytest.mark.parametrize(
    ("name", "arguments", "detail_part"),
    [
        (
            "finance_update_personal_debt",
            {"idempotency_key": "s09-bad-id-0001", "id": 0, "changes": {"comment": "x"}},
            "positive integer",
        ),
        (
            "finance_update_personal_debt",
            {"idempotency_key": "s09-bad-id-0002", "id": -1, "changes": {"comment": "x"}},
            "positive integer",
        ),
        (
            "finance_update_personal_debt",
            {"idempotency_key": "s09-bad-id-0003", "id": True, "changes": {"comment": "x"}},
            "positive integer",
        ),
        (
            "finance_update_personal_debt",
            {"idempotency_key": "s09-bad-id-0004", "id": "5", "changes": {"comment": "x"}},
            "positive integer",
        ),
        (
            "finance_update_personal_debt",
            {"idempotency_key": "s09-bad-id-0005", "changes": {"comment": "x"}},
            "positive integer",
        ),
        (
            "finance_update_personal_debt",
            {
                "idempotency_key": "s09-bad-id-0006",
                "id": 1,
                "changes": {"comment": "x"},
                "dry_run": "yes",
            },
            "dry_run must be a boolean",
        ),
        (
            "finance_update_personal_debt",
            {
                "idempotency_key": "s09-bad-id-0007",
                "id": 1,
                "changes": {"comment": "x"},
                "user_id": 1,
            },
            "unexpected argument",
        ),
        (
            "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-bad-arch-01", "id": 0, "archived": True},
            "positive integer",
        ),
        (
            "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-bad-arch-02", "id": 1, "archived": "1"},
            "archived must be a boolean",
        ),
        (
            "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-bad-arch-03", "id": 1, "archived": 1},
            "archived must be a boolean",
        ),
        (
            "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-bad-arch-04", "id": 1},
            "archived must be a boolean",
        ),
        (
            "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-bad-arch-05", "id": 1, "archived": True, "user_id": 1},
            "unexpected argument",
        ),
        (
            "finance_set_personal_debt_archived",
            {
                "idempotency_key": "s09-bad-arch-06",
                "id": 1,
                "archived": True,
                "dry_run": 1,
            },
            "dry_run must be a boolean",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-001", "id": 0, "amount": "10.00"},
            "positive integer",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-002", "id": -1, "amount": "10.00"},
            "positive integer",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-003", "id": True, "amount": "10.00"},
            "positive integer",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-004", "id": "5", "amount": "10.00"},
            "positive integer",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-005", "amount": "10.00"},
            "positive integer",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-006", "id": 1, "amount": 100},
            "amount must be a string",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-007", "id": 1, "amount": 10.5},
            "amount must be a string",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-008", "id": 1, "amount": True},
            "amount must be a string",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-009", "id": 1, "amount": "10.00", "user_id": 1},
            "unexpected argument",
        ),
        (
            "finance_pay_personal_debt",
            {"idempotency_key": "s09-bad-pay-010", "id": 1, "amount": "10.00", "extra": 1},
            "unexpected argument",
        ),
        (
            "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-bad-pay-011",
                "id": 1,
                "amount": "10.00",
                "dry_run": "yes",
            },
            "dry_run must be a boolean",
        ),
    ],
)
async def test_write_tools_reject_bad_ids_and_garbage(
    sqlite_database, write_enabled, today, name, arguments, detail_part
):
    debt = await _debt("Анна", "owed_to_me", "100")
    assert debt["id"] == 1
    async with _client() as client:
        result = await _call(client, name, arguments)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert await _operations() == []
    assert await _payments() == []
    assert await connection.get_pool().fetch("SELECT * FROM api_idempotency") == []


async def test_archive_owner_scenario_two_debts_no_money_change(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    async with _client() as client:
        first = (await _ok(
            client, "finance_create_personal_debt",
            {
                "idempotency_key": "s09-owner-key1",
                "person": "Вася",
                "direction": "owed_to_me",
                "principal": "100.00",
                "opened_at": "2026-09-20",
            },
        ))["debt"]
        second = (await _ok(
            client, "finance_create_personal_debt",
            {
                "idempotency_key": "s09-owner-key2",
                "person": "Петя",
                "direction": "owed_to_me",
                "principal": "200.00",
                "opened_at": "2026-09-20",
            },
        ))["debt"]
        before_snapshot = await _ok(client, "finance_get_snapshot")
        assert before_snapshot["cash"]["total"] == "1000.00"
        assert {
            item["id"] for item in before_snapshot["debts"]
            if item["kind"] == "personal"
        } == {first["id"], second["id"]}

        dry = await _ok(
            client, "finance_set_personal_debt_archived",
            {
                "idempotency_key": "s09-arch-key1",
                "id": first["id"],
                "archived": True,
                "dry_run": True,
            },
        )
        assert dry["dry_run"] is True
        assert dry["archived"] is True
        assert dry["before"]["archived"] is False
        assert dry["after"]["archived"] is True
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert len(rows) == 2

        archived_first = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-arch-key1", "id": first["id"], "archived": True},
        )
        assert archived_first["archived"] is True
        assert archived_first["debt"]["id"] == first["id"]
        assert archived_first["debt"]["archived"] is True
        assert archived_first["debt"]["balance"] == "100.00"
        assert archived_first["debt"]["status"] == "open"
        replayed = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-arch-key1", "id": first["id"], "archived": True},
        )
        assert replayed["replayed"] is True
        assert replayed["debt"] == archived_first["debt"]

        archived_second = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-arch-key2", "id": second["id"], "archived": True},
        )
        assert archived_second["debt"]["archived"] is True
        already = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-arch-key3", "id": first["id"], "archived": True},
        )
        assert already == {"archived": True, "already_archived": True}

        open_items = (await _ok(client, "finance_list_personal_debts"))["items"]
        assert open_items == []
        archived_items = (
            await _ok(client, "finance_list_personal_debts", {"archived": True})
        )["items"]
        assert {item["id"] for item in archived_items} == {
            first["id"], second["id"]
        }
        route = await client.get("/api/personal-debts?archived=1")
        assert route.status == 200
        assert (await route.json())["items"] == archived_items
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"] == before_snapshot["cash"]
        assert not {
            item["id"] for item in after_snapshot["debts"]
            if item["kind"] == "personal"
        }
        assert await _operations() == []

        restored = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-restore-001", "id": first["id"], "archived": False},
        )
        assert restored["archived"] is False
        assert restored["debt"]["archived"] is False
        already_active = await _ok(
            client, "finance_set_personal_debt_archived",
            {"idempotency_key": "s09-restore-002", "id": first["id"], "archived": False},
        )
        assert already_active == {"archived": False, "already_active": True}
        open_items = (await _ok(client, "finance_list_personal_debts"))["items"]
        assert [item["id"] for item in open_items] == [first["id"]]
        final_snapshot = await _ok(client, "finance_get_snapshot")
        assert final_snapshot["cash"] == before_snapshot["cash"]
        assert await _operations() == []


async def test_archive_dry_run_on_already_archived_or_active(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        dry_active = await _ok(
            client, "finance_set_personal_debt_archived",
            {
                "idempotency_key": "s09-arch-dry-a1",
                "id": debt["id"],
                "archived": False,
                "dry_run": True,
            },
        )
        assert dry_active["dry_run"] is True
        assert dry_active["already_active"] is True
        assert dry_active["before"]["archived"] is False
        assert dry_active["after"]["archived"] is False
        await queries.set_personal_debt_archived(debt["id"], True)
        dry_archived = await _ok(
            client, "finance_set_personal_debt_archived",
            {
                "idempotency_key": "s09-arch-dry-a2",
                "id": debt["id"],
                "archived": True,
                "dry_run": True,
            },
        )
        assert dry_archived["already_archived"] is True
        assert dry_archived["before"]["archived"] is True
        assert dry_archived["after"]["archived"] is True
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []


async def test_archive_missing_debt_returns_not_found(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        for archived in (True, False):
            result = await _call(
                client, "finance_set_personal_debt_archived",
                {
                    "idempotency_key": f"s09-arch-missing-{int(archived)}",
                    "id": 999999,
                    "archived": archived,
                },
            )
            _assert_error(result, "not_found")
            dry = await _call(
                client, "finance_set_personal_debt_archived",
                {
                    "idempotency_key": f"s09-arch-missing-d{int(archived)}",
                    "id": 999999,
                    "archived": archived,
                    "dry_run": True,
                },
            )
            _assert_error(dry, "not_found")
    assert await connection.get_pool().fetch("SELECT * FROM api_idempotency") == []


async def test_pay_movement_direction_replay_and_already_in_balance(
    sqlite_database, write_enabled, today
):
    await _set_anchor()
    owed = await _debt("Анна", "owed_to_me", "100")
    owe = await _debt("Борис", "i_owe", "100")
    async with _client() as client:
        before_snapshot = await _ok(client, "finance_get_snapshot")
        assert before_snapshot["cash"]["total"] == "1000.00"

        arguments = {
            "idempotency_key": "s09-pay-key-001",
            "id": owed["id"],
            "amount": "40.00",
            "date": TODAY.isoformat(),
            "cash_effect": "movement",
        }
        preview = await _ok(
            client, "finance_pay_personal_debt",
            {**arguments, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert preview["paid"] is False
        assert preview["before"]["balance"] == "100.00"
        assert preview["after"]["balance"] == "60.00"
        assert preview["after"]["status"] == "open"
        assert preview["operation_created"] is True
        assert await _operations() == []
        assert await _payments() == []
        rows = await connection.get_pool().fetch(
            "SELECT * FROM api_idempotency WHERE key LIKE 'mcp:%'"
        )
        assert rows == []

        paid = await _ok(client, "finance_pay_personal_debt", arguments)
        assert paid["paid"] is True
        assert paid["debt"]["balance"] == "60.00"
        assert paid["debt"]["status"] == "open"
        operations = await _operations()
        assert len(operations) == 1
        operation = operations[0]
        assert operation["type"] == "перевод"
        assert operation["amount"] == 4000
        assert operation["transfer_direction"] == "in"
        assert operation["comment"] == "Возврат долга: Анна"
        assert operation["source"] == "tma-долг"
        assert operation["needs_review"] == 0
        payments = await _payments()
        assert len(payments) == 1
        assert payments[0]["idempotency_key"] == "s09-pay-key-001"
        assert payments[0]["cash_effect"] == "movement"
        assert payments[0]["operation_id"] == operation["id"]
        after_snapshot = await _ok(client, "finance_get_snapshot")
        assert after_snapshot["cash"]["total"] == "1040.00"
        keys = await connection.get_pool().fetch("SELECT key FROM api_idempotency")
        assert "mcp:finance_pay_personal_debt:s09-pay-key-001" in [
            row["key"] for row in keys
        ]

        replayed = await _ok(client, "finance_pay_personal_debt", arguments)
        assert replayed["paid"] is True
        assert replayed["replayed"] is True
        assert replayed["debt"] == paid["debt"]
        assert len(await _operations()) == 1
        assert len(await _payments()) == 1
        conflict = await _call(
            client, "finance_pay_personal_debt",
            {**arguments, "amount": "30.00"},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await _payments()) == 1

        in_balance_args = {
            "idempotency_key": "s09-pay-key-002",
            "id": owe["id"],
            "amount": "30.00",
            "date": TODAY.isoformat(),
            "cash_effect": "already_in_balance",
        }
        in_balance_preview = await _ok(
            client, "finance_pay_personal_debt",
            {**in_balance_args, "dry_run": True},
        )
        assert in_balance_preview["operation_created"] is False
        assert in_balance_preview["after"]["balance"] == "70.00"
        in_balance = await _ok(
            client, "finance_pay_personal_debt", in_balance_args
        )
        assert in_balance["debt"]["balance"] == "70.00"
        assert len(await _operations()) == 1
        payments = await _payments()
        assert len(payments) == 2
        assert payments[1]["operation_id"] is None
        assert payments[1]["cash_effect"] == "already_in_balance"
        assert payments[1]["idempotency_key"] == "s09-pay-key-002"
        snapshot = await _ok(client, "finance_get_snapshot")
        assert snapshot["cash"]["total"] == "1040.00"

        out_args = {
            "idempotency_key": "s09-pay-key-003",
            "id": owe["id"],
            "amount": "20.00",
            "date": TODAY.isoformat(),
            "cash_effect": "movement",
        }
        out_paid = await _ok(client, "finance_pay_personal_debt", out_args)
        assert out_paid["debt"]["balance"] == "50.00"
        operations = await _operations()
        assert len(operations) == 2
        assert operations[1]["type"] == "перевод"
        assert operations[1]["amount"] == 2000
        assert operations[1]["transfer_direction"] == "out"
        assert operations[1]["comment"] == "Возврат долга: Борис"
        snapshot = await _ok(client, "finance_get_snapshot")
        assert snapshot["cash"]["total"] == "1020.00"

        history = await _ok(
            client, "finance_get_personal_debt", {"id": owe["id"]}
        )
        assert len(history["payments"]) == 3
        assert [item["kind"] for item in history["payments"]] == [
            "payment", "payment", "advance",
        ]
        assert [item["direction"] for item in history["payments"]] == [
            "out", "out", "in",
        ]
        assert history["balance"] == "50.00"


async def test_pay_defaults_date_and_cash_effect_and_regular_type(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        result = await _ok(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-pay-default1",
                "id": debt["id"],
                "amount": "25.00",
                "payment_type": "regular",
            },
        )
    assert result["debt"]["balance"] == "75.00"
    operations = await _operations()
    assert len(operations) == 1
    assert operations[0]["op_date"] == TODAY.isoformat()
    payments = await _payments()
    assert payments[0]["pay_date"] == TODAY.isoformat()
    assert payments[0]["cash_effect"] == "movement"


async def test_pay_closes_debt_at_zero_and_then_rejects_payment(
    sqlite_database, write_enabled, today
):
    debt = await _debt("Анна", "owed_to_me", "100")
    async with _client() as client:
        paid = await _ok(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-pay-close-01",
                "id": debt["id"],
                "amount": "100.00",
                "cash_effect": "already_in_balance",
            },
        )
        assert paid["debt"]["balance"] == "0.00"
        assert paid["debt"]["status"] == "closed"
        relative = await _call(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-pay-close-02",
                "id": debt["id"],
                "amount": "10.00",
            },
        )
        _assert_error(relative, "debt_rule_violation")
        assert "закрытый" in relative["structuredContent"]["detail"]


async def test_pay_rules_overpay_closed_archived_and_early(
    sqlite_database, write_enabled, today
):
    open_debt = await _debt("Анна", "owed_to_me", "100")
    closed_debt = await _debt("Вера", "owed_to_me", "100")
    await queries.patch_personal_debt(closed_debt["id"], {"status": "closed"})
    archived_debt = await _debt("Глеб", "owed_to_me", "100")
    await queries.set_personal_debt_archived(archived_debt["id"], True)
    async with _client() as client:
        for key, dry_run in (("s09-overpay-dry1", True), ("s09-overpay-001", False)):
            result = await _call(
                client, "finance_pay_personal_debt",
                {
                    "idempotency_key": key,
                    "id": open_debt["id"],
                    "amount": "150.00",
                    "dry_run": dry_run,
                },
            )
            _assert_error(result, "debt_rule_violation")
            assert "больше остатка" in result["structuredContent"]["detail"]
        for debt, text in (
            (closed_debt, "закрытый"),
            (archived_debt, "архивный"),
        ):
            for dry_run in (True, False):
                result = await _call(
                    client, "finance_pay_personal_debt",
                    {
                        "idempotency_key": f"s09-rule-{debt['id']}-{int(dry_run)}1",
                        "id": debt["id"],
                        "amount": "10.00",
                        "dry_run": dry_run,
                    },
                )
                _assert_error(result, "debt_rule_violation")
                assert text in result["structuredContent"]["detail"]
        early = await _call(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-early-0001",
                "id": open_debt["id"],
                "amount": "10.00",
                "payment_type": "early",
            },
        )
        _assert_error(early, "invalid_tool_request")
        assert "досрочный платёж доступен только для кредитов" in early[
            "structuredContent"
        ]["detail"]
        unknown_type = await _call(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-type-bad-1",
                "id": open_debt["id"],
                "amount": "10.00",
                "payment_type": "bogus",
            },
        )
        _assert_error(unknown_type, "invalid_tool_request")
        zero = await _call(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-zero-pay-1",
                "id": open_debt["id"],
                "amount": "0.00",
            },
        )
        _assert_error(zero, "debt_rule_violation")
        zero_dry = await _call(
            client, "finance_pay_personal_debt",
            {
                "idempotency_key": "s09-zero-pay-2",
                "id": open_debt["id"],
                "amount": "0.00",
                "dry_run": True,
            },
        )
        _assert_error(zero_dry, "debt_rule_violation")
    assert await _operations() == []
    assert await _payments() == []
    assert await connection.get_pool().fetch("SELECT * FROM api_idempotency") == []


@pytest.mark.parametrize(
    ("arguments", "detail_part"),
    [
        ({}, "amount"),
        ({"amount": "-1"}, "диапазона"),
        ({"amount": "10.00", "date": "2026-02-30"}, "YYYY-MM-DD"),
        ({"amount": "10.00", "cash_effect": "cash"}, "денежный эффект"),
        ({"amount": "10.00", "cash_effect": None}, "денежный эффект"),
        ({"amount": "10.00", "payment_type": None}, "тип платежа"),
        ({"amount": "10.00", "payment_type": 1}, "тип платежа"),
    ],
)
async def test_pay_rejects_invalid_payload_fields(
    sqlite_database, write_enabled, today, arguments, detail_part
):
    debt = await _debt("Анна", "owed_to_me", "100")
    payload = {
        "idempotency_key": "s09-pay-bad-001",
        "id": debt["id"],
        **arguments,
    }
    async with _client() as client:
        result = await _call(client, "finance_pay_personal_debt", payload)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal("100.00")
    assert await connection.get_pool().fetch("SELECT * FROM api_idempotency") == []


async def test_pay_missing_debt_returns_not_found(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        for dry_run in (True, False):
            result = await _call(
                client, "finance_pay_personal_debt",
                {
                    "idempotency_key": f"s09-pay-missing-{int(dry_run)}",
                    "id": 999999,
                    "amount": "10.00",
                    "dry_run": dry_run,
                },
            )
            _assert_error(result, "not_found")
    assert await connection.get_pool().fetch("SELECT * FROM api_idempotency") == []


async def test_audit_log_for_personal_debt_writes_without_sensitive_data(
    sqlite_database, write_enabled, today, caplog
):
    key = "s09-audit-key-01"
    person = "Секретный Человек"
    comment = "секретный комментарий"
    amount = "777.77"
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        created = await _ok(
            client, "finance_create_personal_debt",
            {
                "idempotency_key": key,
                "person": person,
                "direction": "owed_to_me",
                "principal": amount,
                "opened_at": TODAY.isoformat(),
                "comment": comment,
            },
        )
        debt_id = created["debt"]["id"]
        dry_update = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-audit-key-02",
                "id": debt_id,
                "changes": {"comment": comment},
                "dry_run": True,
            },
        )
        assert dry_update["dry_run"] is True
        updated = await _ok(
            client, "finance_update_personal_debt",
            {
                "idempotency_key": "s09-audit-key-03",
                "id": debt_id,
                "changes": {"comment": comment},
            },
        )
        assert updated["updated"] is True
        archived = await _ok(
            client, "finance_set_personal_debt_archived",
            {
                "idempotency_key": "s09-audit-key-04",
                "id": debt_id,
                "archived": True,
            },
        )
        assert archived["archived"] is True
        rejected = await _call(
            client, "finance_create_personal_debt",
            {
                "idempotency_key": "s09-audit-key-05",
                "person": person,
                "direction": "bad",
                "principal": amount,
            },
        )
        _assert_error(rejected, "invalid_tool_request")
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]
    assert len(lines) == 5
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    assert lines[0] == (
        f"mcp_write tool=finance_create_personal_debt outcome=ok code=- "
        f"operation_id=- entity_id={debt_id} key_hash={key_hash}"
    )
    assert lines[1] == (
        "mcp_write tool=finance_update_personal_debt outcome=ok code=- "
        f"operation_id=- entity_id={debt_id} "
        f"key_hash={hashlib.sha256(b's09-audit-key-02').hexdigest()[:8]}"
    )
    assert lines[2].startswith(
        "mcp_write tool=finance_update_personal_debt outcome=ok code=- "
        f"operation_id=- entity_id={debt_id}"
    )
    assert lines[3].startswith(
        "mcp_write tool=finance_set_personal_debt_archived outcome=ok code=- "
        f"operation_id=- entity_id={debt_id}"
    )
    assert "outcome=rejected code=invalid_tool_request operation_id=- entity_id=-" in lines[4]
    all_log_text = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (TOKEN, key, person, comment, amount, "s09-audit-key-02"):
        assert secret not in all_log_text


async def test_personal_debt_service_edge_cases(
    sqlite_database, today, monkeypatch
):
    assert await mcp_personal_debts.get_debt(999999) is None
    assert (await mcp_personal_debts.update(
        0, {"comment": "x"}, idempotency_key="svc-edge-key01"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.update(
        999999, {"comment": "x"}, idempotency_key="svc-edge-key02"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.set_archived(
        0, True, idempotency_key="svc-edge-key03"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.set_archived(
        999999, True, idempotency_key="svc-edge-key04"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.pay(
        0, {"amount": "10.00"}, idempotency_key="svc-edge-key05"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.pay(
        999999, {"amount": "10.00"}, idempotency_key="svc-edge-key06"
    ))["error"] == "not_found"
    assert (await mcp_personal_debts.pay(
        999999, {"amount": "10.00"}, idempotency_key="svc-edge-key07", dry_run=True
    ))["error"] == "not_found"
    debt = await _debt("Анна", "owed_to_me", "100")
    assert (await mcp_personal_debts.create(
        ["not", "object"], idempotency_key="svc-edge-key08"
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.update(
        debt["id"], "bad", idempotency_key="svc-edge-key09"
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.update(
        debt["id"],
        {"comment": "x"},
        expected="bad",
        idempotency_key="svc-edge-key10",
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.update(
        debt["id"],
        {"principal": 100},
        idempotency_key="svc-edge-key11",
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.set_archived(
        debt["id"], "1", idempotency_key="svc-edge-key12"
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.pay(
        debt["id"], ["bad"], idempotency_key="svc-edge-key13"
    ))["error"] == "invalid_tool_request"
    assert (await mcp_personal_debts.pay(
        debt["id"], {"amount": 100}, idempotency_key="svc-edge-key14"
    ))["error"] == "invalid_tool_request"

    async def failing_insert(**_fields):
        raise ValueError("сбой вставки")

    monkeypatch.setattr(queries, "insert_personal_debt", failing_insert)
    assert (await mcp_personal_debts.create(
        {
            "person": "Анна",
            "direction": "owed_to_me",
            "principal": "10.00",
        },
        idempotency_key="svc-edge-key15",
    ))["error"] == "invalid_tool_request"

    async def failing_patch(_debt_id, _fields):
        raise queries.DebtPaymentError("нельзя")

    async def bad_patch(_debt_id, _fields):
        raise ValueError("плохо")

    async def none_patch(_debt_id, _fields):
        return None

    for patch, expected in (
        (failing_patch, "debt_rule_violation"),
        (bad_patch, "invalid_tool_request"),
        (none_patch, "not_found"),
    ):
        monkeypatch.setattr(queries, "patch_personal_debt", patch)
        assert (await mcp_personal_debts.update(
            debt["id"], {"comment": "x"}, idempotency_key=f"svc-patch-{expected[:4]}1"
        ))["error"] == expected

    async def failing_archive(_debt_id, _archived):
        raise queries.DebtPaymentError("нельзя")

    async def bad_archive(_debt_id, _archived):
        raise ValueError("плохо")

    async def none_archive(_debt_id, _archived):
        return None

    for archive, expected in (
        (failing_archive, "debt_rule_violation"),
        (bad_archive, "invalid_tool_request"),
        (none_archive, "not_found"),
    ):
        monkeypatch.setattr(queries, "set_personal_debt_archived", archive)
        assert (await mcp_personal_debts.set_archived(
            debt["id"], True, idempotency_key=f"svc-arch-{expected[:4]}1"
        ))["error"] == expected

    async def failing_pay(*_args, **_kwargs):
        raise queries.DebtPaymentError("нельзя")

    async def bad_pay(*_args, **_kwargs):
        raise ValueError("плохо")

    async def none_pay(*_args, **_kwargs):
        return None

    for payment, expected in (
        (failing_pay, "debt_rule_violation"),
        (bad_pay, "invalid_tool_request"),
        (none_pay, "not_found"),
    ):
        monkeypatch.setattr(queries, "create_personal_debt_payment", payment)
        assert (await mcp_personal_debts.pay(
            debt["id"], {"amount": "10.00"},
            idempotency_key=f"svc-pay-{expected[:4]}1",
        ))["error"] == expected
