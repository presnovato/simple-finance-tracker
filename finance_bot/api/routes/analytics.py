"""Аналитика: сравнение категорий по месяцам и произвольным периодам."""

from datetime import date, datetime
from decimal import Decimal

from aiohttp import web

from finance_bot.api import schemas
from finance_bot.core.analytics import (
    comparison_periods,
    parse_month,
    range_comparison_periods,
)
from finance_bot.core.dates import effective_today
from finance_bot.database import queries

from ._common import _error, overview_start_ts

MAX_COMPARISON_DAYS = 3660


async def _category_comparison_payload(
    month_label: str,
    cur_start: date,
    cur_end: date,
    prev_start: date,
    prev_end: date,
    start_ts: datetime | None = None,
) -> dict:
    if start_ts is None:
        current_rows = await queries.expenses_by_category(cur_start, cur_end)
    else:
        current_rows = await queries.expenses_by_category(cur_start, cur_end, start_ts=start_ts)
    previous_rows = await queries.expenses_by_category(prev_start, prev_end)
    current = {row["category"]: row["total"] for row in current_rows}
    previous = {row["category"]: row["total"] for row in previous_rows}

    categories = []
    for name in set(current) | set(previous):
        current_total = current.get(name, Decimal("0.00"))
        previous_total = previous.get(name, Decimal("0.00"))
        change = current_total - previous_total
        percent = (
            (change / previous_total * Decimal("100")).quantize(Decimal("0.1"))
            if previous_total > 0 else None
        )
        categories.append({
            "category": name,
            "current": schemas.money_string(current_total),
            "previous": schemas.money_string(previous_total),
            "change": schemas.money_string(change),
            "percent": f"{percent:.1f}" if percent is not None else None,
            "appeared": previous_total == 0 and current_total > 0,
        })
    categories.sort(key=lambda item: Decimal(item["current"]), reverse=True)

    return {
        "month": month_label,
        "period_start": cur_start.isoformat(),
        "period_end": cur_end.isoformat(),
        "previous_start": prev_start.isoformat(),
        "previous_end": prev_end.isoformat(),
        "categories": categories,
    }


async def category_comparison_payload(
    month: object | None = None, *, today: date | None = None
) -> dict:
    today = today or effective_today()
    month = month if month is not None else today.strftime("%Y-%m")
    start, end = parse_month(month)

    cur_start, cur_end, prev_start, prev_end = comparison_periods(
        start, end, today
    )
    return await _category_comparison_payload(
        month, cur_start, cur_end, prev_start, prev_end
    )


async def category_comparison_range_payload(
    date_from: date, date_to: date, *, start_ts: datetime | None = None
) -> dict:
    cur_start, cur_end, prev_start, prev_end = range_comparison_periods(
        date_from, date_to
    )
    return await _category_comparison_payload(
        date_from.strftime("%Y-%m"),
        cur_start,
        cur_end,
        prev_start,
        prev_end,
        start_ts=start_ts,
    )


def _requested_range(request: web.Request) -> tuple[date, date] | None:
    raw_from = request.query.get("date_from")
    raw_to = request.query.get("date_to")
    if raw_from is None and raw_to is None:
        return None
    if not raw_from or not raw_to:
        raise schemas.ValidationError("нужны оба параметра date_from и date_to")
    date_from = schemas.iso_date(raw_from)
    date_to = schemas.iso_date(raw_to)
    if date_from > date_to:
        raise schemas.ValidationError("начало периода не может быть позже конца")
    if (date_to - date_from).days + 1 > MAX_COMPARISON_DAYS:
        raise schemas.ValidationError("период сравнения слишком длинный")
    return date_from, date_to


async def category_comparison(request: web.Request) -> web.Response:
    try:
        requested_range = _requested_range(request)
        if requested_range is not None:
            start_ts = await overview_start_ts(request, requested_range[0])
            payload = await category_comparison_range_payload(*requested_range, start_ts=start_ts)
        else:
            payload = await category_comparison_payload(
                request.query.get("month") or None,
                today=effective_today(),
            )
    except (schemas.ValidationError, ValueError) as exc:
        return _error(str(exc))
    return web.json_response(payload)


def register(app: web.Application) -> None:
    app.router.add_get("/api/analytics/categories", category_comparison)
