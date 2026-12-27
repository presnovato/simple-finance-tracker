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
from finance_bot.api.routes import subscriptions as subscription_routes
from finance_bot.api.routes import upcoming as upcoming_routes
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations, mcp_subscriptions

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
SUBSCRIPTION_FIELDS = (
    "title", "amount", "period", "next_charge", "category", "comment",
    "status",
)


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
    monkeypatch.setattr(mcp_subscriptions, "effective_today", lambda: TODAY)
    monkeypatch.setattr(subscription_routes, "effective_today", lambda: TODAY)
    monkeypatch.setattr(upcoming_routes, "effective_today", lambda: TODAY)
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


async def _seed_subscription(
    *,
    title: str = "Музыка",
    amount: str = "899.00",
    period: str = "monthly",
    next_charge: date = TODAY,
    category: str = "Подписки",
    comment: str | None = "семейный план",
):
    return await queries.insert_subscription(
        title=title,
        amount=Decimal(amount),
        period=period,
        next_charge=next_charge,
        category=category,
        comment=comment,
    )


async def _idempotency_keys():
    rows = await connection.get_pool().fetch(
        "SELECT key FROM api_idempotency ORDER BY key"
    )
    return [row["key"] for row in rows]


async def _set_anchor(amount: str = "10000.00"):
    await balance_service.set_anchor(
        Decimal(amount),
        date(2026, 9, 20),
        moment=datetime(2026, 9, 20, tzinfo=timezone.utc),
    )


async def _subscription_fields(subscription: dict) -> dict:
    return {
        field: subscription.get(field)
        for field in SUBSCRIPTION_FIELDS
    }


async def test_subscription_tools_listed_with_schemas_and_annotations(
    write_enabled,
):
    async with _client() as client:
        tools = await _tools_list(client)
    assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
    by_name = {tool["name"]: tool for tool in tools}

    assert by_name["finance_get_upcoming"]["inputSchema"] == {
        "type": "object",
        "additionalProperties": False,
    }
    listed = by_name["finance_list_subscriptions"]
    assert listed["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
    }
    assert listed["inputSchema"]["additionalProperties"] is False
    assert listed["inputSchema"]["properties"]["status"]["enum"] == [
        "active", "cancelled",
    ]
    assert by_name["finance_get_upcoming"]["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
    }

    expected_required = {
        "finance_create_subscription": [
            "idempotency_key", "title", "amount", "period", "next_charge",
        ],
        "finance_update_subscription": [
            "idempotency_key", "id", "changes",
        ],
        "finance_cancel_subscription": ["idempotency_key", "id"],
        "finance_charge_subscription": [
            "idempotency_key", "id", "confirmed", "expected_next_charge",
        ],
    }
    for name in WRITE_NAMES[16:20]:
        tool = by_name[name]
        assert tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        }
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False
        assert schema["required"] == expected_required[name]

    create = by_name["finance_create_subscription"]
    assert create["inputSchema"]["properties"]["period"]["enum"] == [
        "monthly", "yearly",
    ]
    assert create["inputSchema"]["properties"]["amount"]["type"] == "string"
    assert "does not change the cash balance" in create["description"]
    assert "without writing anything" in create["description"]

    update = by_name["finance_update_subscription"]
    changes = update["inputSchema"]["properties"]["changes"]
    assert changes["additionalProperties"] is False
    assert changes["minProperties"] == 1
    assert set(changes["properties"]) == set(SUBSCRIPTION_FIELDS)
    assert (
        update["inputSchema"]["properties"]["expected"]["additionalProperties"]
        is False
    )
    assert "conflict" in update["description"]

    cancel = by_name["finance_cancel_subscription"]
    assert "already_cancelled" in cancel["description"]
    assert "not_found" in cancel["description"]

    charge = by_name["finance_charge_subscription"]
    properties = charge["inputSchema"]["properties"]
    assert properties["confirmed"]["type"] == "boolean"
    assert properties["expected_next_charge"]["format"] == "date"
    assert "subscription category" in charge["description"]
    assert "confirmed false" in charge["description"]
    assert "without a second charge" in charge["description"]


async def test_subscription_reads_match_api_routes(
    sqlite_database, read_enabled, today
):
    due = await _seed_subscription(next_charge=TODAY)
    await _seed_subscription(
        title="Видео",
        amount="500.00",
        next_charge=date(2026, 9, 25),
        comment=None,
    )
    await _seed_subscription(
        title="Годовая",
        amount="1200.00",
        period="yearly",
        next_charge=date(2026, 10, 15),
    )
    cancelled = await _seed_subscription(
        title="Архивная",
        amount="100.00",
        next_charge=date(2026, 9, 22),
    )
    await queries.cancel_subscription(cancelled["id"])
    await queries.insert_operation(
        date(2026, 9, 21), "расход", Decimal("1000.00"), "Еда дома", None,
        None, "test", False, None,
    )

    async with _client() as client:
        route = await client.get("/api/subscriptions")
        assert route.status == 200
        active_payload = await route.json()
        assert await _ok(client, "finance_list_subscriptions") == active_payload
        assert await _ok(
            client, "finance_list_subscriptions", {"status": "active"}
        ) == active_payload
        assert active_payload["monthly_cost"] == "1499.00"
        assert active_payload["yearly_cost"] == "17988.00"
        assert active_payload["month_expenses"] == "1000.00"
        assert active_payload["share_percent"] == "149.9"
        by_id = {item["id"]: item for item in active_payload["items"]}
        assert by_id[due["id"]]["due"] is True
        assert active_payload["upcoming"]

        cancelled_route = await client.get(
            "/api/subscriptions", params={"status": "cancelled"}
        )
        assert cancelled_route.status == 200
        cancelled_payload = await cancelled_route.json()
        assert await _ok(
            client, "finance_list_subscriptions", {"status": "cancelled"}
        ) == cancelled_payload
        assert cancelled_payload["monthly_cost"] is None
        assert cancelled_payload["upcoming"] == []
        assert [item["id"] for item in cancelled_payload["items"]] == [
            cancelled["id"],
        ]
        assert cancelled_payload["items"][0]["due"] is False

        for arguments in (
            {"status": "weekly"},
            {"status": ""},
            {"status": 1},
            {"status": "active", "user_id": 1},
        ):
            _assert_error(
                await _call(
                    client, "finance_list_subscriptions", arguments
                ),
                "invalid_tool_request",
            )
        _assert_error(
            await _call(client, "finance_get_upcoming", {"user_id": 1}),
            "invalid_tool_request",
        )


async def test_upcoming_reads_match_route_and_isolate_source_errors(
    sqlite_database, read_enabled, today, monkeypatch
):
    await _seed_subscription(next_charge=date(2026, 9, 23))
    await queries.insert_debt(
        creditor="Банк",
        principal=Decimal("10000.00"),
        rate=None,
        min_payment=Decimal("500.00"),
        next_payment_amount=Decimal("750.00"),
        next_payment_date=date(2026, 9, 24),
        priority=None,
        due_date=None,
    )
    await queries.insert_debt(
        creditor="Другой банк",
        principal=Decimal("2000.00"),
        rate=None,
        min_payment=None,
        next_payment_amount=None,
        next_payment_date=date(2026, 10, 5),
        priority=None,
        due_date=None,
    )
    async with _client() as client:
        route = await client.get("/api/upcoming")
        assert route.status == 200
        payload = await route.json()
        result = await _ok(client, "finance_get_upcoming")
        assert result == payload
        assert result["date_from"] == "2026-09-21"
        assert result["date_to"] == "2026-09-27"
        assert {item["kind"] for item in result["items"]} == {
            "subscription", "debt",
        }
        assert result["errors"] == []

        async def broken(_status="active"):
            raise RuntimeError("db down")

        monkeypatch.setattr(queries, "list_subscriptions", broken)
        broken_route = await client.get("/api/upcoming")
        assert broken_route.status == 200
        broken_payload = await broken_route.json()
        broken_mcp = await _ok(client, "finance_get_upcoming")
        assert broken_mcp == broken_payload
        assert broken_mcp["errors"] == ["subscriptions"]
        assert [item["kind"] for item in broken_mcp["items"]] == ["debt"]


async def test_create_subscription_dry_run_route_replay_conflict_and_validation(
    sqlite_database, write_enabled, today
):
    payload = {
        "title": "Секретный сервис",
        "amount": "899.00",
        "period": "monthly",
        "next_charge": TODAY.isoformat(),
        "category": "Подписки",
        "comment": "семейный план",
    }
    dry_key = "s13-create-dry1"
    key = "s13-create-key1"
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": dry_key, "dry_run": True},
        )
        assert preview == {
            "dry_run": True,
            "created": False,
            "subscription": {
                "title": "Секретный сервис",
                "amount": "899.00",
                "period": "monthly",
                "next_charge": TODAY.isoformat(),
                "category": "Подписки",
                "comment": "семейный план",
                "status": "active",
            },
        }
        assert await queries.list_subscriptions() == []
        assert await _idempotency_keys() == []
        assert await queries.list_operations() == []

        route = await client.post("/api/subscriptions", json=payload)
        assert route.status == 201
        tma_created = await route.json()

        created = await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": key},
        )
        assert created["created"] is True
        assert created["replayed"] is False
        subscription = created["subscription"]
        assert {
            field: subscription[field] for field in SUBSCRIPTION_FIELDS
        } == {
            field: tma_created[field] for field in SUBSCRIPTION_FIELDS
        }
        assert subscription["id"] != tma_created["id"]
        assert subscription["status"] == "active"
        assert await _idempotency_keys() == [
            f"mcp:finance_create_subscription:{key}"
        ]
        assert await queries.list_operations() == []
        rows = await queries.list_subscriptions()
        assert [row["id"] for row in rows] == [
            tma_created["id"], subscription["id"],
        ]

        replayed = await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": key},
        )
        assert replayed["replayed"] is True
        assert replayed["subscription"] == subscription
        assert len(await queries.list_subscriptions()) == 2

        conflict = await _call(
            client,
            "finance_create_subscription",
            {**payload, "amount": "999.00", "idempotency_key": key},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.list_subscriptions()) == 2

        bad_cases = [
            ({**payload, "period": "weekly"}, "monthly или yearly"),
            (
                {k: v for k, v in payload.items() if k != "next_charge"},
                "next_charge",
            ),
            ({**payload, "amount": 899}, "amount must be a string"),
            (
                {k: v for k, v in payload.items() if k != "title"},
                "title",
            ),
            ({**payload, "user_id": 1}, "unexpected argument"),
            ({**payload, "dry_run": "yes"}, "dry_run must be a boolean"),
            ({**payload, "idempotency_key": "short"}, "idempotency_key"),
        ]
        for bad, detail_part in bad_cases:
            arguments = dict(bad)
            if "idempotency_key" not in arguments:
                arguments["idempotency_key"] = "s13-create-bad1"
            result = await _call(
                client, "finance_create_subscription", arguments
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        assert len(await queries.list_subscriptions()) == 2
        assert await _idempotency_keys() == [
            f"mcp:finance_create_subscription:{key}"
        ]

        retry_key = "s13-create-retry1"
        _assert_error(
            await _call(
                client,
                "finance_create_subscription",
                {
                    **payload,
                    "period": "weekly",
                    "idempotency_key": retry_key,
                },
            ),
            "invalid_tool_request",
        )
        assert await _idempotency_keys() == [
            f"mcp:finance_create_subscription:{key}"
        ]
        created_retry = await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": retry_key},
        )
        assert created_retry["created"] is True
        assert await _idempotency_keys() == [
            f"mcp:finance_create_subscription:{key}",
            f"mcp:finance_create_subscription:{retry_key}",
        ]


async def test_update_subscription_matches_route_resumes_and_checks_expected(
    sqlite_database, write_enabled, today
):
    first = await _seed_subscription()
    second = await _seed_subscription()
    changes = {
        "title": "Новое имя",
        "amount": "1200.00",
        "period": "yearly",
        "next_charge": "2026-10-05",
        "category": "Подписки",
        "comment": "план",
    }
    async with _client() as client:
        route = await client.patch(
            f"/api/subscriptions/{first['id']}", json=changes
        )
        assert route.status == 200
        tma_payload = await route.json()
        updated = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-update-key1",
                "id": second["id"],
                "changes": changes,
            },
        )
        assert updated["updated"] is True
        assert await _subscription_fields(
            updated["subscription"]
        ) == await _subscription_fields(tma_payload)
        assert await queries.list_operations() == []

        current = await queries.get_subscription(first["id"])
        preview = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-update-dry1",
                "id": first["id"],
                "changes": {"title": "Черновик", "amount": "1300.00"},
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["updated"] is False
        assert preview["before"]["title"] == current["title"]
        assert preview["before"]["amount"] == "1200.00"
        assert preview["after"]["title"] == "Черновик"
        assert preview["after"]["amount"] == "1300.00"
        assert (await queries.get_subscription(first["id"]))["title"] == (
            current["title"]
        )
        assert await _idempotency_keys() == [
            "mcp:finance_update_subscription:s13-update-key1"
        ]

        conflict = await _call(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-update-exp1",
                "id": second["id"],
                "changes": {"comment": "другое"},
                "expected": {"title": "Не то"},
            },
        )
        _assert_error(conflict, "conflict")
        assert (
            await queries.get_subscription(second["id"])
        )["comment"] == "план"
        assert await _idempotency_keys() == [
            "mcp:finance_update_subscription:s13-update-key1"
        ]

        expected_ok = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-update-exp2",
                "id": second["id"],
                "changes": {"comment": "обновлено"},
                "expected": {
                    "title": "Новое имя",
                    "amount": "1200.00",
                    "period": "yearly",
                    "next_charge": "2026-10-05",
                    "category": "Подписки",
                    "comment": "план",
                    "status": "active",
                },
            },
        )
        assert expected_ok["subscription"]["comment"] == "обновлено"

        invalid_expected = [
            ({"unknown": "x"}, "неизвестные поля expected"),
            ({"amount": 1200}, "amount must be a string"),
            ({"period": "weekly"}, "period"),
            ({"status": "paused"}, "статус"),
            ({"title": 1}, "строкой"),
            ("bad", "expected must be an object"),
        ]
        for expected, detail_part in invalid_expected:
            result = await _call(
                client,
                "finance_update_subscription",
                {
                    "idempotency_key": "s13-update-bad1",
                    "id": second["id"],
                    "changes": {"comment": "x"},
                    "expected": expected,
                },
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]

        route_cancelled = await _seed_subscription(
            title="Старая",
            next_charge=date(2026, 8, 31),
        )
        mcp_cancelled = await _seed_subscription(
            title="Старая",
            next_charge=date(2026, 8, 31),
        )
        await queries.cancel_subscription(route_cancelled["id"])
        await queries.cancel_subscription(mcp_cancelled["id"])

        resumed_dry = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-resume-dry1",
                "id": mcp_cancelled["id"],
                "changes": {"status": "active"},
                "dry_run": True,
            },
        )
        assert resumed_dry["before"]["status"] == "cancelled"
        assert resumed_dry["after"]["status"] == "active"
        assert resumed_dry["after"]["next_charge"] == "2026-09-30"
        assert (
            await queries.get_subscription(mcp_cancelled["id"])
        )["status"] == "cancelled"

        route_resumed = await client.patch(
            f"/api/subscriptions/{route_cancelled['id']}",
            json={"status": "active"},
        )
        assert route_resumed.status == 200
        tma_resumed = await route_resumed.json()
        mcp_resumed = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-resume-key1",
                "id": mcp_cancelled["id"],
                "changes": {"status": "active"},
            },
        )
        assert await _subscription_fields(
            mcp_resumed["subscription"]
        ) == await _subscription_fields(tma_resumed)
        assert mcp_resumed["subscription"]["next_charge"] == "2026-09-30"
        assert (
            await queries.get_subscription(mcp_cancelled["id"])
        )["billing_day"] == 31

        explicit = await _seed_subscription(
            title="Явная", next_charge=date(2026, 8, 15)
        )
        await queries.cancel_subscription(explicit["id"])
        explicit_resumed = await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": "s13-resume-key2",
                "id": explicit["id"],
                "changes": {
                    "status": "active",
                    "next_charge": "2026-09-01",
                },
            },
        )
        assert (
            explicit_resumed["subscription"]["next_charge"] == "2026-10-15"
        )

        for arguments, detail_part, code in (
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": second["id"],
                    "changes": "bad",
                },
                "object",
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": second["id"],
                    "changes": {},
                },
                "нет полей",
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": second["id"],
                    "changes": {"amount": 100},
                },
                "amount must be a string",
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": second["id"],
                    "changes": {"status": "paused"},
                },
                "статус",
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": 9999,
                    "changes": {"title": "x"},
                },
                None,
                "not_found",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": 10**30,
                    "changes": {"title": "x"},
                },
                None,
                "not_found",
            ),
            (
                {
                    "idempotency_key": "s13-update-bad2",
                    "id": 0,
                    "changes": {"title": "x"},
                },
                "positive integer",
                "invalid_tool_request",
            ),
        ):
            result = await _call(
                client, "finance_update_subscription", arguments
            )
            _assert_error(result, code)
            if detail_part is not None:
                assert detail_part in result["structuredContent"]["detail"]
        assert await queries.list_operations() == []


async def test_cancel_subscription_dry_run_replay_and_already_cancelled(
    sqlite_database, write_enabled, today
):
    subscription = await _seed_subscription()
    async with _client() as client:
        preview = await _ok(
            client,
            "finance_cancel_subscription",
            {
                "idempotency_key": "s13-cancel-dry1",
                "id": subscription["id"],
                "dry_run": True,
            },
        )
        assert preview["dry_run"] is True
        assert preview["cancelled"] is False
        assert preview["already_cancelled"] is False
        assert preview["before"]["status"] == "active"
        assert preview["after"]["status"] == "cancelled"
        assert (
            await queries.get_subscription(subscription["id"])
        )["status"] == "active"
        assert await _idempotency_keys() == []

        key = "s13-cancel-key1"
        cancelled = await _ok(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": key, "id": subscription["id"]},
        )
        assert cancelled["cancelled"] is True
        assert cancelled["already_cancelled"] is False
        assert cancelled["subscription"]["status"] == "cancelled"
        assert (
            await queries.get_subscription(subscription["id"])
        )["status"] == "cancelled"
        assert await _idempotency_keys() == [
            f"mcp:finance_cancel_subscription:{key}"
        ]

        replayed = await _ok(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": key, "id": subscription["id"]},
        )
        assert replayed["replayed"] is True
        assert replayed["already_cancelled"] is False

        second = await _ok(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": "s13-cancel-key2", "id": subscription["id"]},
        )
        assert second["cancelled"] is True
        assert second["already_cancelled"] is True
        assert second["subscription"]["status"] == "cancelled"
        assert await _idempotency_keys() == [
            f"mcp:finance_cancel_subscription:{key}",
            "mcp:finance_cancel_subscription:s13-cancel-key2",
        ]

        missing = await _call(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": "s13-cancel-miss1", "id": 9999},
        )
        _assert_error(missing, "not_found")
        huge = await _call(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": "s13-cancel-miss2", "id": 10**30},
        )
        _assert_error(huge, "not_found")
        for arguments, code in (
            (
                {"idempotency_key": "s13-cancel-bad1", "id": 0},
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-cancel-bad1",
                    "id": subscription["id"],
                    "user_id": 1,
                },
                "invalid_tool_request",
            ),
            (
                {
                    "idempotency_key": "s13-cancel-bad1",
                    "id": subscription["id"],
                    "dry_run": "yes",
                },
                "invalid_tool_request",
            ),
        ):
            _assert_error(
                await _call(
                    client, "finance_cancel_subscription", arguments
                ),
                code,
            )
    assert await queries.list_operations() == []


async def test_charge_subscription_matches_route_and_moves_money(
    sqlite_database, write_enabled, today
):
    await _set_anchor("10000.00")
    tma_sub = await _seed_subscription(category="Жильё")
    mcp_sub = await _seed_subscription(category="Жильё")
    async with _client() as client:
        before = await (await client.get("/api/balance")).json()
        assert before["amount"] == "10000.00"

        route = await client.post(
            f"/api/subscriptions/{tma_sub['id']}/charge",
            json={"confirmed": True, "expected_next_charge": TODAY.isoformat()},
        )
        assert route.status == 200
        tma_payload = await route.json()
        mcp_payload = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-key1",
                "id": mcp_sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert mcp_payload["charged"] is True
        assert mcp_payload["operation_created"] is True
        assert mcp_payload["operation_date"] == TODAY.isoformat()
        assert mcp_payload["subscription"]["next_charge"] == "2026-10-21"
        assert mcp_payload["subscription"]["due"] is False
        assert mcp_payload["operation_id"] == tma_payload["operation_id"] + 1

        tma_operation = await queries.get_operation(tma_payload["operation_id"])
        mcp_operation = await queries.get_operation(mcp_payload["operation_id"])
        assert mcp_operation["amount"] == Decimal("899.00")
        assert mcp_operation["category"] == "Жильё"
        assert mcp_operation["comment"] == "Музыка"
        assert mcp_operation["type"] == "расход"
        assert mcp_operation["source"] == "бот-подписка"
        assert mcp_operation["needs_review"] is False
        assert mcp_operation["account"] is None
        assert mcp_operation["transfer_direction"] is None
        assert mcp_operation["op_date"] == TODAY
        ignore = {"id", "created_at", "subscription_id"}
        assert {
            key: value for key, value in mcp_operation.items()
            if key not in ignore
        } == {
            key: value for key, value in tma_operation.items()
            if key not in ignore
        }
        assert mcp_operation["subscription_id"] == mcp_sub["id"]
        assert (await queries.get_subscription(
            mcp_sub["id"]
        ))["next_charge"] == date(2026, 10, 21)
        assert (await queries.get_subscription(
            tma_sub["id"]
        ))["next_charge"] == date(2026, 10, 21)

        after = await (await client.get("/api/balance")).json()
        assert after["amount"] == "8202.00"
        assert await _idempotency_keys() == [
            "mcp:finance_charge_subscription:s13-charge-key1"
        ]


async def test_rent_forecast_concurrent_charge_and_skip(sqlite_database, today, monkeypatch):
    await _set_anchor("30000.00")
    rent = await _seed_subscription(title="Аренда", amount="8000.00", category="Жильё")
    path = f"/api/subscriptions/{rent['id']}/charge"
    body = {"confirmed": True, "expected_next_charge": today.isoformat()}
    async with _client() as first, _client() as second:
        monkeypatch.setattr(upcoming_routes, "effective_today", lambda: date(2026, 9, 20))
        forecast = await (await first.get("/api/upcoming")).json()
        assert [(i["name"], i["amount"], i["date"]) for i in forecast["items"]] == [
            ("Аренда", "8000.00", today.isoformat())
        ]
        assert (await (await first.get("/api/balance")).json())["amount"] == "30000.00"
        responses = await asyncio.gather(first.post(path, json=body), second.post(path, json=body))
        assert sorted(r.status for r in responses) == [200, 409]
        saved = await next(r for r in responses if r.status == 200).json()
        assert (await queries.get_operation(saved["operation_id"]))["category"] == "Жильё"
        assert (await (await first.get("/api/balance")).json())["amount"] == "22000.00"
        skipped = await first.post(path, json={
            "confirmed": False, "expected_next_charge": "2026-10-21",
        })
        assert skipped.status == 200
        assert (await queries.get_subscription(rent["id"]))["next_charge"] == date(2026, 11, 21)
        assert (await (await first.get("/api/balance")).json())["amount"] == "22000.00"


async def test_upcoming_three_confirmations_keep_two_overdue_separate_and_today_once(
    sqlite_database, today
):
    overdue_1 = await _seed_subscription(title="Свет", next_charge=TODAY.replace(day=19))
    overdue_2 = await _seed_subscription(title="Вода", next_charge=TODAY.replace(day=20))
    due_today = await _seed_subscription(title="Аренда", next_charge=TODAY)
    async with _client() as client:
        context = await (await client.get(
            "/api/upcoming?include_context=1"
        )).json()
        assert [item["id"] for item in context["overdue"]] == [
            overdue_1["id"], overdue_2["id"],
        ]
        assert [item["id"] for item in context["items"]] == [due_today["id"]]
        assert [item["id"] for item in context["next_30_days"]] == [due_today["id"]]

        operations = []
        for subscription in (overdue_1, overdue_2, due_today):
            response = await client.post(
                f"/api/subscriptions/{subscription['id']}/charge",
                json={
                    "confirmed": True,
                    "expected_next_charge": subscription["next_charge"].isoformat(),
                },
            )
            assert response.status == 200
            operations.append((await response.json())["operation_id"])

        stale = await client.post(
            f"/api/subscriptions/{due_today['id']}/charge",
            json={"confirmed": True, "expected_next_charge": TODAY.isoformat()},
        )
        assert stale.status == 409
        all_operations = await queries.list_operations()
        created = [row for row in all_operations if row["id"] in operations]
        assert len(created) == 3
        assert sum(row["op_date"] == TODAY for row in created) == 1


async def test_charge_rejects_stale_schedule_in_api_and_mcp(
    sqlite_database, write_enabled, today
):
    subscription = await _seed_subscription(category="Жильё")
    async with _client() as client:
        skipped = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s15-stale-skip01",
                "id": subscription["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert skipped["subscription"]["next_charge"] == "2026-10-21"

        stale_api = await client.post(
            f"/api/subscriptions/{subscription['id']}/charge",
            json={"confirmed": True, "expected_next_charge": TODAY.isoformat()},
        )
        assert stale_api.status == 409
        assert (await stale_api.json())["error"] == "платёж уже изменился; обновите список"

        stale_mcp = await _call(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s15-stale-confirm",
                "id": subscription["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        _assert_error(stale_mcp, "conflict")
        assert (await queries.get_subscription(subscription["id"]))["next_charge"] == date(2026, 10, 21)
        assert await queries.list_operations() == []


async def test_charge_subscription_replay_conflict_skip_and_dry_run(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    bot = FakeBot()
    subscription = await _seed_subscription(
        title="Видео", amount="500.00"
    )
    async with _client(bot=bot) as client:
        preview = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-dry1",
                "id": subscription["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
                "dry_run": True,
            },
        )
        assert set(preview) == {
            "dry_run", "charged", "confirmed", "before", "after",
            "operation_id", "operation_created", "operation",
        }
        assert preview["dry_run"] is True
        assert preview["charged"] is False
        assert preview["confirmed"] is True
        assert preview["operation_id"] is None
        assert preview["operation_created"] is True
        for side, next_charge in (
            ("before", TODAY.isoformat()),
            ("after", "2026-10-21"),
        ):
            assert {
                key: value for key, value in preview[side].items()
                if key != "created_at"
            } == {
                "id": subscription["id"],
                "title": "Видео",
                "amount": "500.00",
                "period": "monthly",
                "next_charge": next_charge,
                "category": "Подписки",
                "comment": "семейный план",
                "status": "active",
                "due": False,
            }
        assert preview["operation"] == {
            "op_date": TODAY.isoformat(),
            "type": "расход",
            "amount": "500.00",
            "category": "Подписки",
            "comment": "Видео",
            "account": None,
            "transfer_direction": None,
            "source": "бот-подписка",
            "needs_review": False,
            "subscription_id": subscription["id"],
        }
        assert await _idempotency_keys() == []
        assert await queries.list_operations() == []
        assert (
            await queries.get_subscription(subscription["id"])
        )["next_charge"] == TODAY

        skipped_preview = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-dry2",
                "id": subscription["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
                "dry_run": True,
            },
        )
        assert skipped_preview["confirmed"] is False
        assert skipped_preview["operation_created"] is False
        assert skipped_preview["operation"] is None
        assert skipped_preview["operation_id"] is None
        assert skipped_preview["after"]["next_charge"] == "2026-10-21"
        assert await _idempotency_keys() == []
        assert await queries.list_operations() == []

        key = "s13-charge-key1"
        arguments = {
            "idempotency_key": key,
            "id": subscription["id"],
            "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
        }
        charged = await _ok(
            client, "finance_charge_subscription", arguments
        )
        assert charged["charged"] is True
        assert charged["operation_created"] is True
        assert charged["operation_date"] == TODAY.isoformat()
        operation_id = charged["operation_id"]
        assert calls == [(bot, TODAY)]
        assert len(await queries.list_operations()) == 1
        assert (
            await queries.get_subscription(subscription["id"])
        )["next_charge"] == date(2026, 10, 21)

        replayed = await _ok(
            client, "finance_charge_subscription", arguments
        )
        assert replayed["replayed"] is True
        assert replayed["operation_id"] == operation_id
        assert replayed["operation_created"] is True
        assert replayed["subscription"]["next_charge"] == "2026-10-21"
        assert calls == [(bot, TODAY)]
        assert len(await queries.list_operations()) == 1

        conflict = await _call(
            client,
            "finance_charge_subscription",
            {**arguments, "confirmed": False},
        )
        _assert_error(conflict, "idempotency_conflict")
        assert len(await queries.list_operations()) == 1
        assert (
            await queries.get_subscription(subscription["id"])
        )["next_charge"] == date(2026, 10, 21)
        assert calls == [(bot, TODAY)]

        duplicate_sub = await _seed_subscription(
            title="Дубль", amount="300.00"
        )
        existing_id = await queries.insert_operation(
            TODAY, "расход", Decimal("300.00"), "Подписки", "Дубль", None,
            "бот-подписка", False, None, subscription_id=duplicate_sub["id"],
        )
        duplicate = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-dup1",
                "id": duplicate_sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert duplicate["charged"] is True
        assert duplicate["operation_id"] == existing_id
        assert duplicate["operation_created"] is False
        assert duplicate["operation_date"] is None
        assert duplicate["subscription"]["next_charge"] == "2026-10-21"
        assert len(await queries.list_operations()) == 2
        assert calls == [(bot, TODAY)]

        skip_sub = await _seed_subscription(title="Пропуск", amount="100.00")
        skipped = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-skip1",
                "id": skip_sub["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert skipped["charged"] is True
        assert skipped["operation_id"] is None
        assert skipped["operation_created"] is False
        assert skipped["operation_date"] is None
        assert skipped["subscription"]["next_charge"] == "2026-10-21"
        assert len(await queries.list_operations()) == 2
        assert calls == [(bot, TODAY)]
        skipped_replay = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-skip1",
                "id": skip_sub["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert skipped_replay["replayed"] is True
        assert (
            await queries.get_subscription(skip_sub["id"])
        )["next_charge"] == date(2026, 10, 21)

        await queries.cancel_subscription(skip_sub["id"])
        cancelled = await _call(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-cancel1",
                "id": skip_sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        _assert_error(cancelled, "not_found")
        missing = await _call(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-charge-miss1",
                "id": 9999,
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        _assert_error(missing, "not_found")

        bad_cases = [
            ({"id": subscription["id"]}, "confirmed должен"),
            ({"id": subscription["id"], "confirmed": "yes"}, "confirmed должен"),
            ({"id": subscription["id"], "confirmed": 1}, "confirmed должен"),
            (
                {
                    "id": subscription["id"],
                    "confirmed": True,
                    "expected_next_charge": "2026-13-01",
                },
                "YYYY-MM-DD",
            ),
            (
                {
                    "id": subscription["id"],
                    "confirmed": True,
                    "expected_next_charge": 20260921,
                },
                "YYYY-MM-DD",
            ),
            (
                {
                    "id": subscription["id"],
                    "confirmed": True,
                    "dry_run": "yes",
                },
                "dry_run must be a boolean",
            ),
            (
                {
                    "id": subscription["id"],
                    "confirmed": True,
                    "user_id": 1,
                },
                "unexpected argument",
            ),
            ({"id": 0, "confirmed": True}, "positive integer"),
        ]
        for extra, detail_part in bad_cases:
            result = await _call(
                client,
                "finance_charge_subscription",
                {"idempotency_key": "s13-charge-bad1", **extra},
            )
            _assert_error(result, "invalid_tool_request")
            assert detail_part in result["structuredContent"]["detail"]
        assert len(await queries.list_operations()) == 2
        assert "mcp:finance_charge_subscription:s13-charge-bad1" not in (
            await _idempotency_keys()
        )
        assert calls == [(bot, TODAY)]

        retry_sub = await _seed_subscription(title="Повтор", amount="10.00")
        retry_key = "s13-charge-retry1"
        _assert_error(
            await _call(
                client,
                "finance_charge_subscription",
                {
                    "idempotency_key": retry_key,
                    "id": retry_sub["id"],
                    "confirmed": True,
                    "expected_next_charge": "bad",
                },
            ),
            "invalid_tool_request",
        )
        retried = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": retry_key,
                "id": retry_sub["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert retried["charged"] is True
        assert retried["subscription"]["next_charge"] == "2026-10-21"
        assert "mcp:finance_charge_subscription:s13-charge-retry1" in (
            await _idempotency_keys()
        )


async def test_charge_subscription_notify_only_for_new_operation(
    sqlite_database, write_enabled, today, monkeypatch
):
    calls = []

    async def fake_notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", fake_notify)
    bot = FakeBot()
    sub = await _seed_subscription()
    async with _client(bot=bot) as client:
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-notify-dry1",
                "id": sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
                "dry_run": True,
            },
        )
        assert calls == []
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-notify-key1",
                "id": sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert calls == [(bot, TODAY)]
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-notify-key1",
                "id": sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert calls == [(bot, TODAY)]

        skip = await _seed_subscription(title="Пропуск", amount="50.00")
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-notify-skip1",
                "id": skip["id"],
                "confirmed": False,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert calls == [(bot, TODAY)]

        duplicate = await _seed_subscription(title="Дубль", amount="30.00")
        await queries.insert_operation(
            TODAY, "расход", Decimal("30.00"), "Подписки", "Дубль", None,
            "бот-подписка", False, None, subscription_id=duplicate["id"],
        )
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": "s13-notify-dup1",
                "id": duplicate["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        assert calls == [(bot, TODAY)]


async def test_subscription_write_audit_lines(
    sqlite_database, write_enabled, today, caplog, monkeypatch
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    create_key = "s13-audit-create1"
    update_key = "s13-audit-update1"
    cancel_key = "s13-audit-cancel1"
    charge_key = "s13-audit-charge1"
    bad_key = "s13-audit-bad0001"
    error_key = "s13-audit-error01"
    payload = {
        "title": "Секретный сервис",
        "amount": "1234.56",
        "period": "monthly",
        "next_charge": TODAY.isoformat(),
        "category": "Подписки",
        "comment": "секретный комментарий",
    }
    async with _client() as client:
        await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": create_key, "dry_run": True},
        )
        created = await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": create_key},
        )
        sub_id = created["subscription"]["id"]
        await _ok(
            client,
            "finance_create_subscription",
            {**payload, "idempotency_key": create_key},
        )
        await _ok(
            client,
            "finance_update_subscription",
            {
                "idempotency_key": update_key,
                "id": sub_id,
                "changes": {"title": "Другое имя"},
            },
        )
        await _ok(
            client,
            "finance_cancel_subscription",
            {"idempotency_key": cancel_key, "id": sub_id},
        )
        charge_sub = await _seed_subscription(title="Секрет списания")
        charged = await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": charge_key,
                "id": charge_sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        await _ok(
            client,
            "finance_charge_subscription",
            {
                "idempotency_key": charge_key,
                "id": charge_sub["id"],
                "confirmed": True,
                "expected_next_charge": TODAY.isoformat(),
            },
        )
        _assert_error(
            await _call(
                client,
                "finance_charge_subscription",
                {
                    "idempotency_key": bad_key,
                    "id": charge_sub["id"],
                    "confirmed": "yes",
                "expected_next_charge": TODAY.isoformat(),
                },
            ),
            "invalid_tool_request",
        )

        async def boom(*_args, **_kwargs):
            raise RuntimeError("секретная ошибка")

        monkeypatch.setattr(mcp_subscriptions, "cancel", boom)
        _assert_error(
            await _call(
                client,
                "finance_cancel_subscription",
                {"idempotency_key": error_key, "id": charge_sub["id"]},
            ),
            "internal_error",
        )

    lines = _audit_lines(caplog)
    assert lines == [
        (
            f"mcp_write tool=finance_create_subscription outcome=ok code=- "
            f"operation_id=- key_hash={_key_hash(create_key)}"
        ),
        (
            f"mcp_write tool=finance_create_subscription outcome=ok code=- "
            f"operation_id=- key_hash={_key_hash(create_key)}"
        ),
        (
            f"mcp_write tool=finance_create_subscription outcome=replayed "
            f"code=- operation_id=- key_hash={_key_hash(create_key)}"
        ),
        (
            f"mcp_write tool=finance_update_subscription outcome=ok code=- "
            f"operation_id=- key_hash={_key_hash(update_key)}"
        ),
        (
            f"mcp_write tool=finance_cancel_subscription outcome=ok code=- "
            f"operation_id=- key_hash={_key_hash(cancel_key)}"
        ),
        (
            f"mcp_write tool=finance_charge_subscription outcome=ok code=- "
            f"operation_id={charged['operation_id']} "
            f"key_hash={_key_hash(charge_key)}"
        ),
        (
            f"mcp_write tool=finance_charge_subscription outcome=replayed "
            f"code=- operation_id={charged['operation_id']} "
            f"key_hash={_key_hash(charge_key)}"
        ),
        (
            "mcp_write tool=finance_charge_subscription outcome=rejected "
            "code=invalid_tool_request operation_id=- "
            f"key_hash={_key_hash(bad_key)}"
        ),
        (
            "mcp_write tool=finance_cancel_subscription outcome=error "
            f"code=internal_error operation_id=- key_hash={_key_hash(error_key)}"
        ),
    ]
    text = "\n".join(lines)
    for secret in (
        TOKEN, create_key, update_key, cancel_key, charge_key, bad_key,
        error_key, "Секретный сервис", "1234.56", "секретный комментарий",
        "секретная ошибка",
    ):
        assert secret not in text


async def test_subscription_write_disabled_hides_and_rejects(
    sqlite_database, read_enabled, today, caplog
):
    caplog.set_level(logging.INFO, logger="finance_bot.api.mcp")
    sub = await _seed_subscription()
    keys = {
        "finance_create_subscription": "s13-off-create1",
        "finance_update_subscription": "s13-off-update1",
        "finance_cancel_subscription": "s13-off-cancel1",
        "finance_charge_subscription": "s13-off-charge1",
    }
    calls = {
        "finance_create_subscription": {
            "idempotency_key": keys["finance_create_subscription"],
            "title": "Музыка",
            "amount": "100.00",
            "period": "monthly",
            "next_charge": TODAY.isoformat(),
        },
        "finance_update_subscription": {
            "idempotency_key": keys["finance_update_subscription"],
            "id": sub["id"],
            "changes": {"title": "Новое"},
        },
        "finance_cancel_subscription": {
            "idempotency_key": keys["finance_cancel_subscription"],
            "id": sub["id"],
        },
        "finance_charge_subscription": {
            "idempotency_key": keys["finance_charge_subscription"],
            "id": sub["id"],
            "confirmed": True,
                    "expected_next_charge": TODAY.isoformat(),
        },
    }
    async with _client() as client:
        tools = await _tools_list(client)
        assert [tool["name"] for tool in tools] == READ_NAMES
        for name, arguments in calls.items():
            _assert_error(
                await _call(client, name, arguments), "write_disabled"
            )
    assert len(await queries.list_subscriptions()) == 1
    assert (await queries.get_subscription(
        sub["id"]
    ))["status"] == "active"
    assert await queries.list_operations() == []
    assert await _idempotency_keys() == []
    lines = _audit_lines(caplog)
    assert len(lines) == 4
    for name, key in keys.items():
        assert (
            f"mcp_write tool={name} outcome=rejected code=write_disabled "
            f"operation_id=- key_hash={_key_hash(key)}"
        ) in lines


async def test_mcp_subscriptions_service_guards(
    sqlite_database, monkeypatch
):
    assert mcp_subscriptions.effective_today() == (
        mcp_operations.effective_today()
    )
    assert await mcp_subscriptions.list_subscriptions("cancelled") == {
        "items": [],
        "monthly_cost": None,
        "yearly_cost": None,
        "month_expenses": None,
        "share_percent": None,
        "upcoming": [],
    }
    upcoming = await mcp_subscriptions.get_upcoming()
    assert upcoming["date_from"] == mcp_operations.effective_today().isoformat()
    assert upcoming["items"] == []

    non_object = await mcp_subscriptions._create("x", dry_run=True)
    assert non_object["error"] == "invalid_tool_request"
    assert "JSON-объект" in non_object["detail"]
    numeric = await mcp_subscriptions._create(
        {
            "title": "Музыка",
            "amount": 100,
            "period": "monthly",
            "next_charge": TODAY.isoformat(),
        },
        dry_run=True,
    )
    assert numeric["error"] == "invalid_tool_request"
    assert "amount must be a string" in numeric["detail"]

    sub = await _seed_subscription()
    sub_id = sub["id"]
    for changes, expected, detail in (
        ("bad", None, "object"),
        ({"amount": 1}, None, "amount must be a string"),
        ({"title": "x"}, "bad", "expected должен быть объектом"),
        ({"title": "x"}, {"unknown": 1}, "неизвестные поля expected"),
        ({"title": "x"}, {"amount": 1}, "amount must be a string"),
        ({"title": "x"}, {"next_charge": "bad"}, "YYYY-MM-DD"),
        ({"title": "x"}, {"period": "weekly"}, "period"),
        ({"title": "x"}, {"status": "bad"}, "статус"),
        ({"title": "x"}, {"title": 1}, "строкой"),
    ):
        result = await mcp_subscriptions._update(
            sub_id, changes, expected=expected, dry_run=True
        )
        assert result["error"] == "invalid_tool_request"
        assert detail in result["detail"]

    matched = await mcp_subscriptions._update(
        sub_id,
        {"title": "Обновлено"},
        expected={"next_charge": TODAY.isoformat()},
        dry_run=True,
    )
    assert matched["after"]["title"] == "Обновлено"
    assert (
        await mcp_subscriptions._update(
            0, {"title": "x"}, expected=None, dry_run=True
        )
    )["error"] == "not_found"
    assert (
        await mcp_subscriptions._update(
            9999, {"title": "x"}, expected=None, dry_run=True
        )
    )["error"] == "not_found"

    assert (
        await mcp_subscriptions._cancel(0, dry_run=True)
    )["error"] == "not_found"
    assert (
        await mcp_subscriptions._cancel(9999, dry_run=True)
    )["error"] == "not_found"

    assert (
        await mcp_subscriptions._charge(sub_id, "x", dry_run=True)
    )["error"] == "invalid_tool_request"
    assert (
        await mcp_subscriptions._charge(sub_id, {}, dry_run=True)
    )["error"] == "invalid_tool_request"
    assert (
        await mcp_subscriptions._charge(
            sub_id,
            {"confirmed": "yes", "expected_next_charge": TODAY.isoformat()},
            dry_run=True,
        )
    )["error"] == "invalid_tool_request"
    assert (
        await mcp_subscriptions._charge(
            0,
            {"confirmed": True, "expected_next_charge": TODAY.isoformat()},
            dry_run=True,
        )
    )["error"] == "not_found"
    assert (
        await mcp_subscriptions._charge(
            0,
            {"confirmed": True, "expected_next_charge": TODAY.isoformat()},
            dry_run=False,
        )
    )["error"] == "not_found"
    assert (
        await mcp_subscriptions._charge(
            9999,
            {"confirmed": True, "expected_next_charge": TODAY.isoformat()},
            dry_run=True,
        )
    )["error"] == "not_found"

    cancelled = await _seed_subscription(title="Отменённая")
    await queries.cancel_subscription(cancelled["id"])
    assert (
        await mcp_subscriptions._charge(
            cancelled["id"],
            {"confirmed": True, "expected_next_charge": TODAY.isoformat()},
            dry_run=True,
        )
    )["error"] == "not_found"

    original_cancel = queries.cancel_subscription

    async def cancel_none(_subscription_id):
        return None

    monkeypatch.setattr(queries, "cancel_subscription", cancel_none)
    assert (
        await mcp_subscriptions._cancel(sub_id, dry_run=False)
    )["error"] == "not_found"
    monkeypatch.setattr(queries, "cancel_subscription", original_cancel)

    original_patch = queries.patch_subscription

    async def patch_none(_subscription_id, _fields):
        return None

    monkeypatch.setattr(queries, "patch_subscription", patch_none)
    assert (
        await mcp_subscriptions._update(
            sub_id, {"title": "Гонка"}, expected=None, dry_run=False
        )
    )["error"] == "not_found"
    monkeypatch.setattr(queries, "patch_subscription", original_patch)

    original_charge = queries.charge_subscription

    async def charge_error(*_args, **_kwargs):
        raise ValueError("ошибка запроса")

    monkeypatch.setattr(queries, "charge_subscription", charge_error)
    assert (
        await mcp_subscriptions._charge(
            sub_id,
            {"confirmed": True, "expected_next_charge": TODAY.isoformat()},
            dry_run=False,
        )
    ) == {"error": "invalid_tool_request", "detail": "ошибка запроса"}
    monkeypatch.setattr(queries, "charge_subscription", original_charge)
