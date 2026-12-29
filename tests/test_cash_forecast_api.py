from datetime import date
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.database import queries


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
async def test_cash_forecast_api_requires_authentication(sqlite_database):
    client = TestClient(TestServer(create_app()))
    await client.start_server()
    try:
        response = await client.get("/api/cash-forecast")
        assert response.status == 401
    finally:
        await client.close()
