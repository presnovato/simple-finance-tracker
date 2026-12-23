"""Loan next_payment_date recalculates after linked payment changes."""

from datetime import date
from decimal import Decimal

from finance_bot.database import connection, queries
from finance_bot.database.queries.cards import _release_linked_credit_payments


async def _debt(next_date: date, principal: str = "1000") -> dict:
    return await queries.insert_debt(
        creditor="Bank",
        principal=Decimal(principal),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
        next_payment_date=next_date,
    )


async def _linked_payment(
    debt_id: int,
    pay_date: date,
    *,
    amount: str = "100",
    payment_type: str = "regular",
) -> int:
    operation_id = await queries.insert_operation(
        op_date=pay_date,
        type_="расход",
        amount=Decimal(amount),
        category="Финансовые обязательства",
        comment="Платёж по кредиту",
        account=None,
        source="test",
        needs_review=False,
    )
    await queries.record_debt_payment(
        debt_id,
        operation_id,
        pay_date,
        Decimal(amount),
        payment_type=payment_type,
        principal_amount=Decimal("50"),
    )
    return operation_id


async def _unlink(operation_id: int) -> None:
    pool = connection.get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await _release_linked_credit_payments(conn, operation_id, void=False)


async def test_soft_delete_and_restore_multiple_payments_rebuild_schedule(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    first = await _linked_payment(debt["id"], date(2026, 8, 15))
    second = await _linked_payment(debt["id"], date(2026, 9, 15))
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )

    await queries.soft_delete_operation(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )
    await queries.restore_operation(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )

    await queries.soft_delete_operation(first)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )
    await queries.restore_operation(first)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )

    await queries.soft_delete_operation(first)
    await queries.soft_delete_operation(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 8, 15
    )


async def test_unlink_rebuilds_schedule_and_keeps_anchor_when_all_deleted(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    first = await _linked_payment(debt["id"], date(2026, 8, 15))
    second = await _linked_payment(debt["id"], date(2026, 9, 15))
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )

    await _unlink(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )
    await _unlink(first)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 8, 15
    )


async def test_date_edit_of_early_payment_changes_schedule_within_multiple_payments(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    early = await _linked_payment(
        debt["id"], date(2026, 8, 1), payment_type="early"
    )
    regular = await _linked_payment(debt["id"], date(2026, 9, 15))
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )

    await queries.patch_operation(early, {"op_date": date(2026, 8, 20)})
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )
    await queries.patch_operation(early, {"op_date": date(2026, 8, 1)})
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 15
    )
    assert regular  # regular payment remains active and counted


async def test_month_end_payment_day_is_preserved_across_rebuilds(
    sqlite_database,
):
    debt = await _debt(date(2026, 1, 31))
    first = await _linked_payment(debt["id"], date(2026, 1, 31))
    second = await _linked_payment(debt["id"], date(2026, 2, 28))
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 3, 31
    )

    await queries.soft_delete_operation(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 2, 28
    )
    await queries.restore_operation(second)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 3, 31
    )

    await queries.soft_delete_operation(first)
    assert (await queries.get_debt(debt["id"]))["payment_day"] == 31
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 2, 28
    )
    await queries.restore_operation(first)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 3, 31
    )


async def test_manual_override_survives_delete_restore_edit_and_unlink(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    op_id = await _linked_payment(debt["id"], date(2026, 8, 15))
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )

    patched = await queries.patch_debt(
        debt["id"], {"next_payment_date": date(2026, 10, 20)}
    )
    assert patched is not None
    assert patched["next_payment_date"] == date(2026, 10, 20)
    assert patched["payment_day"] == 20
    assert (await queries.get_debt(debt["id"]))["schedule_manual"] == 1

    await queries.soft_delete_operation(op_id)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 20
    )
    await queries.restore_operation(op_id)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 20
    )
    await queries.patch_operation(op_id, {"op_date": date(2026, 9, 1)})
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 20
    )
    await _unlink(op_id)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 20
    )


async def test_create_debt_payment_path_and_early_on_due_date_rule(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    early_result = await queries.create_debt_payment(
        debt["id"],
        date(2026, 8, 20),
        Decimal("100"),
        "early-on-due-key",
        payment_type="early",
        principal_amount=Decimal("50"),
    )
    assert early_result is not None
    assert early_result["next_payment_date"] == date(2026, 8, 15)

    regular = await queries.create_debt_payment(
        debt["id"],
        date(2026, 8, 15),
        Decimal("100"),
        "regular-after-early-key",
        principal_amount=Decimal("50"),
    )
    assert regular is not None
    assert regular["next_payment_date"] == date(2026, 9, 15)
    operation_id = (await queries.debt_history(debt["id"]))[-1]["operation_id"]
    await queries.soft_delete_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 8, 15
    )
    await queries.restore_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 9, 15
    )


async def test_new_payment_after_manual_override_restarts_schedule_from_override(
    sqlite_database,
):
    debt = await _debt(date(2026, 8, 15))
    old = await _linked_payment(debt["id"], date(2026, 8, 15))
    await queries.patch_debt(
        debt["id"], {"next_payment_date": date(2026, 10, 20)}
    )

    new = await _linked_payment(debt["id"], date(2026, 11, 1))
    current = await queries.get_debt(debt["id"])
    assert current["next_payment_date"] == date(2026, 11, 20)
    assert current["schedule_manual"] == 0

    await queries.soft_delete_operation(new)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 10, 20
    )
    await queries.restore_operation(new)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 11, 20
    )
    await queries.soft_delete_operation(old)
    assert (await queries.get_debt(debt["id"]))["next_payment_date"] == date(
        2026, 11, 20
    )
