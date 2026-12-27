"""Сбор якорного баланса из settings и агрегатов операций."""

import logging
import json
from datetime import date, datetime, time, timezone
from decimal import Decimal

from finance_bot.core.balance import (calculate_cash_on_hand,
                                      parse_anchor_amount)
from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.database.queries._common import to_cents

logger = logging.getLogger(__name__)

ANCHOR_AMOUNT_KEY = "balance_anchor_amount"
ANCHOR_DATE_KEY = "balance_anchor_date"
ANCHOR_TS_KEY = "balance_anchor_ts"
ADJUSTMENT_SOURCE = "balance_adjustment"


class BalanceAdjustmentConflict(ValueError):
    def __init__(self, message: str, current: dict | None = None) -> None:
        super().__init__(message)
        self.current = current


async def get_snapshot() -> dict | None:
    amount_text = await queries.get_setting(ANCHOR_AMOUNT_KEY)
    date_text = await queries.get_setting(ANCHOR_DATE_KEY)
    if amount_text is None or date_text is None:
        return None
    ts_text = await queries.get_setting(ANCHOR_TS_KEY)
    try:
        anchor_amount = parse_anchor_amount(amount_text)
        anchor_date = date.fromisoformat(date_text)
        # Якорь, поставленный до появления ANCHOR_TS_KEY, считаем как начало
        # своего дня — это в точности прежнее поведение, без падения.
        anchor_ts = (
            datetime.fromisoformat(ts_text) if ts_text
            else datetime.combine(anchor_date, time.min, tzinfo=timezone.utc)
        )
    except ValueError:
        logger.error("Некорректный якорь баланса в settings")
        return None

    totals = await queries.totals_since(anchor_date, anchor_ts)
    amount = calculate_cash_on_hand(
        anchor_amount,
        totals["income"],
        totals["expense"],
        totals.get("transfer_in", Decimal("0")),
        totals.get("transfer_out", Decimal("0")),
    )
    return {
        "amount": amount,
        "anchor_date": anchor_date,
        "anchor_ts": anchor_ts,
        "anchor_amount": anchor_amount,
        "movement_count": totals["movement_count"],
    }


async def set_anchor(
    amount: Decimal, anchor_date: date, moment: datetime | None = None
) -> None:
    anchor_ts = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    await queries.set_setting(ANCHOR_AMOUNT_KEY, f"{amount:.2f}")
    await queries.set_setting(ANCHOR_DATE_KEY, anchor_date.isoformat())
    await queries.set_setting(
        ANCHOR_TS_KEY, anchor_ts.replace(microsecond=0).isoformat()
    )


async def adjust_balance(
    amount: Decimal,
    expected_amount: Decimal,
    *,
    idempotency_key: str,
    op_date: date,
) -> tuple[dict, bool]:
    """Record the difference from the current balance without moving its anchor."""
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await queries.purge_expired_idempotency()
            stored = await conn.fetchrow(
                "SELECT status, response_json FROM api_idempotency WHERE key = ?",
                idempotency_key,
            )
            if stored is not None and stored["response_json"]:
                return json.loads(stored["response_json"]), True

            current = await get_snapshot()
            if current is None:
                raise BalanceAdjustmentConflict("Сначала установи начальный остаток.")
            if current["amount"] != expected_amount:
                raise BalanceAdjustmentConflict(
                    "Остаток уже изменился. Обнови данные и пересверь сумму.", current
                )

            difference = (amount - current["amount"]).quantize(Decimal("0.01"))
            if difference:
                parse_anchor_amount(str(difference))
            operation_id = None
            if difference:
                row = await conn.fetchrow(
                    """
                    INSERT INTO operations (
                      op_date, type, amount, category, comment, account,
                      transfer_direction, source, needs_review, created_at
                    ) VALUES (?, 'перевод', ?, NULL, 'Корректировка', NULL, ?, ?, 0,
                              strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))
                    RETURNING *
                    """,
                    op_date.isoformat(),
                    to_cents(abs(difference)),
                    "in" if difference > 0 else "out",
                    ADJUSTMENT_SOURCE,
                )
                operation_id = int(row["id"])

            result = {
                "amount": f"{amount:.2f}",
                "difference": f"{difference:.2f}",
                "anchor_date": current["anchor_date"].isoformat(),
                "anchor_amount": f"{current['anchor_amount']:.2f}",
                "operation_id": operation_id,
            }
            await conn.execute(
                """
                INSERT INTO api_idempotency (key, status, response_json)
                VALUES (?, 200, ?)
                ON CONFLICT (key) DO NOTHING
                """,
                idempotency_key,
                json.dumps(result, ensure_ascii=False),
            )
            return result, False
