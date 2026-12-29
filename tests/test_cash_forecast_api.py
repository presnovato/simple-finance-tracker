from datetime import date
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.database import queries
from finance_bot.services import cash_forecast


@pytest.mark.asyncio
async def test_monthly_income_keeps_billing_day_and_separate_links(sqlite_database, monkeypatch):
    today = date(2027, 1, 31)
    monkeypatch.setattr("finance_bot.api.routes.cash_forecast.effective_today", lambda: today)
    payload = {"date": today.isoformat(), "amount": "500", "title": "Salary"}
    async with TestClient(TestServer(create_app(AllowAuthenticator()))) as client:
        for monthly, status in [("false", 400), (True, 201), (True, 201), (False, 409)]:
            response = await client.post(
                "/api/cash-forecast/incomes", headers={"Idempotency-Key": "monthly-test"},
                json={**payload, "monthly": monthly},
            )
            assert response.status == status
    plans = (await cash_forecast.get_forecast(today))["incomes"]
    assert [p["date"] for p in plans] == ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"]
    assert all(p["monthly"] for p in plans)
    assert (await cash_forecast.get_forecast(today))["incomes"] == plans
    op = await queries.insert_operation(today, "доход", Decimal("500"), None, None, None, "test", False)
    await cash_forecast.link_expected_income(plans[1]["id"], op)
    later = (await cash_forecast.get_forecast(date(2027, 2, 1)))["incomes"]
    assert [p["operation_id"] for p in later] == [None, op, None, None]
    assert (await cash_forecast.get_forecast(date(2027, 3, 2)))["incomes"][-1]["date"] == "2027-05-31"


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


@pytest.mark.asyncio
async def test_cash_forecast_api_validates_auth_and_reserve_idempotency(sqlite_database):
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        response = await client.get("/api/cash-forecast")
        assert response.status == 200
        payload = await response.json()
        assert len(payload["history"]) == 90
        assert len(payload["points"]) == 91
        assert payload["free_balance"] is None

        response = await client.put(
            "/api/cash-forecast/reserve",
            json={"amount": "10000", "included_in_balance": True},
        )
        assert response.status == 200
        response = await client.put(
            "/api/cash-forecast/reserve",
            json={"amount": "11000", "included_in_balance": True},
        )
        assert response.status == 409

        response = await client.post(
            "/api/cash-forecast/reserve/transfers",
            json={"direction": "out", "amount": "3000"},
            headers={"Idempotency-Key": "cash-transfer-1"},
        )
        assert response.status == 200
        assert (await response.json())["replayed"] is False
        response = await client.post(
            "/api/cash-forecast/reserve/transfers",
            json={"direction": "out", "amount": "3000"},
            headers={"Idempotency-Key": "cash-transfer-1"},
        )
        assert response.status == 200
        assert (await response.json())["replayed"] is True
        response = await client.post(
            "/api/cash-forecast/reserve/transfers",
            json={"direction": "in", "amount": "3000"},
            headers={"Idempotency-Key": "cash-transfer-1"},
        )
        assert response.status == 409
        assert len(await queries.list_operations()) == 1

        async def adjust(balance, expected, key):
            return await client.post(
                "/api/cash-forecast/reserve/transfers",
                json={"balance": balance, "expected": expected},
                headers={"Idempotency-Key": key},
            )

        assert (await adjust("7500.25", "7000", "adjust")).status == 200
        assert (await (await adjust("7500.25", "7000", "adjust")).json())["replayed"]
        assert (await adjust("100", "7000", "stale")).status == 409
        assert (await adjust("NaN", "7500.25", "invalid")).status == 400
        assert (await adjust("-1", "7500.25", "negative")).status == 400
        assert (await adjust("0", "7500.25", "clear")).status == 200
        forecast = await (await client.get("/api/cash-forecast")).json()
        assert Decimal(forecast["reserve"]) == 0
        assert len(await queries.list_operations()) == 3
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_expected_income_api_links_only_matching_income_operations(sqlite_database, monkeypatch):
    monkeypatch.setattr("finance_bot.api.routes.cash_forecast.effective_today", lambda: date(2026, 12, 28))
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        response = await client.post(
            "/api/cash-forecast/incomes",
            headers={"Idempotency-Key": "plan-1"},
            json={"date": "2026-12-29", "amount": "2000", "title": "Salary"},
        )
        assert response.status == 201
        expected_id = (await response.json())["id"]
        for amount, status in [("2000", 201), ("2001", 409)]:
            retry = await client.post(
                "/api/cash-forecast/incomes", headers={"Idempotency-Key": "plan-1"},
                json={"date": "2026-12-29", "amount": amount, "title": "Salary"},
            )
            assert retry.status == status
            if status == 201:
                assert (await retry.json())["id"] == expected_id
        operation_id = await queries.insert_operation(
            date(2026, 12, 28), "доход", Decimal("2000"), None, None, None,
            "test", False,
        )
        response = await client.post(
            f"/api/cash-forecast/incomes/{expected_id}/link",
            json={"operation_id": operation_id},
        )
        assert response.status == 200
        response = await client.get("/api/cash-forecast")
        payload = await response.json()
        assert payload["incomes"][0]["operation_id"] == operation_id

        response = await client.post(
            "/api/cash-forecast/incomes",
            headers={"Idempotency-Key": "plan-2"},
            json={"date": "2026-12-29", "amount": "2000", "title": "Salary"},
        )
        second_id = (await response.json())["id"]
        response = await client.post(
            f"/api/cash-forecast/incomes/{second_id}/link",
            json={"operation_id": operation_id},
        )
        assert response.status == 409
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_expected_expense_api_is_forecast_only_and_rejects_income_link(
    sqlite_database, monkeypatch
):
    today = date(2026, 12, 28)
    monkeypatch.setattr("finance_bot.api.routes.cash_forecast.effective_today", lambda: today)
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        payload = {"date": "2026-12-29", "amount": "300", "title": "Gift"}
        response = await client.post(
            "/api/cash-forecast/expenses",
            headers={"Idempotency-Key": "expense-1"}, json=payload,
        )
        assert response.status == 201
        created = await response.json()
        assert created["operation_id"] is None
        assert created["monthly"] is False
        for body, status in [
            (payload, 201),
            ({**payload, "amount": "301"}, 409),
            ({**payload, "monthly": True}, 409),
            ({**payload, "date": "2026-12-27"}, 400),
            ({**payload, "date": "2027-04-01"}, 400),
            ({**payload, "monthly": "false"}, 400),
            ({**payload, "title": "   "}, 400),
        ]:
            retry = await client.post(
                "/api/cash-forecast/expenses",
                headers={"Idempotency-Key": "expense-1"}, json=body,
            )
            assert retry.status == status
            if status == 201:
                assert (await retry.json())["id"] == created["id"]
        missing_key = await client.post(
            "/api/cash-forecast/expenses", json={**payload, "title": "Other"}
        )
        assert missing_key.status == 400
        income_conflict = await client.post(
            "/api/cash-forecast/incomes",
            headers={"Idempotency-Key": "expense-1"}, json=payload,
        )
        assert income_conflict.status == 409

        forecast = await (await client.get("/api/cash-forecast")).json()
        assert forecast["incomes"] == []
        assert [item for item in forecast["obligations"]
                if item["kind"] == "expected_expense"] == [{
            "date": "2026-12-29", "amount": "300.00", "title": "Gift",
            "kind": "expected_expense",
        }]
        assert await queries.list_operations() == []
        assert await queries.list_subscriptions("active") == []

        operation_id = await queries.insert_operation(
            today, "доход", Decimal("300"), None, None, None, "test", False
        )
        rejected = await client.post(
            f"/api/cash-forecast/incomes/{created['id']}/link",
            json={"operation_id": operation_id},
        )
        assert rejected.status == 409
        after = await (await client.get("/api/cash-forecast")).json()
        assert after["incomes"] == []
        assert after["obligations"][0]["kind"] == "expected_expense"
        linked = await cash_forecast.get_forecast(today)
        assert [item for item in linked["obligations"]
                if item["kind"] == "expected_expense"] == [{
            "date": "2026-12-29", "amount": "300.00", "title": "Gift",
            "kind": "expected_expense",
        }]
        assert len(await queries.list_operations()) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_cash_forecast_api_requires_authentication(sqlite_database):
    client = TestClient(TestServer(create_app()))
    await client.start_server()
    try:
        response = await client.get("/api/cash-forecast")
        assert response.status == 401
    finally:
        await client.close()
