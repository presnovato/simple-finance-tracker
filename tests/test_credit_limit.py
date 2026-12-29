"""Необязательный кредитный лимит карты хранится отдельно от долга."""

import sqlite3
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import schemas
from finance_bot.api.schemas import ValidationError
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries


class AllowAuthenticator:
    def authenticate(self, _credential: str) -> dict:
        return {"id": 1}


def test_credit_limit_schema_accepts_positive_money_or_null_only_for_cards():
    created = schemas.debt_create({
        "kind": "credit_card",
        "creditor": "Альфа",
        "card_tag": "альфа",
        "principal": "5000.00",
        "credit_limit": "100000.50",
    })
    assert created["credit_limit"] == Decimal("100000.50")
    without_limit = schemas.debt_create({
        "kind": "credit_card",
        "creditor": "Альфа",
        "card_tag": "альфа",
        "principal": "5000.00",
    })
    assert without_limit["credit_limit"] is None
    loan = schemas.debt_create({
        "creditor": "Банк",
        "principal": "10000.00",
    })
    assert loan["credit_limit"] is None

    for invalid in ("0", "0.004", "-1", 0, 10.5, True, "NaN", "Infinity"):
        with pytest.raises(ValidationError):
            schemas.debt_create({
                "kind": "credit_card",
                "creditor": "Альфа",
                "card_tag": "альфа",
                "principal": "5000.00",
                "credit_limit": invalid,
            })
    with pytest.raises(ValidationError):
        schemas.debt_create({
            "creditor": "Банк",
            "principal": "10000.00",
            "credit_limit": "100000.00",
        })

    current = {
        "kind": "credit_card",
        "principal": Decimal("5000.00"),
        "balance": Decimal("8000.00"),
    }
    assert schemas.debt_patch(
        {"credit_limit": "1000.00"}, current
    ) == {"credit_limit": Decimal("1000.00")}
    assert schemas.debt_patch({"credit_limit": None}, current) == {
        "credit_limit": None
    }
    assert schemas.debt_patch({"credit_limit": ""}, current) == {
        "credit_limit": None
    }
    with pytest.raises(ValidationError):
        schemas.debt_patch({"credit_limit": "1000.00"}, {"kind": "loan"})
    with pytest.raises(ValidationError):
        schemas.debt_patch({"credit_limit": "-5"}, current)


async def test_api_credit_limit_round_trip_does_not_change_balance_or_history(
    sqlite_database,
):
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        created = await client.post("/api/debts", json={
            "kind": "credit_card",
            "creditor": "Альфа",
            "card_tag": "альфа",
            "principal": "5000.00",
            "credit_limit": "100000.00",
        })
        assert created.status == 201
        card = await created.json()
        assert card["credit_limit"] == "100000.00"
        assert card["balance"] == "5000.00"
        assert card["progress"] is None
        assert card["history_count"] == 0

        before_operations = await queries.list_operations()
        before_history = await queries.debt_history(card["id"])

        lowered = await client.patch(
            f"/api/debts/{card['id']}", json={"credit_limit": "1000.00"}
        )
        assert lowered.status == 200
        lowered_body = await lowered.json()
        assert lowered_body["credit_limit"] == "1000.00"
        assert lowered_body["principal"] == "5000.00"
        assert lowered_body["balance"] == "5000.00"
        assert lowered_body["history_count"] == 0
        assert await queries.list_operations() == before_operations
        assert await queries.debt_history(card["id"]) == before_history

        listed = await client.get("/api/debts")
        assert (await listed.json())["items"][0]["credit_limit"] == "1000.00"

        cleared = await client.patch(
            f"/api/debts/{card['id']}", json={"credit_limit": None}
        )
        assert cleared.status == 200
        cleared_body = await cleared.json()
        assert cleared_body["credit_limit"] is None
        assert cleared_body["balance"] == "5000.00"
        assert cleared_body["history_count"] == 0

        loan = await client.post("/api/debts", json={
            "creditor": "Банк",
            "principal": "10000.00",
        })
        assert loan.status == 201
        loan_body = await loan.json()
        assert loan_body["credit_limit"] is None
        rejected = await client.patch(
            f"/api/debts/{loan_body['id']}", json={"credit_limit": "20000.00"}
        )
        assert rejected.status == 400
        assert (await queries.get_debt(loan_body["id"]))["credit_limit"] is None
    finally:
        await client.close()


async def test_credit_limit_migration_preserves_existing_cards_and_stores_cents(
    tmp_path, monkeypatch
):
    await connection.close_pool()
    database_path = tmp_path / "legacy-without-credit-limit.db"
    legacy_schema = connection.BASE_SCHEMA.replace(
        "  credit_limit INTEGER CHECK (credit_limit IS NULL OR credit_limit > 0),\n",
        "",
    )
    legacy_schema += """
CREATE TABLE IF NOT EXISTS cash_forecast_income (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  expected_date TEXT NOT NULL,
  idempotency_key TEXT UNIQUE,
  amount INTEGER NOT NULL CHECK (amount > 0),
  title TEXT NOT NULL,
  operation_id INTEGER UNIQUE REFERENCES operations(id),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
  monthly INTEGER NOT NULL DEFAULT 0,
  series_id INTEGER REFERENCES cash_forecast_income(id)
);
CREATE UNIQUE INDEX idx_income_occurrence
  ON cash_forecast_income(series_id, expected_date);
"""
    legacy = sqlite3.connect(database_path)
    try:
        legacy.executescript(legacy_schema)
        legacy.executemany(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            [(version, f"old_{version}") for version in range(1, 20)],
        )
        legacy.execute(
            "INSERT INTO debts "
            "(creditor, principal, balance, kind, card_tag) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Альфа", 500000, 450000, "credit_card", "альфа"),
        )
        legacy.commit()
    finally:
        legacy.close()

    monkeypatch.setattr(connection, "DB_PATH", str(database_path))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        pool = connection.get_pool()
        rows = await pool.fetch(
            "SELECT id, credit_limit, balance, kind FROM debts"
        )
        assert rows == [{
            "id": 1, "credit_limit": None, "balance": 450000,
            "kind": "credit_card",
        }]
        versions = await pool.fetch(
            "SELECT version, name FROM schema_migrations WHERE version = 20"
        )
        assert versions == [{"version": 20, "name": "credit_card_limits"}]

        card = await queries.get_debt(1)
        assert card["balance"] == Decimal("4500.00")
        assert card["credit_limit"] is None

        updated = await queries.patch_debt(
            1, {"credit_limit": Decimal("1000.00")}
        )
        assert updated["credit_limit"] == Decimal("1000.00")
        raw = await pool.fetchrow(
            "SELECT credit_limit, balance FROM debts WHERE id = 1"
        )
        assert raw == {"credit_limit": 100000, "balance": 450000}
        assert (await queries.list_debts())[0]["credit_limit"] == Decimal("1000.00")

        cleared = await queries.patch_debt(1, {"credit_limit": None})
        assert cleared["credit_limit"] is None
        assert (await pool.fetchrow(
            "SELECT credit_limit FROM debts WHERE id = 1"
        ))["credit_limit"] is None

        inserted = await queries.insert_debt(
            creditor="Тинькофф",
            principal=Decimal("100.00"),
            rate=None,
            min_payment=None,
            priority=None,
            due_date=None,
            kind="credit_card",
            card_tag="тинькофф",
            credit_limit=Decimal("150000.55"),
        )
        assert inserted["credit_limit"] == Decimal("150000.55")
        assert (await pool.fetchrow(
            "SELECT credit_limit FROM debts WHERE id = ?", inserted["id"]
        ))["credit_limit"] == 15000055
        loan = await queries.insert_debt(
            creditor="Банк",
            principal=Decimal("1000.00"),
            rate=None,
            min_payment=None,
            priority=None,
            due_date=None,
            credit_limit=Decimal("999.99"),
        )
        assert loan["credit_limit"] is None
    finally:
        await connection.close_pool()
