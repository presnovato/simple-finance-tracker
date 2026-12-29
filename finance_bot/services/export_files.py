"""Общая сборка пользовательской выгрузки для бота и TMA."""

from datetime import date, timedelta

from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services.export import generate_csv, generate_md
from finance_bot.services.weekly_sync import build_finance_snapshot

PERIODS = {
    "1": ("1д", 1),
    "7": ("7 дн", 7),
    "30": ("30 дн", 30),
    "all": ("♾️", None),
}
FORMATS = {"csv": ".csv", "md": ".md"}


def period_bounds(period: str, today: date | None = None):
    label, days = PERIODS[period]
    today = today or effective_today()
    if days is None:
        return label, None, None
    return label, today - timedelta(days=days - 1), today


async def build_export(
    period: str, fmt: str, today: date | None = None
) -> dict:
    """Возвращает готовый файл выгрузки и его описание."""
    if period not in PERIODS:
        raise ValueError("неизвестный период выгрузки")
    if fmt not in FORMATS:
        raise ValueError("неизвестный формат выгрузки")
    label, start, end = period_bounds(period, today)
    operations = await queries.operations_for_export(start, end)
    if fmt == "csv":
        content = generate_csv(operations)
    else:
        content = generate_md(operations, await build_finance_snapshot())
    suffix = f"{period}d" if period != "all" else "all"
    return {
        "period": period,
        "format": fmt,
        "label": label,
        "filename": f"finance_export_{suffix}{FORMATS[fmt]}",
        "content": content,
        "operations_count": len(operations),
        "caption": f"Экспорт операций: {label}, {len(operations)} шт.",
    }
