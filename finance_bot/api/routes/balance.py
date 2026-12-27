"""Денежный якорь (баланс) и история «денег на руках»."""

from aiohttp import web

from finance_bot.api import schemas
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services import balance as balance_service

from ._common import _error

MAX_HISTORY_DAYS = 366


def _cash_balance_payload(snapshot: dict) -> dict:
    return {
        "amount": schemas.money_string(snapshot["amount"]),
        "anchor_date": snapshot["anchor_date"].isoformat(),
        "anchor_amount": schemas.money_string(snapshot["anchor_amount"]),
        "has_anchor": True,
    }


async def cash_balance(_: web.Request) -> web.Response:
    snapshot = await balance_service.get_snapshot()
    if snapshot is None:
        return web.json_response({"has_anchor": False})
    return web.json_response(_cash_balance_payload(snapshot))


async def update_cash_balance(request: web.Request) -> web.Response:
    try:
        fields = schemas.balance_anchor(await request.json(), effective_today())
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")

    await balance_service.set_anchor(fields["amount"], fields["anchor_date"])
    snapshot = await balance_service.get_snapshot()
    if snapshot is None:
        return _error("не удалось прочитать сохранённый якорь", 500)
    return web.json_response(_cash_balance_payload(snapshot))


async def adjust_cash_balance(request: web.Request) -> web.Response:
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key or len(key) > 200:
        return _error("нужен корректный Idempotency-Key")
    try:
        data = await request.json()
        if not isinstance(data, dict) or set(data) != {"amount", "expected_amount"}:
            raise schemas.ValidationError("ожидаются amount и expected_amount")
        amount = schemas.signed_money(data["amount"])
        expected = schemas.signed_money(data["expected_amount"], "expected_amount")
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")

    try:
        result, _ = await balance_service.adjust_balance(
            amount, expected, idempotency_key=f"balance-adjustment:{key}",
            op_date=effective_today(),
        )
    except balance_service.BalanceAdjustmentConflict as exc:
        payload = {"error": str(exc)}
        if exc.current is not None:
            payload["current_balance"] = _cash_balance_payload(exc.current)
            payload["current_amount"] = payload["current_balance"]["amount"]
            payload["anchor_date"] = payload["current_balance"]["anchor_date"]
        return web.json_response(payload, status=409)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response(result)


async def balance_history(request: web.Request) -> web.Response:
    """Read-only история «денег на руках» с ограничением периода (spec 06)."""
    try:
        date_from = schemas.iso_date(request.query.get("date_from"))
        date_to = schemas.iso_date(request.query.get("date_to"))
    except schemas.ValidationError as exc:
        return _error(str(exc))
    if date_from > date_to:
        return _error("начало периода не может быть позже конца")
    if (date_to - date_from).days >= MAX_HISTORY_DAYS:
        return _error("период истории слишком длинный")

    rows = await queries.list_balance_snapshots(date_from, date_to)
    return web.json_response({
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "items": [
            {
                "date": row["snapshot_date"].isoformat(),
                "amount": schemas.money_string(row["amount"]),
            }
            for row in rows
        ],
    })


def register(app: web.Application) -> None:
    app.router.add_get("/api/balance", cash_balance)
    app.router.add_patch("/api/balance", update_cash_balance)
    app.router.add_post("/api/balance/adjust", adjust_cash_balance)
    app.router.add_get("/api/balance/history", balance_history)
