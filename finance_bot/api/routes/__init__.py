"""Роуты TMA API по доменам."""

from aiohttp import web

from . import (
    analytics,
    balance,
    budget,
    capture,
    cash_forecast,
    categories,
    debts,
    integrations,
    operations,
    personal_debts,
    service,
    subscriptions,
    summary,
    upcoming,
)


def setup_routes(app: web.Application) -> None:
    integrations.register(app)
    service.register(app)
    summary.register(app)
    upcoming.register(app)
    analytics.register(app)
    budget.register(app)
    cash_forecast.register(app)
    capture.register(app)
    operations.register(app)
    categories.register(app)
    balance.register(app)
    debts.register(app)
    personal_debts.register(app)
    subscriptions.register(app)
