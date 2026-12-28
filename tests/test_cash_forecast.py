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
    await balance.set_anchor(Decimal("10000"), today)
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
    assert result["points"][2]["ordinary"] == "8500.00"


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


@pytest.mark.asyncio
async def test_forecast_keeps_missing_balance_as_a_gap(sqlite_database):
    today = date(2026, 12, 28)
    await budget.save_settings(Decimal("3500"), [], today=today)
    result = await cash_forecast.get_forecast(today)
    assert result["free_balance"] is None
    assert result["points"][0]["ordinary"] is None
    assert result["points"][1]["ordinary"] is None
