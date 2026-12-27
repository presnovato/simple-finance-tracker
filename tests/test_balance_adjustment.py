import asyncio
import sqlite3
from types import SimpleNamespace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.core.balance import calculate_period_balance
from finance_bot.database import connection
from finance_bot.database import queries
from finance_bot.handlers import settings
from finance_bot.services import balance_history
from finance_bot.services import balance
from finance_bot.services.export import generate_csv


async def _anchor(amount: str = "30000.00") -> date:
    today = date.today()
    await balance.set_anchor(
        Decimal(amount), today, datetime(2020, 1, 1, tzinfo=timezone.utc)
    )
    return today


async def test_adjustment_preserves_anchor_and_undo_keeps_later_expense(sqlite_database):
    day = await _anchor()
    initial = await balance.get_snapshot()
    result, replayed = await balance.adjust_balance(
        Decimal("29500.00"), initial["amount"],
        idempotency_key="s17-adjust-1", op_date=day,
    )
    assert not replayed
    assert result["difference"] == "-500.00"
    assert result["anchor_date"] == day.isoformat()
    assert (await balance.get_snapshot())["amount"] == Decimal("29500.00")
    since = await queries.totals_since(day, datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert since["transfer_out"] == Decimal("500.00")
    assert since["expense"] == Decimal("0.00")
    period = await queries.totals(day, day)
    assert period["transfer_out"] == Decimal("500.00")
    assert calculate_period_balance(
        period["income"], period["expense"],
        period["transfer_in"], period["transfer_out"],
    ) == Decimal("-500.00")
    snapshot = await balance_history.store_daily_snapshot(day)
    assert snapshot["amount"] == Decimal("29500.00")
    export = generate_csv([{
        "op_date": day, "type": "перевод", "amount": Decimal("500.00"),
        "source": balance.ADJUSTMENT_SOURCE, "transfer_direction": "out",
        "comment": "Корректировка",
    }]).decode("utf-8-sig")
    assert "Корректировка;;-500.00" in export

    pool = connection.get_pool()
    await pool.execute(
        "INSERT INTO operations (op_date, type, amount, category, source, needs_review) "
        "VALUES (?, 'расход', 50000, 'Еда', 'test', 0)", day.isoformat()
    )
    assert (await balance.get_snapshot())["amount"] == Decimal("29000.00")
    row = await pool.fetchrow(
        "SELECT id FROM operations WHERE source = ?", balance.ADJUSTMENT_SOURCE
    )
    assert await queries.soft_delete_operation(row["id"]) is not None
    assert await queries.soft_delete_operation(row["id"]) is None
    snapshot = await balance.get_snapshot()
    assert snapshot["amount"] == Decimal("29500.00")
    assert snapshot["anchor_date"] == day
    period_after = await queries.totals(day, day)
    assert period_after["transfer_out"] == Decimal("0.00")
    assert period_after["expense"] == Decimal("500.00")
    totals = await pool.fetchrow(
        "SELECT sum(amount) AS expense FROM operations "
        "WHERE type = 'расход' AND deleted_at IS NULL"
    )
    assert Decimal(totals["expense"]) / 100 == Decimal("500.00")


async def test_adjustment_replay_is_idempotent(sqlite_database):
    day = await _anchor()
    expected = (await balance.get_snapshot())["amount"]
    first = await balance.adjust_balance(
        Decimal("29999.99"), expected,
        idempotency_key="s17-repeat", op_date=day,
    )
    second = await balance.adjust_balance(
        Decimal("29999.99"), expected,
        idempotency_key="s17-repeat", op_date=day,
    )
    assert first[0] == second[0]
    assert second[1]
    rows = await connection.get_pool().fetch(
        "SELECT id FROM operations WHERE source = ?", balance.ADJUSTMENT_SOURCE
    )
    assert len(rows) == 1


async def test_adjustment_rejects_stale_and_serializes_concurrent_requests(sqlite_database):
    day = await _anchor()
    expected = (await balance.get_snapshot())["amount"]
    outcomes = await asyncio.gather(*[
        balance.adjust_balance(
            Decimal(target), expected,
            idempotency_key=f"s17-concurrent-{target}", op_date=day,
        )
        for target in ("29999.00", "29998.00")
    ], return_exceptions=True)
    assert sum(isinstance(item, tuple) for item in outcomes) == 1
    assert sum(isinstance(item, balance.BalanceAdjustmentConflict) for item in outcomes) == 1
    with pytest.raises(balance.BalanceAdjustmentConflict):
        await balance.adjust_balance(
            Decimal("29997.00"), expected,
            idempotency_key="s17-stale", op_date=day,
        )
    rows = await connection.get_pool().fetch(
        "SELECT id FROM operations WHERE source = ?", balance.ADJUSTMENT_SOURCE
    )
    assert len(rows) == 1


async def test_adjustment_rolls_back_idempotency_after_insert_failure(sqlite_database):
    day = await _anchor()
    expected = (await balance.get_snapshot())["amount"]
    pool = connection.get_pool()
    await pool.execute(
        "CREATE TRIGGER reject_balance_adjustment BEFORE INSERT ON operations "
        "WHEN NEW.source = 'balance_adjustment' BEGIN SELECT RAISE(ABORT, 'reject'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        await balance.adjust_balance(
            Decimal("29999.00"), expected,
            idempotency_key="s17-rollback", op_date=day,
        )
    assert await pool.fetchrow(
        "SELECT key FROM api_idempotency WHERE key = ?", "s17-rollback"
    ) is None
    await pool.execute("DROP TRIGGER reject_balance_adjustment")
    result, replayed = await balance.adjust_balance(
        Decimal("29999.00"), expected,
        idempotency_key="s17-rollback", op_date=day,
    )
    assert result["difference"] == "-1.00"
    assert not replayed


async def test_adjustment_api_records_signed_history_and_replays(sqlite_database, monkeypatch):
    day = date.today()
    monkeypatch.setattr("finance_bot.api.routes.balance.effective_today", lambda: day)
    await _anchor()

    class AllowAuthenticator:
        def authenticate(self, credential):
            return {"id": 123}

    app = create_app(AllowAuthenticator())
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        response = await client.post(
            "/api/balance/adjust",
            json={"amount": "29500.00", "expected_amount": "30000.00"},
            headers={"Idempotency-Key": "api-s17-adjust"},
        )
        assert response.status == 200
        payload = await response.json()
        assert payload["difference"] == "-500.00"
        replay = await client.post(
            "/api/balance/adjust",
            json={"amount": "29500.00", "expected_amount": "30000.00"},
            headers={"Idempotency-Key": "api-s17-adjust"},
        )
        assert await replay.json() == payload
        conflict = await client.post(
            "/api/balance/adjust",
            json={"amount": "29500.00", "expected_amount": "30000.00"},
            headers={"Idempotency-Key": "api-s17-conflict"},
        )
        assert conflict.status == 409
        assert (await conflict.json())["current_balance"] == await (
            await client.get("/api/balance")
        ).json()
        op = await connection.get_pool().fetchrow(
            "SELECT * FROM operations WHERE source = ?", balance.ADJUSTMENT_SOURCE
        )
        assert op["type"] == "перевод"
        assert op["transfer_direction"] == "out"
        assert op["comment"] == "Корректировка"
        assert (await balance.get_snapshot())["amount"] == Decimal("29500.00")
    finally:
        await client.close()


async def test_balance_command_previews_then_confirms_adjustment(monkeypatch):
    state = {}
    messages = []

    class Message:
        async def answer(self, text):
            messages.append(text)

    async def get_setting(key):
        return state.get(key)

    async def set_setting(key, value):
        state[key] = value

    async def snapshot():
        return {
            "amount": Decimal("30000.00"),
            "anchor_amount": Decimal("31000.00"),
            "anchor_date": date(2026, 12, 1),
        }

    calls = []

    async def adjust(amount, expected, *, idempotency_key, op_date):
        calls.append((amount, expected, idempotency_key, op_date))
        return {
            "difference": "-500.00",
            "anchor_date": "2026-12-01",
        }, False

    monkeypatch.setattr(settings.queries, "get_setting", get_setting)
    monkeypatch.setattr(settings.queries, "set_setting", set_setting)
    monkeypatch.setattr(settings.balance_service, "get_snapshot", snapshot)
    monkeypatch.setattr(settings.balance_service, "adjust_balance", adjust)
    monkeypatch.setattr(settings, "effective_today", lambda: date(2026, 12, 27))

    await settings.cmd_balance(Message(), SimpleNamespace(args="adjust 29500"))
    assert not calls
    assert "Станет: 29 500 ₽" in messages[-1]
    assert "Начало периода: 1 декабря (не изменится)." in messages[-1]

    await settings._confirm_balance_adjustment(Message())
    assert calls and calls[0][0:2] == (Decimal("29500.00"), Decimal("30000.00"))
    assert "Корректировка записана: −500 ₽." in messages[-1]
