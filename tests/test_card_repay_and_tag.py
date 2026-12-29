"""Focused tests for TMA credit-card repayment and card tag/priority editing."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import schemas
from finance_bot.api.schemas import ValidationError
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service
from finance_bot.services import mcp_debts


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "finance.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield
    finally:
        await connection.close_pool()


class AllowAuthenticator:
    def authenticate(self, _credential: str) -> dict:
        return {"id": 1}


async def _cash() -> Decimal:
    snapshot = await balance_service.get_snapshot()
    assert snapshot is not None
    return snapshot["amount"]


async def _set_anchor() -> None:
    await balance_service.set_anchor(
        Decimal("10000.00"),
        date(2026, 11, 1),
        datetime(2026, 11, 1, tzinfo=timezone.utc),
    )


async def _create_card(client, *, tag: str = "alfa", principal: str = "3000.00") -> dict:
    response = await client.post("/api/debts", json={
        "kind": "credit_card",
        "creditor": "Alfa",
        "card_tag": tag,
        "principal": principal,
    })
    assert response.status == 201
    return await response.json()


async def test_api_card_repay_uses_card_movement_and_expense_atomically(
    sqlite_database,
):
    await _set_anchor()
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        created = await client.post("/api/debts", json={
            "kind": "credit_card",
            "creditor": "Alfa",
            "card_tag": " Alfa ",
            "principal": "3000.00",
            "priority": "2",
        })
        assert created.status == 201
        card = await created.json()
        assert card["card_tag"] == "alfa"
        assert card["priority"] == 2

        repaid = await client.post(f"/api/debts/{card['id']}/repay", json={
            "amount": "1000.00",
            "date": "2026-11-12",
            "idempotency_key": "repay-success-1",
        })
        assert repaid.status == 200
        payload = await repaid.json()
        assert payload["id"] == card["id"]
        assert payload["balance"] == "2000.00"
        assert payload["history_count"] == 1
        assert payload["priority"] == 2

        operations = await queries.list_operations()
        assert len(operations) == 1
        operation = operations[0]
        assert operation["type"] == "расход"
        assert operation["category"] == "Финансовые обязательства"
        assert operation["amount"] == Decimal("1000.00")
        assert operation["op_date"] == date(2026, 11, 12)
        assert operation["source"] == "tma-карта"

        history = await queries.debt_history(card["id"])
        assert len(history) == 1
        assert history[0]["kind"] == "card_movement"
        assert history[0]["card_effect"] == "repayment"
        assert history[0]["amount"] == Decimal("1000.00")

        pool = connection.get_pool()
        assert (await pool.fetchrow(
            "SELECT COUNT(*) AS count FROM card_movements"
        ))["count"] == 1
        assert (await pool.fetchrow(
            "SELECT COUNT(*) AS count FROM debt_payments"
        ))["count"] == 0
        assert await _cash() == Decimal("9000.00")
        totals = await queries.totals(date(2026, 11, 1), date(2026, 11, 30))
        assert totals["expense"] == Decimal("1000.00")
    finally:
        await client.close()


async def test_api_card_repay_replays_by_key_and_header_and_rejects_conflicts(
    sqlite_database,
):
    await _set_anchor()
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        card = await _create_card(client, principal="5000.00")
        other = await _create_card(client, tag="beta", principal="5000.00")
        body = {
            "amount": "1000.00",
            "date": "2026-11-12",
            "idempotency_key": "repay-key-1",
        }

        first = await client.post(f"/api/debts/{card['id']}/repay", json=body)
        repeated = await client.post(f"/api/debts/{card['id']}/repay", json=body)
        assert first.status == repeated.status == 200
        assert (await first.json())["balance"] == "4000.00"
        assert (await repeated.json())["balance"] == "4000.00"
        assert len(await queries.list_operations()) == 1
        assert len(await queries.debt_history(card["id"])) == 1
        assert await _cash() == Decimal("9000.00")

        for conflict in (
            {**body, "amount": "1001.00"},
            {**body, "date": "2026-11-13"},
        ):
            rejected = await client.post(
                f"/api/debts/{card['id']}/repay", json=conflict
            )
            assert rejected.status == 409
        other_card = await client.post(
            f"/api/debts/{other['id']}/repay", json=body
        )
        assert other_card.status == 409
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("4000.00")
        assert (await queries.get_debt(other["id"]))["balance"] == Decimal("5000.00")
        assert len(await queries.list_operations()) == 1

        header_body = {"amount": "500.00", "date": "2026-11-12"}
        headers = {"Idempotency-Key": "repay-header-1"}
        header_first = await client.post(
            f"/api/debts/{card['id']}/repay",
            json=header_body,
            headers=headers,
        )
        header_repeat = await client.post(
            f"/api/debts/{card['id']}/repay",
            json=header_body,
            headers=headers,
        )
        assert header_first.status == header_repeat.status == 200
        assert (await header_first.json())["balance"] == "3500.00"
        assert (await header_repeat.json())["balance"] == "3500.00"
        assert len(await queries.list_operations()) == 2
        assert len(await queries.debt_history(card["id"])) == 2
        assert await _cash() == Decimal("8500.00")
    finally:
        await client.close()


async def test_api_card_repay_validates_and_rejects_without_partial_writes(
    sqlite_database,
):
    await _set_anchor()
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        card = await _create_card(client, principal="1000.00")
        loan_response = await client.post("/api/debts", json={
            "creditor": "Bank",
            "principal": "1000.00",
        })
        assert loan_response.status == 201
        loan = await loan_response.json()

        for payload in (
            {"amount": "0", "date": "2026-11-12", "idempotency_key": "bad-0"},
            {"amount": "-5", "date": "2026-11-12", "idempotency_key": "bad-neg"},
            {"amount": 100.5, "date": "2026-11-12", "idempotency_key": "bad-num"},
            {"date": "2026-11-12", "idempotency_key": "bad-missing"},
            {"amount": "10", "date": "2026-02-30", "idempotency_key": "bad-date"},
            {
                "amount": "10", "date": "2026-11-12",
                "idempotency_key": "bad-extra", "cash_effect": "movement",
            },
        ):
            response = await client.post(
                f"/api/debts/{card['id']}/repay", json=payload
            )
            assert response.status == 400

        overpay = await client.post(f"/api/debts/{card['id']}/repay", json={
            "amount": "1000.01",
            "date": "2026-11-12",
            "idempotency_key": "overpay",
        })
        assert overpay.status == 409
        wrong_kind = await client.post(f"/api/debts/{loan['id']}/repay", json={
            "amount": "100.00",
            "date": "2026-11-12",
            "idempotency_key": "loan-repay",
        })
        assert wrong_kind.status == 409
        missing = await client.post("/api/debts/999999/repay", json={
            "amount": "100.00",
            "date": "2026-11-12",
            "idempotency_key": "missing-card",
        })
        assert missing.status == 404

        await queries.set_debt_archived(card["id"], True)
        archived = await client.post(f"/api/debts/{card['id']}/repay", json={
            "amount": "100.00",
            "date": "2026-11-12",
            "idempotency_key": "archived-card",
        })
        assert archived.status == 409

        pool = connection.get_pool()
        assert await queries.list_operations() == []
        assert (await pool.fetchrow(
            "SELECT COUNT(*) AS count FROM card_movements"
        ))["count"] == 0
        assert (await pool.fetchrow(
            "SELECT COUNT(*) AS count FROM debt_payments"
        ))["count"] == 0
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1000.00")
        assert (await queries.get_debt(loan["id"]))["balance"] == Decimal("1000.00")
        assert await _cash() == Decimal("10000.00")
    finally:
        await client.close()


async def test_card_tag_editing_is_normalized_and_priority_works_for_cards(
    sqlite_database,
):
    assert schemas.card_repayment({
        "amount": "500",
        "date": "2026-11-12",
        "idempotency_key": "key-1",
    }) == {
        "amount": Decimal("500.00"),
        "date": date(2026, 11, 12),
        "idempotency_key": "key-1",
    }
    default_date = schemas.card_repayment(
        {"amount": "500"}, date(2026, 11, 20)
    )
    assert default_date["date"] == date(2026, 11, 20)
    assert default_date["idempotency_key"] is None

    created_card = schemas.debt_create({
        "kind": "credit_card",
        "creditor": "Alfa",
        "card_tag": "alfa",
        "principal": "1000",
        "priority": "3",
    })
    assert created_card["priority"] == 3
    with pytest.raises(ValidationError):
        schemas.debt_create({
            "kind": "credit_card",
            "creditor": "Alfa",
            "card_tag": "alfa",
            "principal": "1000",
            "priority": 0,
        })

    assert schemas.debt_patch(
        {"card_tag": " Alfa "}, {"kind": "credit_card"}
    ) == {"card_tag": "alfa"}
    for payload, current in (
        ({"card_tag": "bad tag!"}, {"kind": "credit_card"}),
        ({"card_tag": ""}, {"kind": "credit_card"}),
        ({"card_tag": None}, {"kind": "credit_card"}),
        ({"card_tag": 123}, {"kind": "credit_card"}),
        ({"card_tag": "beta"}, {"kind": "loan"}),
    ):
        with pytest.raises(ValidationError):
            schemas.debt_patch(payload, current)

    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        first = await _create_card(client, tag="alfa")
        second = await _create_card(client, tag="beta")
        before_operations = await queries.list_operations()

        renamed = await client.patch(
            f"/api/debts/{second['id']}", json={"card_tag": " Gamma "}
        )
        assert renamed.status == 200
        renamed_body = await renamed.json()
        assert renamed_body["card_tag"] == "gamma"
        assert renamed_body["balance"] == second["balance"]
        assert await queries.list_operations() == before_operations

        duplicate = await client.patch(
            f"/api/debts/{second['id']}", json={"card_tag": " Alfa "}
        )
        assert duplicate.status == 409
        assert (await queries.get_debt(second["id"]))["card_tag"] == "gamma"
        assert (await queries.get_debt(first["id"]))["card_tag"] == "alfa"

        invalid = await client.patch(
            f"/api/debts/{second['id']}", json={"card_tag": "bad tag!"}
        )
        assert invalid.status == 400

        loan_response = await client.post("/api/debts", json={
            "creditor": "Bank",
            "principal": "1000.00",
        })
        loan = await loan_response.json()
        rejected = await client.patch(
            f"/api/debts/{loan['id']}", json={"card_tag": "loan"}
        )
        assert rejected.status == 400
    finally:
        await client.close()

    mcp_duplicate = await mcp_debts._update(
        second["id"],
        {"card_tag": " Alfa "},
        expected=None,
        dry_run=False,
    )
    assert mcp_duplicate == {
        "error": "conflict",
        "detail": "карта с таким тегом уже есть",
    }
    mcp_updated = await mcp_debts._update(
        second["id"],
        {"card_tag": " Delta "},
        expected={"card_tag": "GAMMA"},
        dry_run=False,
    )
    assert mcp_updated["updated"] is True
    assert mcp_updated["debt"]["card_tag"] == "delta"
