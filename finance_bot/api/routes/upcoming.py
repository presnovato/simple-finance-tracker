"""Ближайшие платежи за 7 дней (spec 04)."""

from datetime import date

from aiohttp import web

from finance_bot.api import schemas
from finance_bot.core.dates import effective_today
from finance_bot.core.upcoming import upcoming_window
from finance_bot.services import upcoming as upcoming_service


def _serialize(items: list[dict]) -> list[dict]:
    return [
        {
            "kind": item["kind"],
            "id": item["id"],
            "name": item["name"],
            "amount": (
                schemas.money_string(item["amount"])
                if item["amount"] is not None else None
            ),
            "date": item["date"].isoformat(),
        }
        for item in items
    ]


async def upcoming_payload(today: date, include_context: bool = False) -> dict:
    if include_context:
        bundle = await upcoming_service.get_upcoming_bundle(today)
        items, errors = bundle["items"], bundle["errors"]
    else:
        items, errors = await upcoming_service.get_upcoming(today)
    _, end = upcoming_window(today)
    payload = {
        "date_from": today.isoformat(),
        "date_to": end.isoformat(),
        "items": _serialize(items),
        "errors": errors,
    }
    if include_context:
        payload["overdue"] = _serialize(bundle["overdue"])
        payload["next_30_days"] = _serialize(bundle["next_30_days"])
    return payload


async def upcoming(request: web.Request) -> web.Response:
    include_context = request.query.get("include_context") == "1"
    return web.json_response(await upcoming_payload(effective_today(), include_context))


def register(app: web.Application) -> None:
    app.router.add_get("/api/upcoming", upcoming)
