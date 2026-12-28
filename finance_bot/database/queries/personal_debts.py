"""Личные долги и журнал выдач/возвратов.

Журнал хранится в ``personal_debt_payments``: ``kind='advance'`` — выдача
займа (долг растёт), ``kind='payment'`` — возврат (долг уменьшается).
Каждая запись с ``cash_effect='movement'`` связана с переводом операции.
"""

from datetime import date
from decimal import Decimal

from finance_bot.core.balance import personal_debt_transfer_direction
from finance_bot.database.connection import get_pool

from ._common import _date_value, _db_value, _row, _rows, _transaction, to_cents
from .debts import DebtPaymentError

CASH_EFFECTS = {"movement", "already_in_balance"}


def _validate_effect(cash_effect: str) -> None:
    if cash_effect not in CASH_EFFECTS:
        raise DebtPaymentError("неизвестный денежный эффект платежа")


def _operation_comment(kind: str, person: str) -> str:
    if kind == "advance":
        return f"Выдача долга: {person}"
    return f"Возврат долга: {person}"


async def _insert_transfer_operation(
    conn,
    *,
    op_date: date,
    amount_cents: int,
    person: str,
    debt_direction: str,
    kind: str,
    direction: str | None = None,
    comment: str | None = None,
    source: str = "tma-долг",
    needs_review: bool = False,
) -> tuple[int, str]:
    resolved_direction = direction or personal_debt_transfer_direction(
        debt_direction, kind
    )
    row = await conn.fetchrow(
        """
        INSERT INTO operations (
          op_date, type, amount, comment, transfer_direction, source, needs_review
        ) VALUES (?, 'перевод', ?, ?, ?, ?, ?)
        RETURNING id
        """,
        op_date.isoformat(),
        amount_cents,
        comment or _operation_comment(kind, person),
        resolved_direction,
        source,
        int(needs_review),
    )
    if row is None:
        raise RuntimeError("SQLite не вернул id операции по личному долгу")
    return int(row["id"]), resolved_direction


async def _insert_ledger_entry(
    conn,
    *,
    debt_id: int,
    kind: str,
    direction: str,
    pay_date: date,
    amount_cents: int,
    cash_effect: str,
    operation_id: int | None,
    idempotency_key: str | None,
) -> dict:
    row = await conn.fetchrow(
        """
        INSERT INTO personal_debt_payments (
          personal_debt_id, operation_id, pay_date, amount, cash_effect,
          idempotency_key, kind, direction, voided
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
        RETURNING *
        """,
        debt_id,
        operation_id,
        pay_date.isoformat(),
        amount_cents,
        cash_effect,
        idempotency_key,
        kind,
        direction,
    )
    if row is None:
        raise RuntimeError("SQLite не вернул запись журнала личного долга")
    return _row(row)


# --- личные долги ---------------------------------------------------------

_DEBT_SELECT = """
        SELECT d.*,
               (SELECT count(*) FROM personal_debt_payments p
                WHERE p.personal_debt_id = d.id AND p.voided = 0
                  AND p.kind = 'payment') AS payment_count,
               (SELECT count(*) FROM personal_debt_payments p
                WHERE p.personal_debt_id = d.id AND p.voided = 0)
                 AS history_count,
               (SELECT COUNT(*) > 1 OR COUNT(operation_id) > 0 OR COUNT(CASE WHEN kind = 'payment' THEN 1 END) > 0
                FROM personal_debt_payments p WHERE p.personal_debt_id = d.id) AS ledger_locked
        FROM personal_debts d
"""


async def list_personal_debts(
    status: str | None = None, *, archived: bool = False
) -> list[dict]:
    conditions = ["d.archived = ?"]
    args: list[object] = [int(archived)]
    if status:
        conditions.append("d.status = ?")
        args.append(status)
    rows = await get_pool().fetch(
        f"""{_DEBT_SELECT}
        WHERE {' AND '.join(conditions)}
        ORDER BY (d.status = 'open') DESC, d.due_date NULLS LAST,
                 d.opened_at, d.id
        """,
        *args,
    )
    return _rows(rows)


async def get_personal_debt(personal_debt_id: int) -> dict | None:
    row = await get_pool().fetchrow(
        _DEBT_SELECT + " WHERE d.id = ?",
        personal_debt_id,
    )
    return _row(row) if row else None


async def set_personal_debt_archived(
    personal_debt_id: int, archived: bool
) -> dict | None:
    row = await get_pool().fetchrow(
        "UPDATE personal_debts SET archived = ? WHERE id = ? RETURNING *",
        int(archived), personal_debt_id,
    )
    return _row(row) if row else None


async def delete_personal_debt(personal_debt_id: int) -> bool:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            debt = await get_personal_debt(personal_debt_id)
            if debt is None or debt["ledger_locked"]:
                return False
            await conn.execute(
                "DELETE FROM personal_debt_payments WHERE personal_debt_id = ?",
                personal_debt_id,
            )
            deleted = await conn.fetchrow(
                "DELETE FROM personal_debts WHERE id = ? RETURNING id",
                personal_debt_id,
            )
            return deleted is not None


async def _replayed_transfer(conn, key, debt_id, kind, amount, day, effect):
    if not key:
        return None
    row = await conn.fetchrow(
        """
        SELECT p.*, p.id = (SELECT MIN(first.id) FROM personal_debt_payments first
                            WHERE first.personal_debt_id = p.personal_debt_id) AS opening
        FROM personal_debt_payments p WHERE p.idempotency_key = ?
        """, key,
    )
    if row is None:
        return None
    if (
        bool(row["opening"]) != (debt_id is None)
        or (debt_id is not None and row["personal_debt_id"] != debt_id)
        or row["kind"] != kind or row["amount"] != to_cents(amount)
        or row["pay_date"] != day.isoformat() or row["cash_effect"] != effect
    ):
        raise DebtPaymentError("ключ идемпотентности уже использован для другой операции")
    if row["voided"]:
        raise DebtPaymentError("этот перевод уже отменён")
    return row


async def insert_personal_debt(
    *,
    person: str,
    direction: str,
    principal: Decimal,
    opened_at: date,
    due_date: date | None,
    comment: str | None,
    operation_id: int | None,
    cash_effect: str | None = None,
    idempotency_key: str | None = None,
    source: str = "tma-долг",
    needs_review: bool = False,
) -> dict:
    principal_cents = to_cents(principal)
    if principal_cents <= 0:
        raise DebtPaymentError("сумма должна быть больше нуля")
    if direction not in {"owed_to_me", "i_owe"}:
        raise DebtPaymentError("неизвестное направление долга")
    if cash_effect is None:
        cash_effect = (
            "movement" if operation_id is not None else "already_in_balance"
        )
    if cash_effect not in CASH_EFFECTS:
        raise DebtPaymentError("неизвестный денежный эффект платежа")
    transfer_direction = personal_debt_transfer_direction(direction, "advance")
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            duplicate = await _replayed_transfer(
                conn, idempotency_key, None, "advance", principal, opened_at, cash_effect
            )
            if duplicate:
                existing = await conn.fetchrow(
                    "SELECT * FROM personal_debts WHERE id = ?", duplicate["personal_debt_id"]
                )
                if not existing or (
                    existing["person"], existing["direction"], existing["due_date"], existing["comment"]
                ) != (person, direction, _date_value(due_date), comment):
                    raise DebtPaymentError("ключ идемпотентности уже использован для другого долга")
                return _row(existing)
            ledger_operation_id = operation_id
            if cash_effect == "movement" and ledger_operation_id is None:
                ledger_operation_id, _ = await _insert_transfer_operation(
                    conn,
                    op_date=opened_at,
                    amount_cents=principal_cents,
                    person=person,
                    debt_direction=direction,
                    kind="advance",
                    source=source,
                    needs_review=needs_review,
                    comment=comment if source == "бот-долг" else None,
                )
            row = await conn.fetchrow(
                """
                INSERT INTO personal_debts (
                  person, direction, principal, balance, opened_at, due_date,
                  comment, operation_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING *
                """,
                person,
                direction,
                principal_cents,
                principal_cents,
                opened_at.isoformat(),
                _date_value(due_date),
                comment,
                ledger_operation_id,
            )
            if row is None:
                raise RuntimeError("SQLite не вернул добавленный личный долг")
            await _insert_ledger_entry(
                conn,
                debt_id=int(row["id"]),
                kind="advance",
                direction=transfer_direction,
                pay_date=opened_at,
                amount_cents=principal_cents,
                cash_effect=cash_effect,
                operation_id=ledger_operation_id,
                idempotency_key=idempotency_key,
            )
            return _row(row)


async def patch_personal_debt(
    personal_debt_id: int, fields: dict
) -> dict | None:
    allowed = {
        "person",
        "direction",
        "principal",
        "balance",
        "opened_at",
        "due_date",
        "comment",
        "status",
    }
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return await get_personal_debt(personal_debt_id)
    if "balance" in updates and "status" not in updates:
        updates["status"] = "closed" if updates["balance"] <= 0 else "open"
    columns = ", ".join(f"{key} = ?" for key in updates)
    values = [_db_value(key, value) for key, value in updates.items()]
    conn = get_pool()
    async with _transaction(conn):
        current = await get_personal_debt(personal_debt_id)
        if current is None:
            return None
        validate_ledger_patch(current, updates)
        await conn.execute(
            f"UPDATE personal_debts SET {columns} WHERE id = ?", *values, personal_debt_id
        )
        if not current["ledger_locked"] and updates.keys() & {"direction", "principal", "opened_at"}:
            new = {**current, **updates}
            await conn.execute(
                """UPDATE personal_debt_payments SET amount = ?, direction = ?, pay_date = ?
                   WHERE personal_debt_id = ? AND kind = 'advance' AND operation_id IS NULL""",
                to_cents(new["principal"]),
                personal_debt_transfer_direction(new["direction"], "advance"),
                new["opened_at"].isoformat(), personal_debt_id,
            )
        return await get_personal_debt(personal_debt_id)


def validate_ledger_patch(current: dict, changes: dict) -> None:
    if (
        changes.get("principal", current["principal"]) != current["principal"]
        and current["balance"] == current["principal"] and "balance" not in changes
    ):
        raise DebtPaymentError("При изменении суммы долга укажите новый остаток")
    protected = {"direction", "principal", "balance", "opened_at", "status"}
    if current["ledger_locked"] and any(
        changes[key] != current[key] for key in protected.intersection(changes)
    ):
        raise DebtPaymentError("Сумма, дата и направление долга связаны с историей переводов")


async def personal_debt_annotations(operation_ids: list[int]) -> dict[int, dict]:
    if not operation_ids:
        return {}
    placeholders = ", ".join("?" for _ in operation_ids)
    rows = await get_pool().fetch(
        f"""
        SELECT p.operation_id, p.kind AS debt_kind, p.direction AS debt_direction,
               d.person AS debt_person, d.id AS personal_debt_id
        FROM personal_debt_payments p
        JOIN personal_debts d ON d.id = p.personal_debt_id
        WHERE p.operation_id IN ({placeholders})
        """,
        *operation_ids,
    )
    return {
        int(row["operation_id"]): {
            "debt_related": True,
            "debt_kind": row["debt_kind"],
            "debt_direction": row["debt_direction"],
            "debt_person": row["debt_person"],
            "personal_debt_id": row["personal_debt_id"],
        }
        for row in rows
    }


async def personal_debt_history(personal_debt_id: int) -> list[dict]:
    rows = await get_pool().fetch(
        """
        SELECT id, personal_debt_id, operation_id, pay_date, amount,
               kind, direction, cash_effect
        FROM personal_debt_payments
        WHERE personal_debt_id = ? AND voided = 0
        ORDER BY pay_date DESC, id DESC
        """,
        personal_debt_id,
    )
    return _rows(rows)


async def record_personal_debt_payment(
    personal_debt_id: int,
    operation_id: int | None,
    pay_date: date,
    amount: Decimal,
) -> dict | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            if operation_id is not None:
                duplicate = await conn.fetchrow(
                    """
                    SELECT personal_debt_id, kind FROM personal_debt_payments
                    WHERE operation_id = ?
                    """,
                    operation_id,
                )
                if duplicate:
                    if duplicate["personal_debt_id"] != personal_debt_id or duplicate["kind"] != "payment":
                        raise DebtPaymentError("перевод уже связан с другой записью")
                    row = await conn.fetchrow(
                        "SELECT * FROM personal_debts WHERE id = ?",
                        duplicate["personal_debt_id"],
                    )
                    return _row(row) if row else None
            debt_raw = await conn.fetchrow(
                "SELECT * FROM personal_debts WHERE id = ?",
                personal_debt_id,
            )
            if debt_raw is None:
                return None
            debt = _row(debt_raw)
            if debt["archived"]:
                raise DebtPaymentError("архивный долг нельзя оплачивать")
            if debt["status"] != "open":
                raise DebtPaymentError("закрытый долг нельзя оплачивать")
            if amount <= 0:
                raise DebtPaymentError("сумма платежа должна быть больше нуля")
            if amount > debt["balance"]:
                raise DebtPaymentError("платёж не может быть больше остатка")
            if operation_id is not None:
                operation = await conn.fetchrow(
                    "SELECT * FROM operations WHERE id = ? AND deleted_at IS NULL", operation_id
                )
                if not operation or (
                    operation["type"], operation["transfer_direction"],
                    operation["amount"], operation["op_date"]
                ) != (
                    "перевод", personal_debt_transfer_direction(debt["direction"], "payment"),
                    to_cents(amount), pay_date.isoformat()
                ):
                    raise DebtPaymentError("перевод не соответствует возврату долга")
            await _insert_ledger_entry(
                conn,
                debt_id=personal_debt_id,
                kind="payment",
                direction=personal_debt_transfer_direction(
                    debt["direction"], "payment"
                ),
                pay_date=pay_date,
                amount_cents=to_cents(amount),
                cash_effect="movement",
                operation_id=operation_id,
                idempotency_key=None,
            )
            balance_cents = to_cents(debt["balance"] - amount)
            row = await conn.fetchrow(
                """
                UPDATE personal_debts
                SET balance = ?,
                    status = CASE WHEN ? <= 0 THEN 'closed' ELSE 'open' END
                WHERE id = ?
                RETURNING *
                """,
                balance_cents,
                balance_cents,
                personal_debt_id,
            )
            if row is None:
                raise RuntimeError("SQLite не вернул обновлённый личный долг")
            return _row(row)


async def _create_transfer(
    personal_debt_id: int,
    *,
    kind: str,
    pay_date: date,
    amount: Decimal,
    idempotency_key: str | None,
    cash_effect: str,
    comment: str | None = None,
    source: str = "tma-долг",
    needs_review: bool = False,
    return_operation_details: bool = False,
):
    if kind not in {"advance", "payment"}:
        raise DebtPaymentError("неизвестный вид операции личного долга")
    if amount <= 0:
        if kind == "payment":
            raise DebtPaymentError("сумма платежа должна быть больше нуля")
        raise DebtPaymentError("сумма должна быть больше нуля")
    _validate_effect(cash_effect)
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            duplicate = await _replayed_transfer(
                conn, idempotency_key, personal_debt_id, kind, amount, pay_date, cash_effect
            )
            debt_raw = await conn.fetchrow(
                "SELECT * FROM personal_debts WHERE id = ?", personal_debt_id
            )
            if debt_raw is None:
                return None
            debt = _row(debt_raw)
            if duplicate:
                if return_operation_details:
                    return {
                        "debt": debt, "operation_id": duplicate["operation_id"],
                        "operation_created": False,
                    }
                return debt
            if debt["archived"]:
                if kind == "payment":
                    raise DebtPaymentError("архивный долг нельзя оплачивать")
                raise DebtPaymentError("архивный долг нельзя изменить")
            if debt["status"] != "open":
                if kind == "payment":
                    raise DebtPaymentError("закрытый долг нельзя оплачивать")
                raise DebtPaymentError("закрытый долг нельзя изменить")
            if kind == "payment" and amount > debt["balance"]:
                raise DebtPaymentError("платёж не может быть больше остатка")
            operation_id = None
            transfer_direction = personal_debt_transfer_direction(
                debt["direction"], kind
            )
            if cash_effect == "movement":
                operation_id, transfer_direction = await _insert_transfer_operation(
                    conn,
                    op_date=pay_date,
                    amount_cents=to_cents(amount),
                    person=debt["person"],
                    debt_direction=debt["direction"],
                    kind=kind,
                    direction=transfer_direction,
                    comment=comment,
                    source=source,
                    needs_review=needs_review,
                )
            await _insert_ledger_entry(
                conn,
                debt_id=personal_debt_id,
                kind=kind,
                direction=transfer_direction,
                pay_date=pay_date,
                amount_cents=to_cents(amount),
                cash_effect=cash_effect,
                operation_id=operation_id,
                idempotency_key=idempotency_key,
            )
            if kind == "advance":
                new_principal = to_cents(debt["principal"] + amount)
                new_balance = to_cents(debt["balance"] + amount)
            else:
                new_principal = to_cents(debt["principal"])
                new_balance = to_cents(debt["balance"] - amount)
            row = await conn.fetchrow(
                """
                UPDATE personal_debts
                SET principal = ?, balance = ?,
                    status = CASE WHEN ? <= 0 THEN 'closed' ELSE 'open' END
                WHERE id = ?
                RETURNING *
                """,
                new_principal,
                new_balance,
                new_balance,
                personal_debt_id,
            )
            if row is None:
                raise RuntimeError("SQLite не вернул обновлённый личный долг")
            result = _row(row)
            if return_operation_details:
                return {
                    "debt": result,
                    "operation_id": operation_id,
                    "operation_created": operation_id is not None,
                }
            return result


async def create_personal_debt_payment(
    personal_debt_id: int,
    pay_date: date,
    amount: Decimal,
    idempotency_key: str | None = None,
    cash_effect: str = "movement",
    *,
    comment: str | None = None,
    source: str = "tma-долг",
    needs_review: bool = False,
    return_operation_details: bool = False,
):
    """Атомарно записывает возврат и при необходимости создаёт перевод."""
    return await _create_transfer(
        personal_debt_id,
        kind="payment",
        pay_date=pay_date,
        amount=amount,
        idempotency_key=idempotency_key,
        cash_effect=cash_effect,
        comment=comment,
        source=source,
        needs_review=needs_review,
        return_operation_details=return_operation_details,
    )


async def create_personal_debt_advance(
    personal_debt_id: int,
    pay_date: date,
    amount: Decimal,
    idempotency_key: str | None = None,
    cash_effect: str = "movement",
    *,
    comment: str | None = None,
    source: str = "tma-долг",
    needs_review: bool = False,
    return_operation_details: bool = False,
):
    """Атомарно записывает выдачу займа и при необходимости создаёт перевод."""
    return await _create_transfer(
        personal_debt_id,
        kind="advance",
        pay_date=pay_date,
        amount=amount,
        idempotency_key=idempotency_key,
        cash_effect=cash_effect,
        comment=comment,
        source=source,
        needs_review=needs_review,
        return_operation_details=return_operation_details,
    )


# --- синхронизация операций и журнала ------------------------------------

async def _sync_debt_balance(
    conn, debt_id: int, *, principal_cents: int, balance_cents: int
) -> None:
    row = await conn.fetchrow(
        """
        UPDATE personal_debts
        SET principal = ?, balance = ?,
            status = CASE WHEN ? <= 0 THEN 'closed' ELSE 'open' END
        WHERE id = ?
        RETURNING id
        """,
        principal_cents,
        balance_cents,
        balance_cents,
        debt_id,
    )
    if row is None:
        raise DebtPaymentError("личный долг не найден")


async def _ledger_for_operation(conn, operation_id: int) -> dict | None:
    row = await conn.fetchrow(
        "SELECT * FROM personal_debt_payments WHERE operation_id = ?",
        operation_id,
    )
    return dict(row) if row is not None else None


async def _sync_linked_personal_debt(conn, op_id: int, updates: dict) -> None:
    """Меняет сумму/дату записи журнала вместе с остатком личного долга."""
    if not ({"amount", "op_date", "type", "transfer_direction"} & updates.keys()):
        return
    ledger = await _ledger_for_operation(conn, op_id)
    if ledger is None or ledger["voided"]:
        return
    debt = await conn.fetchrow(
        "SELECT * FROM personal_debts WHERE id = ?", ledger["personal_debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("личный долг не найден")
    if "type" in updates and updates["type"] != "перевод":
        raise DebtPaymentError("нельзя сменить тип операции личного долга")
    if (
        "transfer_direction" in updates
        and updates["transfer_direction"] != ledger["direction"]
    ):
        raise DebtPaymentError(
            "нельзя сменить направление перевода по личному долгу"
        )
    if "amount" in updates:
        new_cents = to_cents(updates["amount"])
        if new_cents <= 0:
            raise DebtPaymentError("сумма должна быть больше нуля")
        old_cents = int(ledger["amount"])
        old_balance = int(debt["balance"])
        old_principal = int(debt["principal"])
        if ledger["kind"] == "advance":
            delta = new_cents - old_cents
            new_balance = old_balance + delta
            new_principal = old_principal + delta
            if new_balance < 0 or new_principal < 0:
                raise DebtPaymentError(
                    "нельзя уменьшить выдачу: часть долга уже возвращена"
                )
            await _sync_debt_balance(
                conn,
                int(debt["id"]),
                principal_cents=new_principal,
                balance_cents=new_balance,
            )
        elif ledger["kind"] == "payment":
            new_balance = old_balance + old_cents - new_cents
            if new_balance < 0:
                raise DebtPaymentError("платёж не может быть больше остатка")
            await _sync_debt_balance(
                conn,
                int(debt["id"]),
                principal_cents=old_principal,
                balance_cents=new_balance,
            )
        else:
            raise DebtPaymentError("неизвестный вид операции личного долга")
        await conn.execute(
            "UPDATE personal_debt_payments SET amount = ? WHERE id = ?",
            new_cents,
            ledger["id"],
        )
    if "op_date" in updates:
        value = updates["op_date"]
        pay_date = value.isoformat() if hasattr(value, "isoformat") else str(value)
        if debt["operation_id"] == op_id:
            await conn.execute("UPDATE personal_debts SET opened_at = ? WHERE id = ?", pay_date, debt["id"])
        await conn.execute(
            "UPDATE personal_debt_payments SET pay_date = ? WHERE id = ?",
            pay_date,
            ledger["id"],
        )


async def _release_linked_personal_debt(conn, op_id: int) -> None:
    """Снимает влияние удалённой операции на долг, оставляя запись для возврата."""
    ledger = await _ledger_for_operation(conn, op_id)
    if ledger is None or ledger["voided"]:
        return
    debt = await conn.fetchrow(
        "SELECT * FROM personal_debts WHERE id = ?", ledger["personal_debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("личный долг не найден")
    amount = int(ledger["amount"])
    balance = int(debt["balance"])
    principal = int(debt["principal"])
    if ledger["kind"] == "advance":
        new_balance = balance - amount
        new_principal = principal - amount
        if new_balance < 0 or new_principal < 0:
            raise DebtPaymentError(
                "нельзя отменить выдачу: часть долга уже возвращена"
            )
        await _sync_debt_balance(
            conn,
            int(debt["id"]),
            principal_cents=new_principal,
            balance_cents=new_balance,
        )
    elif ledger["kind"] == "payment":
        await _sync_debt_balance(
            conn,
            int(debt["id"]),
            principal_cents=principal,
            balance_cents=balance + amount,
        )
    else:
        raise DebtPaymentError("неизвестный вид операции личного долга")
    await conn.execute(
        "UPDATE personal_debt_payments SET voided = 1 WHERE id = ?",
        ledger["id"],
    )


async def _reapply_voided_personal_debt(conn, op_id: int) -> None:
    """Возвращает влияние восстановленной операции на долг."""
    row = await conn.fetchrow(
        """
        SELECT * FROM personal_debt_payments
        WHERE operation_id = ? AND voided = 1
        """,
        op_id,
    )
    if row is None:
        return
    ledger = dict(row)
    debt = await conn.fetchrow(
        "SELECT * FROM personal_debts WHERE id = ?", ledger["personal_debt_id"]
    )
    if debt is None:
        raise DebtPaymentError("личный долг не найден")
    amount = int(ledger["amount"])
    balance = int(debt["balance"])
    principal = int(debt["principal"])
    if ledger["kind"] == "advance":
        await _sync_debt_balance(
            conn,
            int(debt["id"]),
            principal_cents=principal + amount,
            balance_cents=balance + amount,
        )
    elif ledger["kind"] == "payment":
        if amount > balance:
            raise DebtPaymentError(
                "нельзя восстановить возврат: он больше остатка"
            )
        await _sync_debt_balance(
            conn,
            int(debt["id"]),
            principal_cents=principal,
            balance_cents=balance - amount,
        )
    else:
        raise DebtPaymentError("неизвестный вид операции личного долга")
    await conn.execute(
        "UPDATE personal_debt_payments SET voided = 0 WHERE id = ?",
        ledger["id"],
    )
