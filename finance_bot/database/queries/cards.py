"""Credit-card purchase and repayment accounting."""

import json
from datetime import date
from decimal import Decimal

from finance_bot.database.connection import get_pool

from ._common import _row, _transaction, to_cents
from .debts import DebtPaymentError


def _card_balance_after(balance: int, effect: str, old_cents: int, new_cents: int) -> int:
    if effect == "purchase":
        return balance - old_cents + new_cents
    if effect == "repayment":
        return balance + old_cents - new_cents
    raise DebtPaymentError("неизвестный эффект кредитной карты")


async def _set_card_balance(conn, debt_id: int, new_balance: int) -> None:
    if new_balance < 0:
        raise DebtPaymentError("погашение больше текущего долга карты")
    updated = await conn.fetchrow(
        """
        UPDATE debts SET balance = ?, status = 'active'
        WHERE id = ? AND kind = 'credit_card'
        RETURNING id
        """,
        new_balance,
        debt_id,
    )
    if updated is None:
        raise DebtPaymentError("кредитная карта не найдена")


async def _card_movement(conn, operation_id: int) -> dict | None:
    return await conn.fetchrow(
        """
        SELECT id, debt_id, effect, amount, voided
        FROM card_movements WHERE operation_id = ?
        """,
        operation_id,
    )


async def _release_card_movement(conn, operation_id: int) -> None:
    movement = await _card_movement(conn, operation_id)
    if movement is None or movement["voided"]:
        return
    debt = await conn.fetchrow(
        "SELECT balance FROM debts WHERE id = ?", movement["debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("кредитная карта не найдена")
    new_balance = _card_balance_after(
        int(debt["balance"]), movement["effect"], int(movement["amount"]), 0
    )
    await _set_card_balance(conn, movement["debt_id"], new_balance)
    await conn.execute(
        "UPDATE card_movements SET voided = 1 WHERE id = ?", movement["id"]
    )


async def _reapply_card_movement(conn, operation_id: int) -> None:
    movement = await _card_movement(conn, operation_id)
    if movement is None or not movement["voided"]:
        return
    debt = await conn.fetchrow(
        "SELECT balance FROM debts WHERE id = ?", movement["debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("кредитная карта не найдена")
    new_balance = _card_balance_after(
        int(debt["balance"]), movement["effect"], 0, int(movement["amount"])
    )
    await _set_card_balance(conn, movement["debt_id"], new_balance)
    await conn.execute(
        "UPDATE card_movements SET voided = 0 WHERE id = ?", movement["id"]
    )


async def _sync_card_movement(conn, operation_id: int, updates: dict) -> None:
    if not ({"amount", "type", "transfer_direction"} & updates.keys()):
        return
    movement = await _card_movement(conn, operation_id)
    if movement is None or movement["voided"]:
        return
    if "type" in updates:
        expected = "расход"
        if updates["type"] != expected:
            raise DebtPaymentError("нельзя сменить тип операции кредитной карты")
    if (
        movement["effect"] == "repayment"
        and updates.get("transfer_direction") not in (None, "out")
    ):
        raise DebtPaymentError("погашение карты должно уменьшать остаток своих денег")
    if "amount" not in updates:
        return
    new_cents = to_cents(updates["amount"])
    if new_cents <= 0:
        raise DebtPaymentError("сумма должна быть больше нуля")
    debt = await conn.fetchrow(
        "SELECT balance FROM debts WHERE id = ?", movement["debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("кредитная карта не найдена")
    new_balance = _card_balance_after(
        int(debt["balance"]), movement["effect"], int(movement["amount"]), new_cents
    )
    await _set_card_balance(conn, movement["debt_id"], new_balance)
    await conn.execute(
        "UPDATE card_movements SET amount = ? WHERE id = ?",
        new_cents,
        movement["id"],
    )


async def find_credit_card(tag: str) -> dict | None:
    row = await get_pool().fetchrow(
        """
        SELECT * FROM debts
        WHERE kind = 'credit_card' AND card_tag = ?
          AND status = 'active' AND archived = 0
        """,
        tag,
    )
    return _row(row) if row else None


async def card_annotations(operation_ids: list[int]) -> dict[int, dict]:
    if not operation_ids:
        return {}
    placeholders = ", ".join("?" for _ in operation_ids)
    rows = await get_pool().fetch(
        f"""
        SELECT m.operation_id, m.effect, d.card_tag, d.creditor
        FROM card_movements m
        JOIN debts d ON d.id = m.debt_id
        WHERE m.operation_id IN ({placeholders})
        """,
        *operation_ids,
    )
    return {
        int(row["operation_id"]): {
            "card_effect": row["effect"],
            "card_tag": row["card_tag"],
            "card_label": row["creditor"],
        }
        for row in rows
    }


async def post_card_operation(
    *,
    debt_id: int,
    effect: str,
    amount: Decimal,
    op_date: date,
    category: str | None,
    comment: str | None,
    source: str,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
    source_item_index: int = 0,
    idempotency_key: str | None = None,
) -> tuple[dict, bool]:
    """Атомарно пишет операцию и двигает долг карты. Повтор апдейта не двигает долг."""
    if effect not in {"purchase", "repayment"}:
        raise DebtPaymentError("неизвестный эффект кредитной карты")
    if amount <= 0:
        raise DebtPaymentError("сумма должна быть больше нуля")
    amount_cents = to_cents(amount)
    stored_key = (
        f"card-operation:{idempotency_key}" if idempotency_key else None
    )
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            if stored_key is not None:
                stored = await conn.fetchrow(
                    "SELECT response_json FROM api_idempotency WHERE key = ?",
                    stored_key,
                )
                if stored is not None:
                    try:
                        replay = json.loads(stored["response_json"] or "{}")
                    except (TypeError, json.JSONDecodeError):
                        replay = None
                    if not isinstance(replay, dict) or (
                        replay.get("debt_id") != debt_id
                        or replay.get("effect") != effect
                        or replay.get("amount") != amount_cents
                        or replay.get("op_date") != op_date.isoformat()
                    ):
                        raise DebtPaymentError(
                            "ключ идемпотентности уже использован для другой операции"
                        )
                    operation = await conn.fetchrow(
                        "SELECT * FROM operations WHERE id = ?",
                        replay.get("operation_id"),
                    )
                    if operation is None or operation["deleted_at"] is not None:
                        raise DebtPaymentError("эта операция уже отменена")
                    result = _row(operation)
                    card_info = await conn.fetchrow(
                        "SELECT creditor, card_tag FROM debts WHERE id = ?",
                        debt_id,
                    )
                    if card_info is not None:
                        result["card_effect"] = effect
                        result["card_tag"] = card_info["card_tag"]
                        result["card_label"] = card_info["creditor"]
                    return result, True
            if source_chat_id is not None and source_message_id is not None:
                existing = await conn.fetchrow(
                    """
                    SELECT id FROM operations
                    WHERE source_chat_id IS ?
                      AND source_message_id IS ?
                      AND source_item_index IS ?
                    """,
                    source_chat_id,
                    source_message_id,
                    source_item_index,
                )
                if existing is not None:
                    operation = await conn.fetchrow(
                        "SELECT * FROM operations WHERE id = ?", existing["id"]
                    )
                    if operation is None:
                        raise RuntimeError("SQLite не вернул операцию карты")
                    return _row(operation), True
            card = await conn.fetchrow(
                """
                SELECT id, balance, kind, archived, creditor, card_tag
                FROM debts WHERE id = ?
                """,
                debt_id,
            )
            if card is None or card["kind"] != "credit_card" or card["archived"]:
                raise DebtPaymentError("кредитная карта не найдена")
            new_balance = _card_balance_after(
                int(card["balance"]), effect, 0, amount_cents
            )
            op_type, direction = "расход", None
            if effect == "repayment":
                category = "Финансовые обязательства"
            operation = await conn.fetchrow(
                """
                INSERT INTO operations (
                  op_date, type, amount, category, comment, source, needs_review,
                  transfer_direction, source_chat_id, source_message_id,
                  source_item_index
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                RETURNING *
                """,
                op_date.isoformat(),
                op_type,
                amount_cents,
                category,
                comment,
                source,
                direction,
                source_chat_id,
                source_message_id,
                source_item_index,
            )
            if operation is None:
                raise RuntimeError("SQLite не вернул операцию карты")
            await conn.execute(
                """
                INSERT INTO card_movements (debt_id, operation_id, effect, amount)
                VALUES (?, ?, ?, ?)
                """,
                debt_id,
                operation["id"],
                effect,
                amount_cents,
            )
            await _set_card_balance(conn, debt_id, new_balance)
            if stored_key is not None:
                await conn.execute(
                    """
                    INSERT INTO api_idempotency (key, status, response_json)
                    VALUES (?, ?, ?)
                    """,
                    stored_key,
                    200,
                    json.dumps({
                        "operation_id": int(operation["id"]),
                        "debt_id": debt_id,
                        "effect": effect,
                        "amount": amount_cents,
                        "op_date": op_date.isoformat(),
                    }, ensure_ascii=False),
                )
            result = _row(operation)
            result["card_effect"] = effect
            result["card_tag"] = card["card_tag"]
            result["card_label"] = card["creditor"]
            return result, False



async def _restore_debt_principal(conn, debt_id: int, principal_cents: int) -> None:
    debt = await conn.fetchrow(
        "SELECT principal, balance FROM debts WHERE id = ?", debt_id
    )
    if debt is None:
        raise DebtPaymentError("кредит не найден")
    new_balance = int(debt["balance"]) + principal_cents
    if new_balance > int(debt["principal"]):
        raise DebtPaymentError(
            "отмена платежа сделала бы остаток больше первоначальной суммы"
        )
    await conn.execute(
        """
        UPDATE debts
        SET balance = ?,
            status = CASE WHEN ? <= 0 THEN 'closed' ELSE 'active' END
        WHERE id = ?
        """,
        new_balance,
        new_balance,
        debt_id,
    )


async def _apply_debt_principal(conn, debt_id: int, principal_cents: int) -> None:
    debt = await conn.fetchrow(
        "SELECT balance FROM debts WHERE id = ?", debt_id
    )
    if debt is None:
        raise DebtPaymentError("кредит не найден")
    if principal_cents > int(debt["balance"]):
        raise DebtPaymentError(
            "часть платежа в тело не может быть больше остатка"
        )
    new_balance = int(debt["balance"]) - principal_cents
    await conn.execute(
        """
        UPDATE debts
        SET balance = ?,
            status = CASE WHEN ? <= 0 THEN 'closed' ELSE 'active' END
        WHERE id = ?
        """,
        new_balance,
        new_balance,
        debt_id,
    )


def _schedule_date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


async def _recompute_loan_schedule(conn, debt_id: int) -> None:
    """Пересобирает next_payment_date из якоря и активных платежей.

    Ручную дату, помеченную триггером, не трогаем. Досрочные платежи и
    платёжный день учитываются тем же правилом, что и при внесении платежа.
    """
    debt = await conn.fetchrow("SELECT * FROM debts WHERE id = ?", debt_id)
    if debt is None or debt["kind"] == "credit_card":
        return
    if debt["schedule_manual"]:
        return
    if debt["schedule_base_payment_id"] is None:
        return
    from .debts import _next_payment_after

    scheduled = _schedule_date(debt["schedule_base_date"])
    base_payment_id = int(debt["schedule_base_payment_id"])
    payment_day = debt["payment_day"]
    rows = await conn.fetch(
        """
        SELECT id, pay_date, payment_type
        FROM debt_payments
        WHERE debt_id = ? AND kind = 'payment' AND voided = 0 AND id > ?
        ORDER BY id
        """,
        debt_id,
        base_payment_id,
    )
    context = {"next_payment_date": scheduled, "payment_day": payment_day}
    for payment in rows:
        scheduled = _next_payment_after(
            context,
            payment["payment_type"] or "regular",
            _schedule_date(payment["pay_date"]),
        )
        context["next_payment_date"] = scheduled
        if scheduled is None:
            break
    if _schedule_date(debt["next_payment_date"]) == scheduled:
        return
    await conn.execute(
        """
        UPDATE debts
        SET next_payment_date = ?,
            schedule_token = schedule_token + 1
        WHERE id = ?
        """,
        scheduled.isoformat() if scheduled is not None else None,
        debt_id,
    )


async def _release_linked_credit_payments(conn, op_id: int, *, void: bool) -> None:
    """Снимает влияние платежа. void оставляет строку для восстановления."""
    rows = await conn.fetch(
        """
        SELECT id, debt_id, principal_amount, voided
        FROM debt_payments
        WHERE operation_id = ? AND kind = 'payment'
        """,
        op_id,
    )
    affected: set[int] = set()
    for payment in rows:
        principal = payment["principal_amount"]
        if not payment["voided"] and principal:
            await _restore_debt_principal(conn, payment["debt_id"], int(principal))
        if void:
            await conn.execute(
                "UPDATE debt_payments SET voided = 1 WHERE id = ?",
                payment["id"],
            )
        else:
            await conn.execute(
                "DELETE FROM debt_payments WHERE id = ?", payment["id"]
            )
        if not payment["voided"]:
            affected.add(int(payment["debt_id"]))
    for debt_id in affected:
        await _recompute_loan_schedule(conn, debt_id)


async def _reapply_voided_credit_payments(conn, op_id: int) -> None:
    rows = await conn.fetch(
        """
        SELECT id, debt_id, principal_amount
        FROM debt_payments
        WHERE operation_id = ? AND kind = 'payment' AND voided = 1
        """,
        op_id,
    )
    affected: set[int] = set()
    for payment in rows:
        principal = payment["principal_amount"]
        if principal:
            await _apply_debt_principal(conn, payment["debt_id"], int(principal))
        await conn.execute(
            "UPDATE debt_payments SET voided = 0 WHERE id = ?",
            payment["id"],
        )
        affected.add(int(payment["debt_id"]))
    for debt_id in affected:
        await _recompute_loan_schedule(conn, debt_id)


async def _sync_linked_credit_payment(conn, op_id: int, updates: dict) -> None:
    """Меняет сумму и дату платежа, не угадывая неизвестную часть тела.

    Тип платежа по кредиту не меняется: иначе операция перестала бы быть
    расходом, а платёж и остаток долга остались бы на месте.
    """
    if not ({"amount", "op_date", "type"} & updates.keys()):
        return
    rows = await conn.fetch(
        """
        SELECT id, debt_id, amount, principal_amount, voided
        FROM debt_payments
        WHERE operation_id = ? AND kind = 'payment'
        """,
        op_id,
    )
    affected: set[int] = set()
    for payment in rows:
        if payment["voided"]:
            continue
        if "type" in updates and updates["type"] != "расход":
            raise DebtPaymentError("нельзя сменить тип операции платежа по кредиту")
        if "amount" not in updates and "op_date" not in updates:
            continue
        amount_cents = (
            to_cents(updates["amount"]) if "amount" in updates
            else int(payment["amount"])
        )
        principal = payment["principal_amount"]
        if principal is not None and amount_cents < int(principal):
            raise DebtPaymentError(
                "часть платежа в тело не может быть больше суммы платежа"
            )
        assignments: list[str] = []
        values: list[object] = []
        if "amount" in updates:
            assignments.append("amount = ?")
            values.append(amount_cents)
        if "op_date" in updates:
            assignments.append("pay_date = ?")
            values.append(updates["op_date"].isoformat())
        await conn.execute(
            f"UPDATE debt_payments SET {', '.join(assignments)} WHERE id = ?",
            *values,
            payment["id"],
        )
        if "op_date" in updates:
            affected.add(int(payment["debt_id"]))
    for debt_id in affected:
        await _recompute_loan_schedule(conn, debt_id)
