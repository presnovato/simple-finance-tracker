import hashlib
import json
import logging
from datetime import date
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.server import create_app
from finance_bot.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES
from finance_bot.database import connection, queries
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations

TOKEN = "finance-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {TOKEN}"}
TODAY = date(2026, 9, 21)
READ_TOOL_NAMES = [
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
WRITE_TOOL_NAMES = [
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
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    return TODAY


@pytest.fixture
def write_enabled(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)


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


def _create_args(key="create-key-0001", **overrides):
    arguments = {
        "idempotency_key": key,
        "type": "расход",
        "amount": "100.00",
        "category": "Еда дома",
        "op_date": TODAY.isoformat(),
    }
    arguments.update(overrides)
    return arguments


async def _insert(
    op_date=TODAY,
    type_="расход",
    amount="100",
    *,
    category="Еда дома",
    comment=None,
    needs_review=False,
    transfer_direction=None,
) -> int:
    return await queries.insert_operation(
        op_date, type_, Decimal(amount), category, comment, None,
        "mcp-test", needs_review, transfer_direction,
    )


async def _loan_payment():
    debt = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None,
    )
    op_id = await _insert(
        category="Финансовые обязательства", comment="Платёж по кредиту"
    )
    await queries.record_debt_payment(
        debt["id"], op_id, TODAY, Decimal("100"), principal_amount=Decimal("75")
    )
    return debt, op_id


async def _snapshot():
    pool = connection.get_pool()
    tables = (
        "operations", "api_idempotency", "debts", "debt_payments", "card_movements"
    )
    return {
        table: [
            dict(row)
            for row in await pool.fetch(f"SELECT * FROM {table} ORDER BY 1")
        ]
        for table in tables
    }


def _audit_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "finance_bot.api.mcp"
        and record.getMessage().startswith("mcp_write tool=")
    ]


def test_write_disabled_in_config_by_default():
    from finance_bot import config

    assert config.FINANCE_MCP_WRITE_ENABLED is False


async def test_write_tools_disabled_by_default(
    sqlite_database, monkeypatch, caplog
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", False)
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_TOOL_NAMES
        assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)

        initialized = await client.post(
            "/mcp",
            data=json.dumps(_rpc(
                "initialize",
                {"protocolVersion": "2025-11-25", "capabilities": {}},
            )),
            headers={**AUTH_HEADERS, "Content-Type": "application/json"},
        )
        instructions = (await initialized.json())["result"]["instructions"]
        assert "write tools are disabled" in instructions
        assert "All Finance Tracker tools are read-only" not in instructions

        categories = await _ok(client, "finance_list_categories")
        assert categories["expense"] == list(EXPENSE_CATEGORIES)
        assert categories["income"] == list(INCOME_CATEGORIES)

        calls = [
            ("finance_create_operation", _create_args()),
            (
                "finance_update_operation",
                {
                    "idempotency_key": "update-key-0001",
                    "id": 1,
                    "changes": {"amount": "200.00"},
                },
            ),
            (
                "finance_confirm_operation",
                {"idempotency_key": "confirm-key-0001", "id": 1},
            ),
            (
                "finance_delete_operation",
                {
                    "idempotency_key": "delete-key-0001",
                    "id": 1,
                    "confirm": True,
                },
            ),
            (
                "finance_restore_operation",
                {"idempotency_key": "restore-key-0001", "id": 1},
            ),
        ]
        for name, arguments in calls:
            result = await _call(client, name, arguments)
            _assert_error(result, "write_disabled")
        assert await queries.list_operations() == []
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []
    lines = _audit_lines(caplog)
    assert len(lines) == 5
    assert all("outcome=rejected code=write_disabled" in line for line in lines)


async def test_enabled_write_tools_listed_with_annotations_and_descriptions(
    sqlite_database, write_enabled
):
    async with _client() as client:
        tools = await _tools_list(client)
        by_name = {tool["name"]: tool for tool in tools}
        assert [tool["name"] for tool in tools] == READ_TOOL_NAMES + WRITE_TOOL_NAMES
        for name in WRITE_TOOL_NAMES:
            tool = by_name[name]
            schema = tool["inputSchema"]
            assert schema["additionalProperties"] is False
            assert "user_id" not in schema["properties"]
            assert "idempotency_key" in schema["properties"]
            assert "idempotency_key" in schema["required"]
            assert tool["annotations"]["readOnlyHint"] is False
            assert tool["annotations"]["idempotentHint"] is True
            if name == "finance_delete_operation":
                assert tool["annotations"]["destructiveHint"] is True
                assert "Soft-delete" in tool["description"]
                assert "confirm true" in tool["description"]
                assert "confirmation_required" in tool["description"]
            elif name == "finance_delete_crypto_transaction":
                assert tool["annotations"]["destructiveHint"] is True
                assert "confirm true" in tool["description"]
                assert "confirmation_required" in tool["description"]
            else:
                assert tool["annotations"]["destructiveHint"] is False

        create = by_name["finance_create_operation"]
        assert "possible_duplicate" in create["description"]
        assert "allow_duplicate" in create["description"]
        assert "#кредитка_" in create["description"]
        assert "purchases increase debt without spending own money" in create["description"]
        assert "repayments are expenses that reduce own money and card debt" in create["description"]
        assert "without writing anything" in create["description"]
        assert set(create["inputSchema"]["required"]) == {
            "idempotency_key", "type", "amount"
        }
        assert create["inputSchema"]["properties"]["amount"]["type"] == "string"

        update = by_name["finance_update_operation"]
        assert update["inputSchema"]["properties"]["changes"]["additionalProperties"] is False
        assert set(update["inputSchema"]["properties"]["changes"]["properties"]) == {
            "amount", "category", "op_date", "type", "comment", "account",
            "note", "transfer_direction",
        }
        assert update["inputSchema"]["properties"]["changes"]["minProperties"] == 1
        assert update["inputSchema"]["properties"]["expected"]["additionalProperties"] is False
        assert "without writing anything" in update["description"]
        assert "conflict" in update["description"]

        delete = by_name["finance_delete_operation"]
        assert "confirm" not in delete["inputSchema"]["required"]
        assert delete["inputSchema"]["properties"]["confirm"]["type"] == "boolean"

        initialized = await client.post(
            "/mcp",
            data=json.dumps(_rpc(
                "initialize",
                {"protocolVersion": "2025-11-25", "capabilities": {}},
            )),
            headers={**AUTH_HEADERS, "Content-Type": "application/json"},
        )
        instructions = (await initialized.json())["result"]["instructions"]
        assert "idempotency_key" in instructions
        assert "dry_run" in instructions
        assert "All Finance Tracker tools are read-only" not in instructions


async def test_end_to_end_write_flow(sqlite_database, write_enabled, today):
    async with _client() as client:
        created_result = await _call(
            client,
            "finance_create_operation",
            _create_args(key="e2e-create-0001", amount="1500.00", comment="обед"),
        )
        assert "isError" not in created_result
        created = created_result["structuredContent"]
        assert json.loads(created_result["content"][0]["text"]) == created
        assert created["created"] is True
        assert created["replayed"] is False
        operation = created["operation"]
        assert operation["amount"] == "1500.00"
        assert operation["op_date"] == TODAY.isoformat()
        assert operation["source"] == "mcp"
        op_id = operation["id"]

        fetched = await _ok(client, "finance_get_operation", {"id": op_id})
        assert fetched["id"] == op_id
        assert fetched["deleted"] is False

        listed = await _ok(
            client,
            "finance_list_operations",
            {"date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()},
        )
        assert [item["id"] for item in listed["items"]] == [op_id]
        assert listed["items"][0]["amount"] == "1500.00"

        updated = await _ok(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "e2e-update-0001",
                "id": op_id,
                "changes": {"amount": "1600.50"},
                "expected": {"amount": "1500.00"},
            },
        )
        assert updated["updated"] is True
        assert updated["operation"]["amount"] == "1600.50"

        confirmed = await _ok(
            client,
            "finance_confirm_operation",
            {"idempotency_key": "e2e-confirm-001", "id": op_id},
        )
        assert confirmed["confirmed"] is True
        assert confirmed["operation"]["needs_review"] is False

        preview = await _call(
            client,
            "finance_delete_operation",
            {"idempotency_key": "e2e-delete-prev", "id": op_id},
        )
        _assert_error(preview, "confirmation_required")
        assert preview["structuredContent"]["operation"]["id"] == op_id
        assert "links" not in preview["structuredContent"]
        assert await queries.get_operation(op_id) is not None

        deleted = await _ok(
            client,
            "finance_delete_operation",
            {
                "idempotency_key": "e2e-delete-0001",
                "id": op_id,
                "confirm": True,
            },
        )
        assert deleted == {"deleted": True, "id": op_id}
        assert await queries.get_operation(op_id) is None

        deleted_again = await _ok(
            client,
            "finance_delete_operation",
            {
                "idempotency_key": "e2e-delete-0002",
                "id": op_id,
                "confirm": True,
            },
        )
        assert deleted_again["deleted"] is True
        assert deleted_again["already_deleted"] is True

        restored = await _ok(
            client,
            "finance_restore_operation",
            {"idempotency_key": "e2e-restore-001", "id": op_id},
        )
        assert restored["restored"] is True
        assert restored["operation"]["id"] == op_id
        stored = await queries.get_operation(op_id)
        assert stored["amount"] == Decimal("1600.50")
        assert stored["deleted_at"] is None

        restore_again = await _ok(
            client,
            "finance_restore_operation",
            {"idempotency_key": "e2e-restore-002", "id": op_id},
        )
        assert restore_again == {"restored": False, "already_active": True}


async def test_delete_preview_includes_links_and_requires_confirm(
    sqlite_database, write_enabled, today
):
    _, op_id = await _loan_payment()
    async with _client() as client:
        for key, extra in (
            ("delete-prev-0001", {}),
            ("delete-prev-0002", {"confirm": False}),
        ):
            preview = await _call(
                client,
                "finance_delete_operation",
                {"idempotency_key": key, "id": op_id, **extra},
            )
            _assert_error(preview, "confirmation_required")
            payload = preview["structuredContent"]
            assert payload["operation"]["id"] == op_id
            assert payload["links"] == ["платёж по кредиту"]
            assert json.loads(preview["content"][0]["text"]) == payload
        assert await queries.get_operation(op_id) is not None
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []


async def test_create_duplicate_requires_allow_duplicate(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        first = await _ok(
            client,
            "finance_create_operation",
            _create_args(key="dup-first-0001", comment="первый"),
        )
        assert first["created"] is True
        second = await _call(
            client,
            "finance_create_operation",
            _create_args(key="dup-second-001", comment="второй"),
        )
        _assert_error(second, "possible_duplicate")
        payload = second["structuredContent"]
        assert payload["duplicate_id"] == first["operation"]["id"]
        assert payload["duplicate"]["id"] == first["operation"]["id"]
        assert payload["duplicate"]["amount"] == "100.00"
        assert len(await queries.list_operations()) == 1
        rows = await connection.get_pool().fetch("SELECT key FROM api_idempotency")
        assert [row["key"] for row in rows] == [
            "mcp:finance_create_operation:dup-first-0001"
        ]

        retry = await _ok(
            client,
            "finance_create_operation",
            _create_args(
                key="dup-second-001", comment="второй", allow_duplicate=True
            ),
        )
        assert retry["created"] is True
        assert retry["replayed"] is False
        assert len(await queries.list_operations()) == 2


async def test_create_replay_and_idempotency_conflict(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        arguments = _create_args(key="replay-create-01", amount="120.00")
        first = await _ok(client, "finance_create_operation", arguments)
        second = await _ok(client, "finance_create_operation", arguments)
        assert first["created"] is True
        assert first["replayed"] is False
        assert second["created"] is True
        assert second["replayed"] is True
        assert second["operation"] == first["operation"]
        assert len(await queries.list_operations()) == 1

        conflict = await _call(
            client,
            "finance_create_operation",
            _create_args(key="replay-create-01", amount="121.00"),
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.list_operations()) == 1


async def test_update_replay_conflict_and_dry_run(
    sqlite_database, write_enabled, today
):
    op_id = await _insert(amount="100", comment="исходная", needs_review=True)
    async with _client() as client:
        arguments = {
            "idempotency_key": "replay-update-01",
            "id": op_id,
            "changes": {"amount": "200.00", "comment": "новая"},
        }
        first = await _ok(client, "finance_update_operation", arguments)
        second = await _ok(client, "finance_update_operation", arguments)
        assert first["updated"] is True
        assert second["updated"] is True
        assert second["replayed"] is True
        assert second["operation"] == first["operation"]
        stored = await queries.get_operation(op_id)
        assert stored["amount"] == Decimal("200.00")
        assert stored["comment"] == "новая"
        assert stored["needs_review"] is False

        conflict = await _call(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "replay-update-01",
                "id": op_id,
                "changes": {"amount": "300.00"},
            },
        )
        _assert_error(conflict, "idempotency_conflict")
        assert (await queries.get_operation(op_id))["amount"] == Decimal("200.00")

        before = await _snapshot()
        preview = await _ok(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "dry-update-0001",
                "id": op_id,
                "changes": {"amount": "777.00", "comment": "черновик"},
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["updated"] is False
        assert preview["operation"]["amount"] == "777.00"
        assert preview["operation"]["comment"] == "черновик"
        assert await _snapshot() == before

        applied = await _ok(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "dry-update-0001",
                "id": op_id,
                "changes": {"amount": "777.00", "comment": "черновик"},
            },
        )
        assert applied["updated"] is True
        assert "replayed" not in applied


async def test_create_dry_run_writes_nothing_and_keeps_key_free(
    sqlite_database, write_enabled, today
):
    before = await _snapshot()
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_create_operation",
            _create_args(
                key="dry-create-0001",
                amount="500.00",
                comment="черновик",
                dry_run=True,
            ),
        )
        assert preview["dry_run"] is True
        assert preview["created"] is False
        assert preview["operation"]["amount"] == "500.00"
        assert preview["operation"]["comment"] == "черновик"
        assert await _snapshot() == before

        created = await _ok(
            client,
            "finance_create_operation",
            _create_args(key="dry-create-0001", amount="500.00", comment="черновик"),
        )
        assert created["created"] is True
        assert created["replayed"] is False
        assert len(await queries.list_operations()) == 1


async def test_confirm_and_restore_replays_are_safe(
    sqlite_database, write_enabled, today
):
    op_id = await _insert(needs_review=True)
    async with _client() as client:
        confirm_key = {"idempotency_key": "replay-confirm-1", "id": op_id}
        first = await _ok(client, "finance_confirm_operation", confirm_key)
        second = await _ok(client, "finance_confirm_operation", confirm_key)
        assert first["confirmed"] is True
        assert second["confirmed"] is True
        assert second["replayed"] is True
        assert (await queries.get_operation(op_id))["needs_review"] is False

        other_key = await _ok(
            client,
            "finance_confirm_operation",
            {"idempotency_key": "confirm-other-01", "id": op_id},
        )
        assert other_key["confirmed"] is True

        delete_key = {
            "idempotency_key": "replay-delete-01",
            "id": op_id,
            "confirm": True,
        }
        deleted = await _ok(client, "finance_delete_operation", delete_key)
        replayed_delete = await _ok(
            client, "finance_delete_operation", delete_key
        )
        assert deleted["deleted"] is True
        assert replayed_delete["replayed"] is True
        assert replayed_delete["deleted"] is True
        conflict_delete = await _call(
            client,
            "finance_delete_operation",
            {
                "idempotency_key": "replay-delete-01",
                "id": op_id,
                "confirm": False,
            },
        )
        _assert_error(conflict_delete, "idempotency_conflict")

        restore_key = {
            "idempotency_key": "replay-restore-1",
            "id": op_id,
        }
        restored = await _ok(client, "finance_restore_operation", restore_key)
        replayed_restore = await _ok(
            client, "finance_restore_operation", restore_key
        )
        assert restored["restored"] is True
        assert replayed_restore["replayed"] is True
        assert replayed_restore["restored"] is True
        already = await _ok(
            client,
            "finance_restore_operation",
            {"idempotency_key": "restore-active-1", "id": op_id},
        )
        assert already == {"restored": False, "already_active": True}


@pytest.mark.parametrize(
    ("name", "arguments", "detail_part"),
    [
        (
            "finance_create_operation",
            {
                "type": "расход",
                "amount": "100.00",
                "category": "Еда дома",
            },
            "idempotency_key",
        ),
        (
            "finance_create_operation",
            _create_args(key="short"),
            "idempotency_key",
        ),
        (
            "finance_create_operation",
            _create_args(key="bad key 123"),
            "idempotency_key",
        ),
        (
            "finance_create_operation",
            _create_args(user_id=1),
            "unexpected argument",
        ),
        (
            "finance_create_operation",
            _create_args(dry_run="yes"),
            "dry_run must be a boolean",
        ),
        (
            "finance_create_operation",
            _create_args(allow_duplicate=1),
            "allow_duplicate must be a boolean",
        ),
        (
            "finance_create_operation",
            _create_args(amount=100),
            "amount must be a string",
        ),
        (
            "finance_create_operation",
            _create_args(amount=10.5),
            "amount must be a string",
        ),
        (
            "finance_create_operation",
            _create_args(comment="x" * 501),
            "comment",
        ),
        (
            "finance_create_operation",
            _create_args(category="Неизвестная"),
            "категория",
        ),
        (
            "finance_create_operation",
            _create_args(op_date="2026-09-22"),
            "будущем",
        ),
        (
            "finance_create_operation",
            _create_args(type="перевод?"),
            "тип",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0001",
                "id": 1,
                "changes": {"amount": "200.00"},
                "user_id": 1,
            },
            "unexpected argument",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0002",
                "id": 1,
                "changes": "amount=200",
            },
            "changes must be an object",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0003",
                "id": 1,
                "changes": {},
            },
            "нет полей",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0004",
                "id": 1,
                "changes": {"unknown": 1},
            },
            "неизвестные поля",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0005",
                "id": 1,
                "changes": {"amount": 100},
            },
            "amount must be a string",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0006",
                "id": 1,
                "changes": {"amount": "200.00"},
                "expected": "100.00",
            },
            "expected must be an object",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0007",
                "id": 1,
                "changes": {"amount": "200.00"},
                "expected": {"unknown": "x"},
            },
            "неизвестные поля expected",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0008",
                "id": 1,
                "changes": {"amount": "200.00"},
                "dry_run": "yes",
            },
            "dry_run must be a boolean",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0009",
                "id": True,
                "changes": {"amount": "200.00"},
            },
            "positive integer",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0010",
                "id": "1",
                "changes": {"amount": "200.00"},
            },
            "positive integer",
        ),
        (
            "finance_update_operation",
            {
                "idempotency_key": "bad-update-0011",
                "id": 1,
                "changes": {"amount": "200.00"},
                "expected": {"amount": 100},
            },
            "amount must be a string",
        ),
        (
            "finance_update_operation",
            {
                "id": 1,
                "changes": {"amount": "200.00"},
            },
            "idempotency_key",
        ),
        (
            "finance_confirm_operation",
            {"idempotency_key": "bad-confirm-001", "id": 1, "user_id": 1},
            "unexpected argument",
        ),
        (
            "finance_confirm_operation",
            {"idempotency_key": "bad-confirm-002", "id": True},
            "positive integer",
        ),
        (
            "finance_delete_operation",
            {"idempotency_key": "bad-delete-0001", "id": 1, "confirm": 1},
            "confirm must be a boolean",
        ),
        (
            "finance_delete_operation",
            {"idempotency_key": "bad-delete-0002", "id": 1, "confirm": "true"},
            "confirm must be a boolean",
        ),
        (
            "finance_delete_operation",
            {
                "idempotency_key": "bad-delete-0003",
                "id": 1,
                "confirm": True,
                "user_id": 1,
            },
            "unexpected argument",
        ),
        (
            "finance_delete_operation",
            {"id": 1, "confirm": True},
            "idempotency_key",
        ),
        (
            "finance_restore_operation",
            {"idempotency_key": "bad-restore-001", "id": 1, "extra": 1},
            "unexpected argument",
        ),
        (
            "finance_restore_operation",
            {"id": 1},
            "idempotency_key",
        ),
        (
            "finance_restore_operation",
            {"idempotency_key": "bad-restore-002", "id": 0},
            "positive integer",
        ),
    ],
)
async def test_write_tools_reject_garbage_arguments(
    sqlite_database, write_enabled, today, name, arguments, detail_part
):
    op_id = await _insert()
    assert op_id == 1
    async with _client() as client:
        result = await _call(client, name, arguments)
    _assert_error(result, "invalid_tool_request")
    assert detail_part in result["structuredContent"]["detail"]
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    assert await queries.get_operation(1) is not None
    assert await queries.list_operations() != []


async def test_update_expected_conflict_and_unknown_fields(
    sqlite_database, write_enabled, today
):
    op_id = await _insert(amount="100", comment="обед", needs_review=True)
    async with _client() as client:
        conflict = await _call(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "conflict-upd-001",
                "id": op_id,
                "changes": {"amount": "150.00"},
                "expected": {"amount": "999.00"},
            },
        )
        _assert_error(conflict, "conflict")
        stored = await queries.get_operation(op_id)
        assert stored["amount"] == Decimal("100.00")
        assert stored["needs_review"] is True
        rows = await connection.get_pool().fetch("SELECT * FROM api_idempotency")
        assert rows == []

        bad_expected = await _call(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "conflict-upd-002",
                "id": op_id,
                "changes": {"amount": "150.00"},
                "expected": {"amount": "abc"},
            },
        )
        _assert_error(bad_expected, "invalid_tool_request")


async def test_not_found_and_deleted_operation_rules(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        for name, arguments in (
            (
                "finance_update_operation",
                {
                    "idempotency_key": "missing-upd-0001",
                    "id": 999999,
                    "changes": {"amount": "1.00"},
                },
            ),
            (
                "finance_confirm_operation",
                {"idempotency_key": "missing-cnf-0001", "id": 999999},
            ),
            (
                "finance_delete_operation",
                {
                    "idempotency_key": "missing-del-0001",
                    "id": 999999,
                    "confirm": True,
                },
            ),
            (
                "finance_restore_operation",
                {"idempotency_key": "missing-rst-0001", "id": 999999},
            ),
        ):
            result = await _call(client, name, arguments)
            _assert_error(result, "not_found")

        op_id = await _insert(needs_review=True)
        await queries.soft_delete_operation(op_id)
        deleted_update = await _call(
            client,
            "finance_update_operation",
            {
                "idempotency_key": "deleted-upd-0001",
                "id": op_id,
                "changes": {"amount": "200.00"},
            },
        )
        _assert_error(deleted_update, "not_found")
        deleted_confirm = await _call(
            client,
            "finance_confirm_operation",
            {"idempotency_key": "deleted-cnf-0001", "id": op_id},
        )
        _assert_error(deleted_confirm, "not_found")
        assert await queries.get_operation(op_id) is None


async def test_card_operations_and_debt_errors_are_mapped(
    sqlite_database, write_enabled, today
):
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    async with _client() as client:
        created = await _ok(
            client,
            "finance_create_operation",
            _create_args(
                key="card-create-0001",
                amount="300.00",
                comment="#кредитка_альфа",
            ),
        )
        assert created["created"] is True
        operation = created["operation"]
        assert operation["card_effect"] == "purchase"
        assert operation["card_tag"] == "альфа"
        debt = await queries.get_debt(card["id"])
        assert debt["balance"] == Decimal("300.00")
        movements = await connection.get_pool().fetch(
            "SELECT * FROM card_movements"
        )
        assert len(movements) == 1

        missing = await _call(
            client,
            "finance_create_operation",
            _create_args(
                key="card-missing-001",
                amount="50.00",
                comment="#кредитка_втб",
            ),
        )
        _assert_error(missing, "card_not_found")

        violation = await _call(
            client,
            "finance_create_operation",
            _create_args(
                key="card-bad-00001",
                type="доход",
                category="Зарплата",
                amount="50.00",
                comment="#кредитка_альфа",
            ),
        )
        _assert_error(violation, "debt_rule_violation")
        assert "detail" in violation["structuredContent"]
        assert len(await queries.list_operations()) == 1
        rows = await connection.get_pool().fetch("SELECT key FROM api_idempotency")
        assert [row["key"] for row in rows] == [
            "mcp:finance_create_operation:card-create-0001"
        ]


async def test_update_debt_rule_violation_dry_run_and_real(
    sqlite_database, write_enabled, today
):
    _, op_id = await _loan_payment()
    async with _client() as client:
        for key, dry_run in (
            ("loan-update-dry01", True),
            ("loan-update-real1", False),
        ):
            result = await _call(
                client,
                "finance_update_operation",
                {
                    "idempotency_key": key,
                    "id": op_id,
                    "changes": {"amount": "50.00"},
                    "dry_run": dry_run,
                },
            )
            _assert_error(result, "debt_rule_violation")
        stored = await queries.get_operation(op_id)
        assert stored["amount"] == Decimal("100.00")


async def test_emoji_comment_is_stored_without_logging_it(
    sqlite_database, write_enabled, today, caplog
):
    comment = "ужин 🍜 с друзьями"
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        result = await _ok(
            client,
            "finance_create_operation",
            _create_args(key="emoji-key-0001", comment=comment),
        )
    assert result["created"] is True
    assert result["operation"]["comment"] == comment
    assert comment not in caplog.text


async def test_create_uses_bot_from_app_for_budget_notification(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    bot = FakeBot()
    async with _client(bot=bot) as client:
        created = await _ok(
            client,
            "finance_create_operation",
            _create_args(key="bot-notify-0001", amount="250.00"),
        )
    assert created["created"] is True
    assert calls == [(bot, TODAY)]


async def test_write_tools_require_agent_token(sqlite_database, write_enabled):
    async with _client() as client:
        response = await client.post(
            "/mcp",
            data=json.dumps(_rpc(
                "tools/call",
                {
                    "name": "finance_create_operation",
                    "arguments": _create_args(),
                },
            )),
            headers={"Content-Type": "application/json"},
        )
        assert response.status == 401
        assert (await response.json()) == {"error": "invalid_agent_token"}
    assert await queries.list_operations() == []


async def test_audit_log_line_per_write_without_secrets(
    sqlite_database, write_enabled, today, monkeypatch, caplog
):
    key = "audit-key-0001"
    comment = "ужин с коллегой"
    amount = "777.77"
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        created = await _ok(
            client,
            "finance_create_operation",
            _create_args(key=key, amount=amount, comment=comment),
        )
        op_id = created["operation"]["id"]
        replayed = await _ok(
            client,
            "finance_create_operation",
            _create_args(key=key, amount=amount, comment=comment),
        )
        assert replayed["replayed"] is True

        rejected = await _call(
            client,
            "finance_create_operation",
            _create_args(
                key="audit-key-0002", amount=amount, comment=comment, user_id=1
            ),
        )
        _assert_error(rejected, "invalid_tool_request")

        async def boom(*args, **kwargs):
            raise RuntimeError(f"secret failure {key} {amount} {comment}")

        monkeypatch.setattr(mcp_operations, "create", boom)
        failed = await _call(
            client,
            "finance_create_operation",
            _create_args(key="audit-key-0003", amount="50.00"),
        )
        _assert_error(failed, "internal_error")
        assert "secret failure" not in failed["content"][0]["text"]
        assert "boom" not in failed["content"][0]["text"]

    lines = _audit_lines(caplog)
    assert len(lines) == 4
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    assert lines[0] == (
        f"mcp_write tool=finance_create_operation outcome=ok code=- "
        f"operation_id={op_id} key_hash={key_hash}"
    )
    assert lines[1] == (
        f"mcp_write tool=finance_create_operation outcome=replayed code=- "
        f"operation_id={op_id} key_hash={key_hash}"
    )
    assert "outcome=rejected code=invalid_tool_request" in lines[2]
    assert "outcome=error code=internal_error" in lines[3]
    assert "operation_id=-" in lines[3]

    all_log_text = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (
        TOKEN,
        key,
        "audit-key-0002",
        "audit-key-0003",
        comment,
        amount,
        "secret failure",
    ):
        assert secret not in all_log_text


async def test_audit_logs_missing_key_as_dash(
    sqlite_database, write_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    async with _client() as client:
        result = await _call(
            client,
            "finance_create_operation",
            {
                "type": "расход",
                "amount": "100.00",
                "category": "Еда дома",
                "op_date": TODAY.isoformat(),
            },
        )
        _assert_error(result, "invalid_tool_request")
    lines = _audit_lines(caplog)
    assert len(lines) == 1
    assert lines[0] == (
        "mcp_write tool=finance_create_operation outcome=rejected "
        "code=invalid_tool_request operation_id=- key_hash=-"
    )


async def test_create_reflected_in_week_and_list(
    sqlite_database, write_enabled, today
):
    async with _client() as client:
        before = await _ok(
            client, "finance_get_week", {"week_start": "2026-09-21"}
        )
        created = await _ok(
            client,
            "finance_create_operation",
            _create_args(key="week-reflect-01", amount="250.00"),
        )
        after = await _ok(
            client, "finance_get_week", {"week_start": "2026-09-21"}
        )
        assert after != before
        listed = await _ok(
            client,
            "finance_list_operations",
            {"date_from": "2026-09-21", "date_to": "2026-09-21"},
        )
        assert [item["id"] for item in listed["items"]] == [
            created["operation"]["id"]
        ]
