"""Запросы Telegram Mini App.

Выделено из ``queries.py`` при разбиении oversized-модуля; код перенесён без
изменений.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from finance_bot.config import (
    RHYTHM_EXPENSE_EXCLUDED_CATEGORIES,
    RHYTHM_INCOME_EXCLUDED_CATEGORIES,
)
from finance_bot.database.connection import get_pool

from .cards import (
    _release_card_movement, _reapply_card_movement,
    _release_linked_credit_payments, _reapply_voided_credit_payments,
    _sync_card_movement, _sync_linked_credit_payment,
)
from .debts import DebtPaymentError
from .personal_debts import (
    _reapply_voided_personal_debt,
    _release_linked_personal_debt,
    _sync_linked_personal_debt,
)

from ._common import (
    _db_value, _period_clause, _row, _rows, _transaction, from_cents,
)

# --- Telegram Mini App ---------------------------------------------------

async def _amounts_by_day(
    start: date,
    end: date,
    *,
    type_: str,
    excluded_categories: tuple[str, ...] = (),
    start_ts: datetime | None = None,
) -> list[dict]:
    period_clause, period_args = _period_clause(start, end, start_ts)
    category_clause = ""
    category_args: tuple[str, ...] = ()
    if excluded_categories:
        placeholders = ", ".join("?" for _ in excluded_categories)
        category_clause = (
            f"AND coalesce(category, '') NOT IN ({placeholders})"
        )
        category_args = excluded_categories
    rows = await get_pool().fetch(
        f"""
        SELECT op_date, sum(amount) AS total
        FROM operations
        WHERE type = ? {category_clause} AND {period_clause}
          AND deleted_at IS NULL
          AND NOT EXISTS (
            SELECT 1 FROM card_movements m WHERE m.operation_id = operations.id
              AND m.effect = 'purchase' AND m.voided = 0
          )
        GROUP BY op_date ORDER BY op_date
        """,
        type_, *category_args, *period_args,
    )
    return _rows(rows)


async def expenses_by_day(
    start: date, end: date, *, start_ts: datetime | None = None
) -> list[dict]:
    """Переменные расходы по дням без жилья и долговых платежей."""
    return await _amounts_by_day(
        start,
        end,
        type_="расход",
        excluded_categories=RHYTHM_EXPENSE_EXCLUDED_CATEGORIES,
        start_ts=start_ts,
    )


async def income_by_day(
    start: date, end: date, *, start_ts: datetime | None = None
) -> list[dict]:
    """Доходы по дням без зарплаты."""
    return await _amounts_by_day(
        start,
        end,
        type_="доход",
        excluded_categories=RHYTHM_INCOME_EXCLUDED_CATEGORIES,
        start_ts=start_ts,
    )


async def operations_for_export(
    start: date | None = None, end: date | None = None
) -> list[dict]:
    """Возвращает только активные операции для пользовательского экспорта."""
    conditions = ["deleted_at IS NULL"]
    args: list[object] = []
    if start is not None:
        conditions.append("op_date >= ?")
        args.append(start.isoformat())
    if end is not None:
        conditions.append("op_date <= ?")
        args.append(end.isoformat())
    rows = await get_pool().fetch(
        f"""
        SELECT operations.*,
               (SELECT effect FROM card_movements m
                WHERE m.operation_id = operations.id AND m.voided = 0)
                 AS card_effect
        FROM operations
        WHERE {' AND '.join(conditions)}
        ORDER BY op_date, id
        """,
        *args,
    )
    return _rows(rows)


async def get_operation(
    op_id: int, *, include_deleted: bool = False
) -> dict | None:
    deleted_clause = "" if include_deleted else "AND deleted_at IS NULL"
    row = await get_pool().fetchrow(
        f"SELECT * FROM operations WHERE id = ? {deleted_clause}", op_id
    )
    return _row(row) if row else None


# В истории движение денег учитывается при погашении карты, а не при покупке.
_HISTORY_FLOW = """
    CASE
      WHEN source = 'balance_adjustment' THEN NULL
      WHEN type = 'перевод' THEN CASE coalesce(transfer_direction, 'out')
        WHEN 'in' THEN 'income' WHEN 'out' THEN 'expense' END
      WHEN type = 'доход' THEN 'income'
      WHEN type = 'расход' AND NOT EXISTS (
        SELECT 1 FROM card_movements m
        WHERE m.operation_id = operations.id AND m.effect = 'purchase'
      ) THEN 'expense'
    END
"""


async def history_breakdown(**filters) -> list[dict]:
    conditions, args = _operation_filter_parts(**filters)
    rows = await get_pool().fetch(
        f"""
        SELECT {_HISTORY_FLOW} AS flow, type,
               CASE WHEN type != 'перевод' THEN category END AS category, sum(amount) AS cents
        FROM operations
        WHERE {' AND '.join(conditions)}
        GROUP BY 1, 2, 3
        HAVING flow IS NOT NULL
        ORDER BY cents DESC, category
        """,
        *args,
    )
    return [dict(row) for row in rows]


async def list_operations(
    *,
    before: tuple[date, int] | None = None,
    category: str | None = None,
    category_null: bool | None = None,
    groups: tuple[str, ...] = (),
    flow: str | None = None,
    type_: str | None = None,
    query: str | None = None,
    needs_review: bool | None = None,
    op_date: date | None = None,
    date_from: date | None = None,
    start_ts: datetime | None = None,
    date_to: date | None = None,
    deleted: bool | None = None,
    limit: int = 40,
) -> list[dict]:
    conditions, args = _operation_filter_parts(
        before=before,
        category=category,
        category_null=category_null,
        groups=groups,
        flow=flow,
        type_=type_,
        query=query,
        needs_review=needs_review,
        op_date=op_date,
        date_from=date_from,
        start_ts=start_ts,
        date_to=date_to,
        deleted=deleted,
    )

    args.append(limit)
    limit_param = "?"
    rows = await get_pool().fetch(
        f"""
        SELECT * FROM operations
        WHERE {' AND '.join(conditions)}
        ORDER BY op_date DESC, id DESC
        LIMIT {limit_param}
        """,
        *args,
    )
    return _rows(rows)


def _operation_filter_parts(
    *,
    before: tuple[date, int] | None = None,
    category: str | None = None,
    category_null: bool | None = None,
    groups: tuple[str, ...] = (),
    flow: str | None = None,
    type_: str | None = None,
    query: str | None = None,
    needs_review: bool | None = None,
    op_date: date | None = None,
    date_from: date | None = None,
    start_ts: datetime | None = None,
    date_to: date | None = None,
    deleted: bool | None = None,
) -> tuple[list[str], list[object]]:
    # Фильтр явный и выключен по умолчанию: обычный список не показывает удалённые.
    conditions = ["deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL"]
    args: list[object] = []

    def bind(value: object) -> str:
        args.append(value)
        return "?"

    if before is not None:
        before_date = before[0].isoformat()
        date_before = bind(before_date)
        date_equal = bind(before_date)
        id_before = bind(before[1])
        conditions.append(
            f"(op_date < {date_before} OR "
            f"(op_date = {date_equal} AND id < {id_before}))"
        )
    if category:
        # Архивная категория ищется точным значением, а не через «Прочее».
        conditions.append(f"category = {bind(category)}")
    elif category_null:
        conditions.append("category IS NULL")
    if groups:
        params = ", ".join(bind(group) for group in groups)
        conditions.append(f"""(CASE
            WHEN type = 'перевод' THEN 'transfer'
            WHEN category IS NULL THEN 'none'
            ELSE type || ':' || category END) IN ({params})""")
    if flow:
        conditions.append(f"({_HISTORY_FLOW}) = {bind(flow)}")
    if type_:
        conditions.append(f"type = {bind(type_)}")
    if query:
        conditions.append(
            f"icontains(coalesce(comment, ''), {bind(query)})"
        )
    if needs_review is not None:
        conditions.append(f"needs_review = {bind(int(needs_review))}")
    start = op_date or date_from
    if start_ts is not None and start is not None:
        clause, values = _period_clause(start, op_date or date_to or date.max, start_ts)
        conditions.append(clause)
        args.extend(values)
    if op_date is not None:
        conditions.append(f"op_date = {bind(op_date.isoformat())}")
    if date_from is not None:
        conditions.append(f"op_date >= {bind(date_from.isoformat())}")
    if date_to is not None:
        conditions.append(f"op_date <= {bind(date_to.isoformat())}")
    return conditions, args


async def operations_totals(
    *,
    category: str | None = None,
    category_null: bool | None = None,
    groups: tuple[str, ...] = (),
    flow: str | None = None,
    type_: str | None = None,
    query: str | None = None,
    needs_review: bool | None = None,
    op_date: date | None = None,
    date_from: date | None = None,
    start_ts: datetime | None = None,
    date_to: date | None = None,
    deleted: bool | None = None,
) -> dict:
    conditions, args = _operation_filter_parts(
        category=category,
        category_null=category_null,
        groups=groups,
        flow=flow,
        type_=type_,
        query=query,
        needs_review=needs_review,
        op_date=op_date,
        date_from=date_from,
        start_ts=start_ts,
        date_to=date_to,
        deleted=deleted,
    )
    row = await get_pool().fetchrow(
        f"""
        SELECT
          count(*) AS total_count,
          coalesce(sum(amount) FILTER (WHERE type = 'расход' AND NOT EXISTS (
            SELECT 1 FROM card_movements m WHERE m.operation_id = operations.id
              AND m.effect = 'purchase'
          )), 0) AS expense,
          coalesce(sum(amount) FILTER (WHERE type = 'доход'), 0) AS income,
          coalesce(sum(amount) FILTER (WHERE type = 'перевод'), 0) AS transfer
        FROM operations
        WHERE {' AND '.join(conditions)}
        """,
        *args,
    )
    if row is None:
        raise RuntimeError("SQLite не вернул итоги истории")
    return {
        "total_count": int(row["total_count"]),
        "expense": from_cents(int(row["expense"] or 0)) or Decimal("0.00"),
        "income": from_cents(int(row["income"] or 0)) or Decimal("0.00"),
        "transfer": from_cents(int(row["transfer"] or 0)) or Decimal("0.00"),
    }


class _DryRunRollback(Exception):
    def __init__(self, row: dict):
        self.row = row


async def patch_operation(
    op_id: int, fields: dict, *, dry_run: bool = False
) -> dict | None:
    allowed = (
        "op_date",
        "type",
        "amount",
        "category",
        "comment",
        "account",
        "note",
        "transfer_direction",
    )
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return await get_operation(op_id)
    columns = [f"{key} = ?" for key in updates]
    if any(key != "note" for key in updates):
        columns.append("needs_review = 0")
    values = [_db_value(key, value) for key, value in updates.items()]
    pool = get_pool()
    try:
        async with pool.acquire() as conn:
            async with _transaction(conn):
                current = await conn.fetchrow(
                    "SELECT source FROM operations WHERE id = ? AND deleted_at IS NULL",
                    op_id,
                )
                if current is not None and current.get("source") == "balance_adjustment":
                    raise DebtPaymentError("корректировку можно только отменить")
                if current is not None and current.get("source") == "cash_reserve_transfer":
                    raise DebtPaymentError("системный перевод нельзя изменять")
                row = await conn.fetchrow(
                    f"""
                    UPDATE operations SET {', '.join(columns)}
                    WHERE id = ? AND deleted_at IS NULL
                    RETURNING *
                    """,
                    *values,
                    op_id,
                )
                if row is None:
                    return None
                await _sync_linked_credit_payment(conn, op_id, updates)
                await _sync_card_movement(conn, op_id, updates)
                await _sync_linked_personal_debt(conn, op_id, updates)
                result = _row(row)
                if dry_run:
                    raise _DryRunRollback(result)
                return result
    except _DryRunRollback as exc:
        return exc.row


async def confirm_operation(op_id: int) -> dict | None:
    row = await get_pool().fetchrow(
        """
        UPDATE operations SET needs_review = 0
        WHERE id = ? AND deleted_at IS NULL
        RETURNING *
        """,
        op_id,
    )
    return _row(row) if row else None


async def confirm_review_for_date(op_date: date) -> int:
    """Снимает needs_review у активных операций одного дня.

    Меняет только признак проверки; суммы, типы, даты и комментарии не
    затрагиваются. Возвращает число обновлённых операций и безопасна при
    повторном нажатии (второй раз вернёт 0).
    """
    rows = await get_pool().fetch(
        """
        UPDATE operations SET needs_review = 0
        WHERE op_date = ? AND needs_review AND deleted_at IS NULL
        RETURNING id
        """,
        op_date.isoformat(),
    )
    return len(rows)


async def soft_delete_operation(op_id: int) -> dict | None:
    deleted_at = datetime.now(timezone.utc).isoformat()
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            current = await conn.fetchrow(
                "SELECT source FROM operations WHERE id = ? AND deleted_at IS NULL", op_id
            )
            if current and current.get("source") == "cash_reserve_transfer":
                raise DebtPaymentError("системный перевод нельзя удалять")
            row = await conn.fetchrow(
                """
                UPDATE operations SET deleted_at = ?
                WHERE id = ? AND deleted_at IS NULL
                RETURNING *
                """,
                deleted_at,
                op_id,
            )
            if row is None:
                return None
            await _release_linked_credit_payments(conn, op_id, void=True)
            await _release_card_movement(conn, op_id)
            await _release_linked_personal_debt(conn, op_id)
            return _row(row)


async def restore_operation(op_id: int) -> dict | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with _transaction(conn):
            current = await conn.fetchrow(
                "SELECT source FROM operations WHERE id = ? AND deleted_at IS NOT NULL", op_id
            )
            if current and current.get("source") == "cash_reserve_transfer":
                raise DebtPaymentError("системный перевод нельзя восстанавливать")
            row = await conn.fetchrow(
                """
                UPDATE operations SET deleted_at = NULL
                WHERE id = ? AND deleted_at IS NOT NULL
                RETURNING *
                """,
                op_id,
            )
            if row is None:
                return None
            await _reapply_voided_credit_payments(conn, op_id)
            await _reapply_card_movement(conn, op_id)
            await _reapply_voided_personal_debt(conn, op_id)
            return _row(row)
