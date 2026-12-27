"""Collect shared upcoming-payment data while isolating source failures."""

import logging
from datetime import date

from finance_bot.core.upcoming import payment_context, upcoming_payments
from finance_bot.database import queries

logger = logging.getLogger(__name__)


async def get_upcoming_bundle(today: date) -> dict:
    """Return seven-day rows, context rows and source-specific failures."""
    errors: list[str] = []
    sources = []
    for name, query, status in (
        ("subscriptions", queries.list_subscriptions, "active"),
        ("debts", queries.list_debts, "active"),
        ("personal_debts", queries.list_personal_debts, "open"),
    ):
        try:
            sources.append(await query(status))
        except Exception:
            logger.exception("Не удалось получить источник ближайших платежей: %s", name)
            sources.append([])
            errors.append(name)

    subscriptions, debts, personal_debts = sources
    overdue, next_30_days = payment_context(
        today, subscriptions, debts, personal_debts
    )
    return {
        "items": upcoming_payments(today, subscriptions, debts, personal_debts),
        "overdue": overdue,
        "next_30_days": next_30_days,
        "errors": errors,
    }


async def get_upcoming(today: date) -> tuple[list[dict], list[str]]:
    """Keep the original seven-day service contract for the bot/report."""
    bundle = await get_upcoming_bundle(today)
    return bundle["items"], bundle["errors"]
