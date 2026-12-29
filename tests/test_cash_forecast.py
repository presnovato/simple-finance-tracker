from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.services import balance, budget, cash_forecast


@pytest.mark.asyncio
async def test_forecast_scenarios_apply_today_remainder_bills_and_income(sqlite_database):
    today = date(2026, 12, 28)
    await queries.insert_operation(
        today, "расход", Decimal("500"), "Еда дома", None, None, "test", False
    )
    await balance.set_anchor(Decimal("10000"), today)
    await budget.save_settings(Decimal("3500"), [], today=today)
    await queries.insert_subscription(
        title="Rent", amount=Decimal("3000"), period="monthly",
        next_charge=today + timedelta(days=1), category=None, comment=None,
    )
    await cash_forecast.add_expected_income(
        Decimal("2000"), today + timedelta(days=2), "Salary"
    )

    result = await cash_forecast.get_forecast(today)
    assert result["points"][0]["ordinary"] == "10000.00"
    assert result["points"][1]["ordinary"] == "6500.00"
    assert result["points"][2]["ordinary"] == "8000.00"
    assert result["points"][1]["saving"] == "6600.00"
    assert result["points"][2]["saving"] == "8200.00"


@pytest.mark.asyncio
async def test_reserve_transfer_is_idempotent_and_keeps_total_constant(sqlite_database):
    today = date(2026, 12, 28)
    await balance.set_anchor(Decimal("50000"), today)
    await cash_forecast.save_reserve(Decimal("10000"), True, today)

    first = await cash_forecast.transfer_reserve("out", Decimal("3000"), "request-a", today)
    replay = await cash_forecast.transfer_reserve("out", Decimal("3000"), "request-a", today)
    result = await cash_forecast.get_forecast(today)
    assert first["replayed"] is False
    assert replay["replayed"] is True
    with pytest.raises(ValueError, match="Ключ идемпотентности"):
        await cash_forecast.transfer_reserve("in", Decimal("3000"), "request-a", today)
    assert result["reserve"] == "7000.00"
    assert result["free_balance"] == "43000.00"
    assert len(result["transfers"]) == 1
    logged = await get_pool().fetch(
        "SELECT id, transfer_direction FROM operations WHERE source = 'cash_reserve_transfer'"
    )
    assert len(logged) == 1
    assert logged[0]["transfer_direction"] == "self"
    assert (await balance.get_snapshot())["amount"] == Decimal("50000.00")
    with pytest.raises(queries.DebtPaymentError, match="нельзя удалять"):
        await queries.soft_delete_operation(logged[0]["id"])
    with pytest.raises(queries.DebtPaymentError, match="нельзя изменять"):
        await queries.patch_operation(logged[0]["id"], {"amount": Decimal("1")})

    await cash_forecast.transfer_reserve("in", Decimal("3000"), "request-b", today)
    result = await cash_forecast.get_forecast(today)
    assert result["reserve"] == "10000.00"
    assert result["free_balance"] == "40000.00"
    assert len(result["transfers"]) == 2
    assert len(await get_pool().fetch(
        "SELECT id FROM operations WHERE source = 'cash_reserve_transfer'"
    )) == 2
    assert (await balance.get_snapshot())["amount"] == Decimal("50000.00")


@pytest.mark.asyncio
async def test_reserve_outside_balance_moves_free_funds_without_changing_owned_total(sqlite_database):
    today = date(2026, 12, 28)
    await balance.set_anchor(Decimal("40000"), today)
    await cash_forecast.save_reserve(Decimal("10000"), False, today)
    await cash_forecast.transfer_reserve("out", Decimal("3000"), "outside-out", today)
    result = await cash_forecast.get_forecast(today)
    assert result["free_balance"] == "43000.00"
    assert result["reserve"] == "7000.00"
    assert Decimal(result["free_balance"]) + Decimal(result["reserve"]) == Decimal("50000.00")


@pytest.mark.asyncio
async def test_expected_income_link_requires_matching_income_and_removes_plan(sqlite_database):
    today = date(2026, 12, 28)
    # Both actual incomes must be after the anchor, even on a fast test run.
    await balance.set_anchor(Decimal("10000"), today - timedelta(days=1))
    await budget.save_settings(Decimal("3500"), [], today=today)
    expected = await cash_forecast.add_expected_income(
        Decimal("2000"), today + timedelta(days=2), "Salary"
    )
    income_id = await queries.insert_operation(
        today, "доход", Decimal("2000"), "Доход", None, None, "test", False
    )
    different = await queries.insert_operation(
        today, "доход", Decimal("1900"), "Доход", None, None, "test", False
    )
    with pytest.raises(ValueError, match="Сумма"):
        await cash_forecast.link_expected_income(expected["id"], different)
    await cash_forecast.link_expected_income(expected["id"], income_id)
    result = await cash_forecast.get_forecast(today)
    assert result["incomes"][0]["operation_id"] == income_id
    assert result["free_balance"] == "13900.00"
    assert result["points"][2]["ordinary"] == "12400.00"


@pytest.mark.asyncio
async def test_month_end_subscription_dates_clamp_across_february(sqlite_database):
    today = date(2027, 1, 31)
    await queries.insert_subscription(
        title="Monthly", amount=Decimal("100"), period="monthly",
        next_charge=today, category=None, comment=None,
    )
    obligations = await cash_forecast._obligations(today)
    dates = [item["date"] for item in obligations if item["kind"] == "subscription"]
    assert dates[:3] == ["2027-01-31", "2027-02-28", "2027-03-31"]


async def test_deleted_income_reopens_plan_and_allows_relink(sqlite_database):
    today = date(2026, 12, 28)
    plan = await cash_forecast.add_expected_income(Decimal("1000"), today, "Pay")
    args = (today, "доход", Decimal("1000"), "Доход", None, None, "test", False)
    op = await queries.insert_operation(*args)
    await cash_forecast.link_expected_income(plan["id"], op)
    await queries.soft_delete_operation(op)
    assert (await cash_forecast.get_forecast(today))["incomes"] == [plan]
    await queries.restore_operation(op)
    assert (await cash_forecast.get_forecast(today))["incomes"][0]["operation_id"] == op
    await queries.soft_delete_operation(op)
    replacement = await queries.insert_operation(*args)
    await cash_forecast.link_expected_income(plan["id"], replacement)
    assert (await cash_forecast.get_forecast(today))["incomes"][0]["operation_id"] == replacement


async def test_forecast_reads_reserve_and_transfers_together(sqlite_database, monkeypatch):
    import asyncio

    today = date(2026, 12, 28)
    await balance.set_anchor(Decimal("40000"), today)
    await cash_forecast.save_reserve(Decimal("10000"), False, today)
    pool = get_pool()
    original = pool.fetchrow
    writer = None

    async def interleave(sql, *args):
        nonlocal writer
        row = await original(sql, *args)
        if "included_in_balance" in sql and writer is None:
            writer = asyncio.create_task(
                cash_forecast.transfer_reserve("out", Decimal("3000"), "race", today)
            )
            if not pool.in_transaction:
                await writer
        return row

    monkeypatch.setattr(pool, "fetchrow", interleave)
    result = await cash_forecast.get_forecast(today)
    await writer
    assert Decimal(result["reserve"]) + Decimal(result["free_balance"]) == Decimal("50000")


@pytest.mark.parametrize("included", [True, False, None])
async def test_history_uses_real_snapshots_and_leaves_missing_dates_empty(sqlite_database, included):
    today = date(2026, 12, 28)
    yesterday = today - timedelta(days=1)
    if included is not None:
        await cash_forecast.save_reserve(Decimal("1000"), included, yesterday)
        await cash_forecast.transfer_reserve("in", Decimal("100"), "history-key", today)
    await queries.upsert_balance_snapshot(yesterday, Decimal("5000"))
    result = await cash_forecast.get_forecast(today)
    assert result["history"][0]["date"] == (today - timedelta(days=90)).isoformat()
    assert result["history"][-2]["free"] is None
    assert result["history"][-1] == {
        "date": yesterday.isoformat(),
        "free": "4000.00" if included else "5000.00",
        "reserve": "1000.00" if included is not None else None,
    }


async def test_overdue_income_can_still_be_linked_without_forecasting_it_twice(sqlite_database):
    today = date(2026, 12, 28)
    plan = await cash_forecast.add_expected_income(Decimal("1000"), today - timedelta(days=1), "Pay")
    result = await cash_forecast.get_forecast(today)
    assert result["incomes"] == [plan]
    op = await queries.insert_operation(today, "доход", Decimal("1000"), "Доход", None, None, "test", False)
    await cash_forecast.link_expected_income(plan["id"], op)
    assert (await cash_forecast.get_forecast(today))["incomes"] == []


@pytest.mark.asyncio
async def test_forecast_keeps_missing_balance_as_a_gap(sqlite_database):
    today = date(2026, 12, 28)
    await budget.save_settings(Decimal("3500"), [], today=today)
    result = await cash_forecast.get_forecast(today)
    assert result["free_balance"] is None
    assert result["points"][0]["ordinary"] is None
    assert result["points"][1]["ordinary"] is None


@pytest.mark.asyncio
async def test_expected_expense_is_forecast_only_and_subtracted_once_in_both_modes(
    sqlite_database,
):
    today = date(2026, 12, 28)
    await balance.set_anchor(Decimal("10000"), today)
    await budget.save_settings(Decimal("3500"), [], today=today)
    plan = await cash_forecast.add_expected_expense(
        Decimal("1500"), today + timedelta(days=1), "Repair", "expense-key"
    )
    assert plan["monthly"] is False
    assert plan["operation_id"] is None

    result = await cash_forecast.get_forecast(today)
    assert result["incomes"] == []
    assert [item for item in result["obligations"]
            if item["kind"] == "expected_expense"] == [{
        "date": (today + timedelta(days=1)).isoformat(),
        "amount": "1500.00",
        "title": "Repair",
        "kind": "expected_expense",
    }]
    assert result["points"][0]["ordinary"] == "10000.00"
    assert result["points"][1]["ordinary"] == "8000.00"
    assert result["points"][1]["saving"] == "7700.00"

    replayed = await cash_forecast.get_forecast(today)
    assert replayed["obligations"] == result["obligations"]
    assert replayed["points"] == result["points"]
    assert await get_pool().fetch("SELECT id FROM operations") == []
    assert await queries.list_subscriptions("active") == []


@pytest.mark.asyncio
async def test_monthly_expected_expense_keeps_incomes_clean_and_clamps_dates(
    sqlite_database,
):
    today = date(2027, 1, 31)
    await balance.set_anchor(Decimal("10000"), today)
    await budget.save_settings(Decimal("3500"), [], today=today)
    await cash_forecast.add_expected_income(
        Decimal("1000"), today, "Salary", "income-key", monthly=True
    )
    await cash_forecast.add_expected_expense(
        Decimal("700"), today, "Rent", "expense-key", monthly=True
    )

    result = await cash_forecast.get_forecast(today)
    assert [item["title"] for item in result["incomes"]] == ["Salary"] * 4
    expenses = [item for item in result["obligations"]
                if item["kind"] == "expected_expense"]
    assert expenses == [
        {"date": day, "amount": "700.00", "title": "Rent",
         "kind": "expected_expense"}
        for day in ("2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30")
    ]
    assert (await cash_forecast.get_forecast(today))["obligations"] == result["obligations"]
    rows = await get_pool().fetch(
        "SELECT kind, COUNT(*) AS count FROM cash_forecast_income GROUP BY kind"
    )
    assert {row["kind"]: row["count"] for row in rows} == {
        "income": 4, "expected_expense": 4,
    }
    assert await get_pool().fetch("SELECT id FROM operations") == []
    assert await queries.list_subscriptions("active") == []
