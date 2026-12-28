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

async def _set_anchor_amount(amount: str) -> None:
    await balance_service.set_anchor(
        Decimal(amount),
        date(2026, 11, 1),
        datetime(2026, 11, 1, tzinfo=timezone.utc),
    )


async def _advance_debt(
    *,
    direction: str = "owed_to_me",
    principal: str = "5000",
    opened_at: date = date(2026, 11, 5),
    cash_effect: str = "movement",
    idempotency_key: str | None = None,
) -> dict:
    return await queries.insert_personal_debt(
        person="Анна",
        direction=direction,
        principal=Decimal(principal),
        opened_at=opened_at,
        due_date=None,
        comment=None,
        operation_id=None,
        cash_effect=cash_effect,
        idempotency_key=idempotency_key,
    )


async def test_personal_debt_advance_is_outgoing_debt_transfer(sqlite_database):
    await _set_anchor_amount("20000")
    debt = await _advance_debt()

    assert debt["principal"] == Decimal("5000.00")
    assert debt["balance"] == Decimal("5000.00")
    assert debt["operation_id"] is not None
    history = await queries.personal_debt_history(debt["id"])
    assert len(history) == 1
    advance = history[0]
    assert advance["kind"] == "advance"
    assert advance["direction"] == "out"
    assert advance["amount"] == Decimal("5000.00")
    assert advance["pay_date"] == date(2026, 11, 5)
    assert advance["cash_effect"] == "movement"
    operation = await queries.get_operation(debt["operation_id"])
    assert operation is not None
    assert operation["type"] == "перевод"
    assert operation["transfer_direction"] == "out"
    assert operation["amount"] == Decimal("5000.00")
    assert operation["op_date"] == date(2026, 11, 5)
    assert operation["comment"] == "Выдача долга: Анна"
    assert operation["source"] == "tma-долг"
    assert await queries.operation_links(operation["id"]) == ["личный долг"]
    assert await _cash() == Decimal("15000.00")
    assert await queries.totals(*NOV) == {
        "expense": Decimal("0.00"),
        "card_purchase": Decimal("0.00"),
        "income": Decimal("0.00"),
        "transfer_in": Decimal("0.00"),
        "transfer_out": Decimal("0.00"),
    }


async def test_personal_debt_return_is_incoming_debt_transfer(sqlite_database):
    await _set_anchor_amount("20000")
    debt = await _advance_debt()
    updated = await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 6), Decimal("1500"), "return-key-1"
    )
    assert updated["balance"] == Decimal("3500.00")
    assert updated["principal"] == Decimal("5000.00")
    assert updated["status"] == "open"
    history = await queries.personal_debt_history(debt["id"])
    assert [item["kind"] for item in history] == ["payment", "advance"]
    payment = history[0]
    assert payment["direction"] == "in"
    assert payment["amount"] == Decimal("1500.00")
    assert payment["pay_date"] == date(2026, 11, 6)
    operation = await queries.get_operation(payment["operation_id"])
    assert operation is not None
    assert operation["type"] == "перевод"
    assert operation["transfer_direction"] == "in"
    assert operation["comment"] == "Возврат долга: Анна"
    assert await _cash() == Decimal("16500.00")
    totals = await queries.totals(*NOV)
    assert totals["income"] == Decimal("0.00")
    assert totals["expense"] == Decimal("0.00")
    assert totals["transfer_in"] == Decimal("0.00")
    assert totals["transfer_out"] == Decimal("0.00")


async def test_personal_debt_reverse_direction_uses_incoming_advance_and_outgoing_return(
    sqlite_database,
):
    await _set_anchor_amount("20000")
    debt = await _advance_debt(direction="i_owe", principal="5000")
    assert await _cash() == Decimal("25000.00")
    advance = (await queries.personal_debt_history(debt["id"]))[0]
    assert advance["kind"] == "advance"
    assert advance["direction"] == "in"
    advance_operation = await queries.get_operation(advance["operation_id"])
    assert advance_operation is not None
    assert advance_operation["transfer_direction"] == "in"

    updated = await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 6), Decimal("1500"), "reverse-key-1"
    )
    assert updated["balance"] == Decimal("3500.00")
    assert await _cash() == Decimal("23500.00")
    payment = (await queries.personal_debt_history(debt["id"]))[0]
    assert payment["kind"] == "payment"
    assert payment["direction"] == "out"
    payment_operation = await queries.get_operation(payment["operation_id"])
    assert payment_operation is not None
    assert payment_operation["transfer_direction"] == "out"
    totals = await queries.totals(*NOV)
    assert totals["income"] == Decimal("0.00")
    assert totals["expense"] == Decimal("0.00")
    assert await queries.expenses_by_category(*NOV) == []


async def test_personal_debt_ledger_keeps_advance_and_partial_return_dates(
    sqlite_database,
):
    await _set_anchor_amount("20000")
    debt = await _advance_debt(opened_at=date(2026, 11, 5))
    await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 8), Decimal("1500"), "ledger-key-1"
    )
    await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 8), Decimal("500"), "ledger-key-2"
    )
    history = await queries.personal_debt_history(debt["id"])
    view = [
        (item["kind"], item["pay_date"], item["amount"], item["direction"])
        for item in history
    ]
    assert view == [
        ("payment", date(2026, 11, 8), Decimal("500.00"), "in"),
        ("payment", date(2026, 11, 8), Decimal("1500.00"), "in"),
        ("advance", date(2026, 11, 5), Decimal("5000.00"), "out"),
    ]
    assert await queries.personal_debt_history(debt["id"]) == history
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "3000.00"
    )


async def test_debt_transfers_change_cash_not_daily_income_or_expenses(
    sqlite_database,
):
    await _set_anchor_amount("20000")
    debt = await _advance_debt()
    await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 6), Decimal("1500"), "cash-key-1"
    )
    assert await _cash() == Decimal("16500.00")
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "3500.00"
    )
    totals = await queries.totals(*NOV)
    assert totals["income"] == Decimal("0.00")
    assert totals["expense"] == Decimal("0.00")
    assert totals["transfer_in"] == Decimal("0.00")
    assert totals["transfer_out"] == Decimal("0.00")
    assert await queries.expenses_by_category(*NOV) == []
    assert await queries.income_by_category(*NOV) == []
    assert await queries.expenses_by_day(*NOV) == []
    assert await queries.income_by_day(*NOV) == []
    assert await queries.operations_totals() == {
        "total_count": 2,
        "expense": Decimal("0.00"),
        "income": Decimal("0.00"),
        "transfer": Decimal("6500.00"),
    }


async def test_duplicate_debt_transfer_does_not_apply_twice(sqlite_database):
    await _set_anchor_amount("20000")
    first = await _advance_debt(idempotency_key="create-dup-key-1")
    repeated = await _advance_debt(idempotency_key="create-dup-key-1")
    assert repeated["id"] == first["id"]
    assert repeated["balance"] == Decimal("5000.00")
    assert len(await queries.list_personal_debts()) == 1
    assert len(await queries.list_operations()) == 1
    assert len(await queries.personal_debt_history(first["id"])) == 1

    advance_one = await queries.create_personal_debt_advance(
        first["id"], date(2026, 11, 6), Decimal("500"), "advance-dup-key-1"
    )
    advance_two = await queries.create_personal_debt_advance(
        first["id"], date(2026, 11, 6), Decimal("500"), "advance-dup-key-1"
    )
    assert advance_one["balance"] == advance_two["balance"] == Decimal("5500.00")
    assert len(await queries.list_operations()) == 2
    assert len(await queries.personal_debt_history(first["id"])) == 2

    payment_one = await queries.create_personal_debt_payment(
        first["id"], date(2026, 11, 7), Decimal("300"), "payment-dup-key-1"
    )
    payment_two = await queries.create_personal_debt_payment(
        first["id"], date(2026, 11, 7), Decimal("300"), "payment-dup-key-1"
    )
    assert payment_one["balance"] == payment_two["balance"] == Decimal("5200.00")
    assert len(await queries.list_operations()) == 3
    assert len(await queries.personal_debt_history(first["id"])) == 3

    import asyncio

    concurrent = await asyncio.gather(*[
        queries.create_personal_debt_payment(
            first["id"], date(2026, 11, 8), Decimal("100"), "concurrent-key-1"
        )
        for _ in range(3)
    ])
    assert {item["balance"] for item in concurrent} == {Decimal("5100.00")}
    assert len(await queries.list_operations()) == 4
    assert len(await queries.personal_debt_history(first["id"])) == 4


async def test_personal_debt_edit_void_restore_syncs_ledger_and_balance(
    sqlite_database,
):
    await _set_anchor_amount("20000")
    debt = await _advance_debt()
    await queries.create_personal_debt_payment(
        debt["id"], date(2026, 11, 6), Decimal("1500"), "edit-key-1"
    )
    history = await queries.personal_debt_history(debt["id"])
    payment = next(item for item in history if item["kind"] == "payment")
    advance = next(item for item in history if item["kind"] == "advance")
    payment_op = payment["operation_id"]
    advance_op = advance["operation_id"]
    assert payment_op is not None and advance_op is not None

    await queries.update_operation(payment_op, {"amount": Decimal("2000")})
    await queries.update_operation(payment_op, {"amount": Decimal("2000")})
    debt_now = await queries.get_personal_debt(debt["id"])
    assert debt_now["balance"] == Decimal("3000.00")
    assert (await queries.get_operation(payment_op))["amount"] == Decimal("2000.00")
    assert await _cash() == Decimal("17000.00")

    await queries.patch_operation(payment_op, {"op_date": date(2026, 12, 5)})
    updated_payment = await queries.personal_debt_history(debt["id"])
    payment_row = next(
        item for item in updated_payment if item["kind"] == "payment"
    )
    assert payment_row["pay_date"] == date(2026, 12, 5)
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "3000.00"
    )

    await queries.patch_operation(advance_op, {"amount": Decimal("4500")})
    debt_now = await queries.get_personal_debt(debt["id"])
    assert debt_now["principal"] == Decimal("4500.00")
    assert debt_now["balance"] == Decimal("2500.00")
    assert await _cash() == Decimal("17500.00")

    for change in (
        {"amount": Decimal("5000")},
        {"type": "доход"},
        {"transfer_direction": "out"},
    ):
        with pytest.raises(queries.DebtPaymentError):
            await queries.patch_operation(payment_op, change)
        stored = await queries.get_operation(payment_op)
        assert stored["amount"] == Decimal("2000.00")
        assert stored["type"] == "перевод"
        assert stored["transfer_direction"] == "in"
        assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
            "2500.00"
        )

    with pytest.raises(queries.DebtPaymentError):
        await queries.patch_operation(advance_op, {"amount": Decimal("1500")})
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "2500.00"
    )
    assert [item["kind"] for item in await queries.personal_debt_history(debt["id"])] == [
        "payment", "advance",
    ]

    await queries.soft_delete_operation(payment_op)
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "4500.00"
    )
    assert [item["kind"] for item in await queries.personal_debt_history(debt["id"])] == [
        "advance",
    ]
    assert await queries.soft_delete_operation(payment_op) is None
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "4500.00"
    )
    await queries.restore_operation(payment_op)
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "2500.00"
    )
    assert await queries.restore_operation(payment_op) is None
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "2500.00"
    )

    with pytest.raises(queries.DebtPaymentError):
        await queries.soft_delete_operation(advance_op)
    assert await queries.get_operation(advance_op) is not None
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "2500.00"
    )

    await queries.soft_delete_operation(payment_op)
    await queries.soft_delete_operation(advance_op)
    closed = await queries.get_personal_debt(debt["id"])
    assert closed["balance"] == Decimal("0.00")
    assert closed["principal"] == Decimal("0.00")
    assert closed["status"] == "closed"
    assert await queries.personal_debt_history(debt["id"]) == []
    with pytest.raises(queries.DebtPaymentError):
        await queries.create_personal_debt_payment(
            debt["id"], date(2026, 12, 6), Decimal("10"), "closed-pay-key"
        )
    with pytest.raises(queries.DebtPaymentError):
        await queries.create_personal_debt_advance(
            debt["id"], date(2026, 12, 6), Decimal("10"), "closed-adv-key"
        )

    with pytest.raises(queries.DebtPaymentError):
        await queries.restore_operation(payment_op)
    deleted = await queries.get_operation(payment_op, include_deleted=True)
    assert deleted is not None and deleted["deleted_at"] is not None
    assert await queries.personal_debt_history(debt["id"]) == []

    await queries.restore_operation(advance_op)
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "4500.00"
    )
    await queries.restore_operation(payment_op)
    restored = await queries.get_personal_debt(debt["id"])
    assert restored["principal"] == Decimal("4500.00")
    assert restored["balance"] == Decimal("2500.00")
    assert restored["status"] == "open"
    assert await _cash() == Decimal("17500.00")


async def test_personal_debt_boundaries_reject_atomically(sqlite_database):
    await _set_anchor_amount("20000")
    debt = await _advance_debt()
    before_operations = await queries.list_operations()
    before_history = await queries.personal_debt_history(debt["id"])

    for operation in (
        lambda: queries.create_personal_debt_payment(
            debt["id"], date(2026, 11, 6), Decimal("0"), "zero-pay-key"
        ),
        lambda: queries.create_personal_debt_payment(
            debt["id"], date(2026, 11, 6), Decimal("-1"), "neg-pay-key"
        ),
        lambda: queries.create_personal_debt_payment(
            debt["id"], date(2026, 11, 6), Decimal("5000.01"), "over-pay-key"
        ),
        lambda: queries.create_personal_debt_advance(
            debt["id"], date(2026, 11, 6), Decimal("0"), "zero-adv-key"
        ),
        lambda: queries.create_personal_debt_advance(
            debt["id"], date(2026, 11, 6), Decimal("-5"), "neg-adv-key"
        ),
        lambda: queries.insert_personal_debt(
            person="Анна", direction="owed_to_me", principal=Decimal("0"),
            opened_at=date(2026, 11, 6), due_date=None, comment=None,
            operation_id=None, cash_effect="movement",
        ),
    ):
        with pytest.raises(queries.DebtPaymentError):
            await operation()
    assert await queries.list_operations() == before_operations
    assert await queries.personal_debt_history(debt["id"]) == before_history
    assert len(await queries.list_personal_debts()) == 1

    await queries.set_personal_debt_archived(debt["id"], True)
    with pytest.raises(queries.DebtPaymentError):
        await queries.create_personal_debt_payment(
            debt["id"], date(2026, 11, 6), Decimal("10"), "arch-pay-key"
        )
    with pytest.raises(queries.DebtPaymentError):
        await queries.create_personal_debt_advance(
            debt["id"], date(2026, 11, 6), Decimal("10"), "arch-adv-key"
        )
    assert await queries.list_operations() == before_operations
    assert await queries.personal_debt_history(debt["id"]) == before_history


async def test_api_personal_debt_ledger_advance_return_history_and_conflicts(
    sqlite_database, monkeypatch
):
    from finance_bot.api.routes import personal_debts as personal_debts_route

    today = date(2026, 11, 10)
    monkeypatch.setattr(
        personal_debts_route, "effective_today", lambda: today
    )
    await _set_anchor_amount("20000")
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        created = await client.post("/api/personal-debts", json={
            "person": "Анна",
            "direction": "owed_to_me",
            "principal": "5000",
            "opened_at": "2026-11-05",
            "idempotency_key": "api-create-key-1",
        })
        assert created.status == 201
        debt = await created.json()
        assert debt["balance"] == "5000.00"
        repeated = await client.post("/api/personal-debts", json={
            "person": "Анна",
            "direction": "owed_to_me",
            "principal": "5000",
            "opened_at": "2026-11-05",
            "idempotency_key": "api-create-key-1",
        })
        assert repeated.status == 201
        assert (await repeated.json())["id"] == debt["id"]
        assert len(await queries.list_personal_debts()) == 1
        assert len(await queries.list_operations()) == 1
        assert await _cash() == Decimal("15000.00")

        advanced = await client.post(
            f"/api/personal-debts/{debt['id']}/advance",
            json={
                "amount": "2000",
                "date": "2026-11-06",
                "idempotency_key": "api-advance-key-1",
            },
        )
        assert advanced.status == 200
        assert (await advanced.json())["balance"] == "7000.00"
        repeated_advance = await client.post(
            f"/api/personal-debts/{debt['id']}/advance",
            json={
                "amount": "2000",
                "date": "2026-11-06",
                "idempotency_key": "api-advance-key-1",
            },
        )
        assert repeated_advance.status == 200
        assert (await repeated_advance.json())["balance"] == "7000.00"
        assert await _cash() == Decimal("13000.00")
        assert len(await queries.list_operations()) == 2

        paid = await client.post(
            f"/api/personal-debts/{debt['id']}/pay",
            json={
                "amount": "1500",
                "date": "2026-11-07",
                "idempotency_key": "api-pay-key-1",
            },
        )
        assert paid.status == 200
        assert (await paid.json())["balance"] == "5500.00"
        repeated_pay = await client.post(
            f"/api/personal-debts/{debt['id']}/pay",
            json={
                "amount": "1500",
                "date": "2026-11-07",
                "idempotency_key": "api-pay-key-1",
            },
        )
        assert repeated_pay.status == 200
        assert (await repeated_pay.json())["balance"] == "5500.00"
        assert await _cash() == Decimal("14500.00")
        assert len(await queries.list_operations()) == 3

        history_response = await client.get(
            f"/api/personal-debts/{debt['id']}/payments"
        )
        assert history_response.status == 200
        history = (await history_response.json())["items"]
        assert [item["kind"] for item in history] == [
            "payment", "advance", "advance",
        ]
        assert [item["direction"] for item in history] == ["in", "out", "out"]
        assert [item["amount"] for item in history] == [
            "1500.00", "2000.00", "5000.00",
        ]
        assert [item["pay_date"] for item in history] == [
            "2026-11-07", "2026-11-06", "2026-11-05",
        ]

        for payload in (
            {"amount": "0", "date": "2026-11-08", "idempotency_key": "api-bad-0"},
            {"amount": "-10", "date": "2026-11-08", "idempotency_key": "api-bad-n"},
            {
                "amount": "10", "date": "2026-11-08",
                "idempotency_key": "api-bad-fx", "cash_effect": "cash",
            },
        ):
            bad = await client.post(
                f"/api/personal-debts/{debt['id']}/advance", json=payload
            )
            assert bad.status == 400
        overpay = await client.post(
            f"/api/personal-debts/{debt['id']}/pay",
            json={"amount": "6000", "date": "2026-11-08", "idempotency_key": "api-over"},
        )
        assert overpay.status == 409
        assert await _cash() == Decimal("14500.00")
        assert len(await queries.list_operations()) == 3

        payment_operation_id = history[0]["operation_id"]
        patched = await client.patch(
            f"/api/operations/{payment_operation_id}", json={"amount": "1000"}
        )
        assert patched.status == 200
        assert (await patched.json())["debt_related"] is True
        assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
            "6000.00"
        )
        rejected_type = await client.patch(
            f"/api/operations/{payment_operation_id}", json={"type": "доход"}
        )
        assert rejected_type.status == 409
        deleted = await client.delete(f"/api/operations/{payment_operation_id}")
        assert deleted.status == 200
        assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
            "7000.00"
        )
        restored = await client.post(
            f"/api/operations/{payment_operation_id}/restore"
        )
        assert restored.status == 200
        assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
            "6000.00"
        )
        assert await _cash() == Decimal("14000.00")

        operations_response = await client.get(
            "/api/operations", params={"type": "перевод"}
        )
        assert operations_response.status == 200
        operation_items = (await operations_response.json())["items"]
        assert len(operation_items) == 3
        assert all(item["debt_related"] is True for item in operation_items)
        assert all(item["debt_person"] == "Анна" for item in operation_items)
        assert {item["debt_kind"] for item in operation_items} == {
            "advance", "payment",
        }

        await client.post(f"/api/personal-debts/{debt['id']}/archive")
        for path, payload in (
            (
                "advance",
                {"amount": "100", "idempotency_key": "api-arch-adv"},
            ),
            ("pay", {"amount": "100", "idempotency_key": "api-arch-pay"}),
        ):
            blocked = await client.post(
                f"/api/personal-debts/{debt['id']}/{path}", json=payload
            )
            assert blocked.status == 409
        assert len(await queries.list_operations()) == 3
    finally:
        await client.close()


async def test_personal_ledger_edit_delete_and_replay_guards(sqlite_database):
    debt = await _advance_debt(idempotency_key="opening")
    other = await _advance_debt(cash_effect="already_in_balance")
    day = date(2026, 11, 6)
    amount = Decimal("1500")
    assert (await queries.get_personal_debt(other["id"]))["ledger_locked"] is False
    assert await queries.delete_personal_debt(other["id"])
    other = await _advance_debt()
    for change in (
        {"principal": amount}, {"direction": "i_owe"}, {"opened_at": day},
        {"balance": amount}, {"status": "closed"},
    ):
        with pytest.raises(queries.DebtPaymentError):
            await queries.patch_personal_debt(debt["id"], change)
    updated = await queries.patch_personal_debt(debt["id"], {"person": "Ира"})
    assert updated["person"] == "Ира"
    with pytest.raises(queries.DebtPaymentError):
        await queries.record_personal_debt_payment(
            other["id"], debt["operation_id"], debt["opened_at"], debt["principal"]
        )
    pay = queries.create_personal_debt_payment
    await pay(debt["id"], day, amount, "return-key")
    for target, value in ((other, amount), (debt, Decimal("1"))):
        with pytest.raises(queries.DebtPaymentError):
            await pay(target["id"], day, value, "return-key")
    with pytest.raises(queries.DebtPaymentError):
        await queries.create_personal_debt_advance(debt["id"], day, amount, "return-key")
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal("3500")
    await queries.soft_delete_operation(other["operation_id"])
    assert (await queries.get_personal_debt(other["id"]))["ledger_locked"] is True
    assert not await queries.delete_personal_debt(other["id"])


@pytest.mark.parametrize("principal", ["6000.00", "4000.00"])
async def test_edit_opening_keeps_unpaid_balance_and_history_in_sync(sqlite_database, principal):
    from finance_bot.services import mcp_personal_debts

    await _set_anchor_amount("20000")
    debt = await _advance_debt(cash_effect="already_in_balance")
    changes = {"principal": principal}
    preview = await mcp_personal_debts.update(
        debt["id"], changes, idempotency_key="edit-opening-key", dry_run=True
    )
    async with TestClient(TestServer(create_app(AllowAuthenticator()))) as client:
        response = await client.patch(f"/api/personal-debts/{debt['id']}", json=changes)
        assert response.status == 200
        updated = await response.json()
    assert updated["balance"] == principal
    assert preview["after"]["balance"] == principal
    with pytest.raises(queries.DebtPaymentError, match="остаток"):
        await queries.patch_personal_debt(debt["id"], {"principal": Decimal("7000")})
    opening, = await queries.personal_debt_history(debt["id"])
    assert opening["amount"] == Decimal(principal)
    assert await _cash() == Decimal("20000")


async def test_cancelled_personal_transfer_cannot_be_confirmed_by_replay(sqlite_database):
    debt = await _advance_debt(idempotency_key="opening")
    args = (debt["id"], date(2026, 11, 6), Decimal("1500"), "return-key")
    await queries.create_personal_debt_payment(*args)
    payment, opening = await queries.personal_debt_history(debt["id"])
    await queries.soft_delete_operation(payment["operation_id"])
    with pytest.raises(queries.DebtPaymentError, match="отмен"):
        await queries.create_personal_debt_payment(*args)
    await queries.soft_delete_operation(opening["operation_id"])
    with pytest.raises(queries.DebtPaymentError, match="отмен"):
        await _advance_debt(idempotency_key="opening")
    assert await queries.personal_debt_history(debt["id"]) == []
