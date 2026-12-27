"""Согласованность операции, платежа по кредиту и остатка долга при правках."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.services import balance as balance_service

NOV = (date(2026, 11, 1), date(2026, 11, 30))
DEC = (date(2026, 12, 1), date(2026, 12, 31))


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
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


async def _set_anchor() -> None:
    await balance_service.set_anchor(
        Decimal("10000"),
        date(2026, 11, 1),
        datetime(2026, 11, 1, tzinfo=timezone.utc),
    )


async def _cash() -> Decimal:
    snapshot = await balance_service.get_snapshot()
    assert snapshot is not None
    return snapshot["amount"]


async def _card() -> dict:
    await _set_anchor()
    return await queries.insert_debt(
        creditor="Альфа",
        principal=Decimal("0"),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
        kind="credit_card",
        card_tag="альфа",
    )


async def _purchase(card: dict, amount: str = "3000") -> dict:
    operation, _ = await queries.post_card_operation(
        debt_id=card["id"],
        effect="purchase",
        amount=Decimal(amount),
        op_date=date(2026, 11, 10),
        category="Еда дома",
        comment="#кредитка_альфа",
        source="test",
    )
    return operation


async def _repay(card: dict, amount: str = "1000") -> dict:
    operation, _ = await queries.post_card_operation(
        debt_id=card["id"],
        effect="repayment",
        amount=Decimal(amount),
        op_date=date(2026, 11, 12),
        category=None,
        comment="Погашение #кредитка_альфа",
        source="test",
    )
    return operation


async def _loan_payment(
    *, op_date: date = date(2026, 11, 10), amount: str = "100",
    principal: str = "75",
) -> tuple[dict, int]:
    debt = await queries.insert_debt(
        creditor="Банк",
        principal=Decimal("1000"),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
    )
    operation_id = await queries.insert_operation(
        op_date=op_date,
        type_="расход",
        amount=Decimal(amount),
        category="Финансовые обязательства",
        comment="Платёж по кредиту",
        account=None,
        source="test",
        needs_review=False,
    )
    await queries.record_debt_payment(
        debt["id"],
        operation_id,
        op_date,
        Decimal(amount),
        principal_amount=Decimal(principal),
    )
    return debt, operation_id


async def test_card_purchase_amount_edit_updates_debt_payment_and_reports(
    sqlite_database,
):
    card = await _card()
    operation = await _purchase(card)

    updated = await queries.patch_operation(
        operation["id"], {"amount": Decimal("2500")}
    )
    repeated = await queries.patch_operation(
        operation["id"], {"amount": Decimal("2500")}
    )
    assert updated["amount"] == Decimal("2500.00")
    assert repeated["amount"] == Decimal("2500.00")

    # Та же правка из бота (update_operation) не должна применить сумму дважды.
    edit = {
        "op_date": date(2026, 11, 10),
        "type": "расход",
        "amount": Decimal("2600"),
        "category": "Еда дома",
        "comment": "#кредитка_альфа",
        "account": None,
        "transfer_direction": None,
        "needs_review": False,
    }
    await queries.update_operation(operation["id"], edit)
    await queries.update_operation(operation["id"], edit)
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2600.00")
    await queries.patch_operation(operation["id"], {"amount": Decimal("2500")})

    stored = await queries.get_operation(operation["id"])
    assert stored["amount"] == Decimal("2500.00")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2500.00")
    history = await queries.debt_history(card["id"])
    assert len(history) == 1
    assert history[0]["amount"] == Decimal("2500.00")
    assert history[0]["card_effect"] == "purchase"
    month = await queries.totals(*NOV)
    assert month["expense"] == Decimal("0.00")
    assert month["card_purchase"] == Decimal("2500.00")
    assert await _cash() == Decimal("10000.00")


async def test_card_purchase_date_moves_between_periods_without_touching_debt(
    sqlite_database,
):
    card = await _card()
    operation = await _purchase(card)

    await queries.patch_operation(operation["id"], {"op_date": date(2026, 12, 5)})
    await queries.patch_operation(operation["id"], {"op_date": date(2026, 12, 5)})

    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000.00")
    assert await queries.totals(*NOV) == {
        "expense": Decimal("0.00"),
        "card_purchase": Decimal("0.00"),
        "income": Decimal("0.00"),
        "transfer_in": Decimal("0.00"),
        "transfer_out": Decimal("0.00"),
    }
    december = await queries.totals(*DEC)
    assert december["expense"] == Decimal("0.00")
    assert december["card_purchase"] == Decimal("3000.00")
    history = await queries.debt_history(card["id"])
    assert len(history) == 1
    assert history[0]["pay_date"] == date(2026, 12, 5)


async def test_card_repayment_date_moves_between_periods_and_cash(
    sqlite_database,
):
    card = await _card()
    await _purchase(card)
    repayment = await _repay(card, "1000")

    await queries.patch_operation(repayment["id"], {"op_date": date(2026, 12, 5)})
    await queries.patch_operation(repayment["id"], {"op_date": date(2026, 12, 5)})

    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")
    assert await _cash() == Decimal("9000.00")
    november = await queries.totals(*NOV)
    assert november["expense"] == Decimal("0.00")
    assert november["card_purchase"] == Decimal("3000.00")
    assert november["transfer_out"] == Decimal("0.00")
    december = await queries.totals(*DEC)
    assert december["expense"] == Decimal("1000.00")
    assert december["transfer_out"] == Decimal("0.00")
    history = {
        item["card_effect"]: item for item in await queries.debt_history(card["id"])
    }
    assert history["repayment"]["pay_date"] == date(2026, 12, 5)


async def test_card_type_change_is_rejected_without_partial_update(
    sqlite_database,
):
    card = await _card()
    purchase = await _purchase(card)
    repayment = await _repay(card, "1000")

    for operation, new_type in ((purchase, "доход"), (repayment, "доход")):
        with pytest.raises(queries.DebtPaymentError):
            await queries.patch_operation(operation["id"], {"type": new_type})
        assert (await queries.get_operation(operation["id"]))["type"] == operation["type"]
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")

    with pytest.raises(queries.DebtPaymentError):
        await queries.update_operation(purchase["id"], {
            "type": "перевод", "amount": Decimal("9999"),
        })
    assert (await queries.get_operation(purchase["id"]))["type"] == "расход"
    assert (await queries.get_operation(purchase["id"]))["amount"] == Decimal("3000.00")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")


async def test_card_repayment_amount_above_debt_is_rejected_atomically(
    sqlite_database,
):
    card = await _card()
    await _purchase(card)
    repayment = await _repay(card, "1000")

    await queries.patch_operation(repayment["id"], {"amount": Decimal("1500")})
    await queries.patch_operation(repayment["id"], {"amount": Decimal("1500")})
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1500.00")
    history = await queries.debt_history(card["id"])
    assert sorted(item["amount"] for item in history) == [
        Decimal("1500.00"), Decimal("3000.00"),
    ]

    await queries.patch_operation(repayment["id"], {"amount": Decimal("1000")})
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")

    with pytest.raises(queries.DebtPaymentError):
        await queries.patch_operation(
            repayment["id"], {"amount": Decimal("4000")}
        )

    stored = await queries.get_operation(repayment["id"])
    assert stored["amount"] == Decimal("1000.00")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")
    history = await queries.debt_history(card["id"])
    assert sorted(item["amount"] for item in history) == [
        Decimal("1000.00"), Decimal("3000.00"),
    ]


async def test_card_delete_restore_adjust_debt_and_cash_once(sqlite_database):
    card = await _card()
    purchase = await _purchase(card)
    repayment = await _repay(card, "1000")
    assert await _cash() == Decimal("9000.00")

    await queries.soft_delete_operation(repayment["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000.00")
    assert await _cash() == Decimal("10000.00")
    assert len(await queries.debt_history(card["id"])) == 1
    assert await queries.soft_delete_operation(repayment["id"]) is None
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000.00")

    await queries.restore_operation(repayment["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")
    assert await _cash() == Decimal("9000.00")
    assert await queries.restore_operation(repayment["id"]) is None
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")

    # Пока погашение активно, удаление покупки увело бы долг карты в минус:
    # операция и остаток остаются прежними.
    with pytest.raises(queries.DebtPaymentError):
        await queries.soft_delete_operation(purchase["id"])
    assert await queries.get_operation(purchase["id"]) is not None
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")

    await queries.soft_delete_operation(repayment["id"])
    await queries.soft_delete_operation(purchase["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("0.00")
    assert await _cash() == Decimal("10000.00")
    assert await queries.totals(*NOV) == {
        "expense": Decimal("0.00"),
        "card_purchase": Decimal("0.00"),
        "income": Decimal("0.00"),
        "transfer_in": Decimal("0.00"),
        "transfer_out": Decimal("0.00"),
    }

    await queries.restore_operation(purchase["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000.00")
    assert await _cash() == Decimal("10000.00")

    await queries.restore_operation(repayment["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")
    assert await _cash() == Decimal("9000.00")


async def test_card_restore_uses_the_edited_movement_amount(sqlite_database):
    card = await _card()
    operation = await _purchase(card)
    await queries.patch_operation(operation["id"], {"amount": Decimal("2500")})

    await queries.soft_delete_operation(operation["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("0.00")
    assert await queries.debt_history(card["id"]) == []

    await queries.restore_operation(operation["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2500.00")
    history = await queries.debt_history(card["id"])
    assert len(history) == 1
    assert history[0]["amount"] == Decimal("2500.00")


async def test_old_card_repayment_migration_preserves_link_and_amount(sqlite_database):
    from finance_bot.database.migrations import _migrate_card_repayment_expenses

    card = await _card()
    await _purchase(card, "3000")
    repayment = await _repay(card, "1000")
    pool = connection.get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE operations SET type = 'перевод', category = NULL, "
            "transfer_direction = 'out' WHERE id = ?", repayment["id"],
        )
        await _migrate_card_repayment_expenses(conn)

    migrated = await queries.get_operation(repayment["id"])
    assert migrated["type"] == "расход"
    assert migrated["category"] == "Финансовые обязательства"
    assert migrated["transfer_direction"] is None
    assert migrated["amount"] == Decimal("1000.00")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2000.00")


async def test_linked_loan_payment_edit_date_delete_restore_and_repeat(
    sqlite_database,
):
    debt, operation_id = await _loan_payment()

    unchanged_type = await queries.patch_operation(operation_id, {"type": "расход"})
    assert unchanged_type is not None
    assert unchanged_type["type"] == "расход"

    # Правка из бота идёт через update_operation, из TMA — через patch_operation.
    await queries.update_operation(operation_id, {
        "op_date": date(2026, 11, 10),
        "type": "расход",
        "amount": Decimal("120"),
        "category": "Финансовые обязательства",
        "comment": "Платёж по кредиту",
        "account": None,
        "transfer_direction": None,
        "needs_review": False,
    })
    await queries.patch_operation(operation_id, {"amount": Decimal("120")})
    assert (await queries.get_operation(operation_id))["amount"] == Decimal("120.00")
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
    history = await queries.debt_history(debt["id"])
    assert len(history) == 1
    assert history[0]["amount"] == Decimal("120.00")
    assert history[0]["principal_amount"] == Decimal("75.00")
    assert (await queries.totals(*NOV))["expense"] == Decimal("120.00")

    await queries.patch_operation(operation_id, {"op_date": date(2026, 12, 5)})
    await queries.patch_operation(operation_id, {"op_date": date(2026, 12, 5)})
    history = await queries.debt_history(debt["id"])
    assert history[0]["pay_date"] == date(2026, 12, 5)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
    assert (await queries.totals(*NOV))["expense"] == Decimal("0.00")
    assert (await queries.totals(*DEC))["expense"] == Decimal("120.00")

    await queries.soft_delete_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")
    assert await queries.debt_history(debt["id"]) == []
    assert await queries.soft_delete_operation(operation_id) is None
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")

    await queries.restore_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
    assert len(await queries.debt_history(debt["id"])) == 1
    assert await queries.restore_operation(operation_id) is None
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")


async def test_linked_loan_payment_without_principal_breakdown_keeps_balance(
    sqlite_database,
):
    debt = await queries.insert_debt(
        creditor="Банк без разбивки",
        principal=Decimal("1000"),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
    )
    operation_id = await queries.insert_operation(
        op_date=date(2026, 11, 10),
        type_="расход",
        amount=Decimal("100"),
        category="Финансовые обязательства",
        comment="Платёж по кредиту",
        account=None,
        source="test",
        needs_review=False,
    )
    await queries.record_debt_payment(
        debt["id"], operation_id, date(2026, 11, 10), Decimal("100")
    )
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")

    await queries.patch_operation(operation_id, {"amount": Decimal("120")})
    await queries.patch_operation(operation_id, {"amount": Decimal("120")})
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")
    history = await queries.debt_history(debt["id"])
    assert history[0]["amount"] == Decimal("120.00")
    assert history[0]["principal_amount"] is None

    await queries.soft_delete_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")
    assert await queries.debt_history(debt["id"]) == []

    await queries.restore_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")
    assert (await queries.debt_history(debt["id"]))[0]["amount"] == Decimal("120.00")


async def test_linked_loan_payment_type_change_is_rejected_atomically(
    sqlite_database,
):
    debt, operation_id = await _loan_payment()

    for change in (
        {"type": "доход"},
        {"type": "перевод"},
        {"type": "доход", "amount": Decimal("120")},
    ):
        with pytest.raises(queries.DebtPaymentError):
            await queries.patch_operation(operation_id, change)
        stored = await queries.get_operation(operation_id)
        assert stored["type"] == "расход"
        assert stored["amount"] == Decimal("100.00")
        assert stored["category"] == "Финансовые обязательства"
        assert stored["transfer_direction"] is None
        assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
        assert len(await queries.debt_history(debt["id"])) == 1
        assert (await queries.totals(*NOV))["expense"] == Decimal("100.00")

    with pytest.raises(queries.DebtPaymentError):
        await queries.update_operation(operation_id, {
            "type": "перевод", "amount": Decimal("120"),
        })
    assert (await queries.get_operation(operation_id))["type"] == "расход"
    assert (await queries.get_operation(operation_id))["amount"] == Decimal("100.00")
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")


async def test_type_change_of_unlinked_operation_is_still_allowed(sqlite_database):
    operation_id = await queries.insert_operation(
        op_date=date(2026, 11, 10),
        type_="расход",
        amount=Decimal("100"),
        category="Прочее",
        comment="обычная операция",
        account=None,
        source="test",
        needs_review=False,
    )

    updated = await queries.patch_operation(operation_id, {"type": "доход"})
    assert updated is not None
    assert updated["type"] == "доход"

    await queries.update_operation(operation_id, {"type": "расход"})
    assert (await queries.get_operation(operation_id))["type"] == "расход"


async def test_api_card_create_is_idempotent_and_type_change_is_409(
    sqlite_database,
):
    await _set_anchor()
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        card_response = await client.post("/api/debts", json={
            "kind": "credit_card",
            "creditor": "Альфа",
            "card_tag": "альфа",
            "principal": "0.00",
        })
        assert card_response.status == 201
        card = await card_response.json()

        payload = {
            "type": "расход",
            "amount": "3000.00",
            "category": "Еда дома",
            "op_date": "2026-11-10",
            "comment": "#кредитка_альфа",
        }
        first = await client.post(
            "/api/operations", json=payload,
            headers={"Idempotency-Key": "card-purchase"},
        )
        repeated = await client.post(
            "/api/operations", json=payload,
            headers={"Idempotency-Key": "card-purchase"},
        )
        assert first.status == repeated.status == 201
        assert (await first.json())["id"] == (await repeated.json())["id"]

        operation_id = (await first.json())["id"]
        rejected = await client.patch(
            f"/api/operations/{operation_id}", json={"type": "доход"}
        )
        assert rejected.status == 409
        assert (await queries.get_operation(operation_id))["type"] == "расход"
        debt = await client.get("/api/debts")
        assert (await debt.json())["items"][0]["balance"] == "3000.00"
        assert len(await queries.list_operations()) == 1
        assert card["balance"] == "0.00"
    finally:
        await client.close()


async def test_api_linked_loan_payment_type_change_is_409(sqlite_database):
    debt, operation_id = await _loan_payment()
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        rejected = await client.patch(
            f"/api/operations/{operation_id}", json={"type": "доход"}
        )
        assert rejected.status == 409
        stored = await queries.get_operation(operation_id)
        assert stored["type"] == "расход"
        assert stored["amount"] == Decimal("100.00")
        assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
        history = await queries.debt_history(debt["id"])
        assert len(history) == 1
        assert history[0]["amount"] == Decimal("100.00")
    finally:
        await client.close()
