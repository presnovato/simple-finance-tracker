"""Cash forecast and reserve endpoints."""

from aiohttp import web
from datetime import timedelta

from finance_bot.api import schemas
from finance_bot.core.dates import effective_today
from finance_bot.services import cash_forecast

from ._common import _error


async def forecast(_: web.Request) -> web.Response:
    return web.json_response(await cash_forecast.get_forecast(effective_today()))


async def save_reserve(request: web.Request) -> web.Response:
    try:
        data = await request.json()
        if not isinstance(data, dict) or set(data) != {"amount", "included_in_balance"}:
            raise schemas.ValidationError("ожидаются amount и included_in_balance")
        if not isinstance(data["included_in_balance"], bool):
            raise schemas.ValidationError("included_in_balance должен быть булевым значением")
        result = await cash_forecast.save_reserve(
            schemas.nonnegative_money(data["amount"]), data["included_in_balance"], effective_today()
        )
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except ValueError as exc:
        return _error(str(exc), 409)
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")
    return web.json_response(result)


async def transfer_reserve(request: web.Request) -> web.Response:
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key or len(key) > 200:
        return _error("нужен корректный Idempotency-Key")
    try:
        data = await request.json()
        if isinstance(data, dict) and set(data) == {"balance", "expected"}:
            expected = schemas.nonnegative_money(data["expected"])
            delta = schemas.nonnegative_money(data["balance"]) - expected
            if not delta:
                return _error("Остаток не изменился")
            result = await cash_forecast.transfer_reserve(
                "in" if delta > 0 else "out", abs(delta), key, effective_today(), expected=expected
            )
            return web.json_response(result)
        if not isinstance(data, dict) or set(data) != {"direction", "amount"}:
            raise schemas.ValidationError("ожидаются direction и amount")
        if data["direction"] not in {"in", "out"}:
            raise schemas.ValidationError("direction должен быть in или out")
        result = await cash_forecast.transfer_reserve(
            data["direction"], schemas.money(data["amount"]), key, effective_today()
        )
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except ValueError as exc:
        return _error(str(exc), 409)
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")
    return web.json_response(result)


async def _add_expected(request: web.Request, kind: str) -> web.Response:
    try:
        data = await request.json()
        if not isinstance(data, dict) or set(data) - {"monthly"} != {"date", "amount", "title"}:
            raise schemas.ValidationError("ожидаются date, amount и title")
        monthly = data.get("monthly", False)
        if not isinstance(monthly, bool):
            raise schemas.ValidationError("monthly должен быть логическим значением")
        expected_date = schemas.iso_date(data["date"])
        today = effective_today()
        if not today <= expected_date <= today + timedelta(days=90):
            label = "поступления" if kind == "income" else "ожидаемого расхода"
            raise schemas.ValidationError(
                f"дата {label} должна быть в пределах 90 дней"
            )
        title = data["title"].strip() if isinstance(data["title"], str) else ""
        if not title or len(title) > 120:
            raise schemas.ValidationError("название должно содержать от 1 до 120 символов")
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key or len(key) > 200:
            return _error("нужен корректный Idempotency-Key")
        amount = schemas.money(data["amount"])
        if kind == "income":
            result = await cash_forecast.add_expected_income(
                amount, expected_date, title, key, monthly=monthly
            )
        else:
            result = await cash_forecast.add_expected_expense(
                amount, expected_date, title, key, monthly=monthly
            )
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except ValueError as exc:
        return _error(str(exc), 409)
    except (web.HTTPBadRequest, TypeError, AttributeError):
        return _error("некорректный JSON")
    return web.json_response(result, status=201)


async def add_expected_income(request: web.Request) -> web.Response:
    return await _add_expected(request, "income")


async def add_expected_expense(request: web.Request) -> web.Response:
    return await _add_expected(request, "expected_expense")


async def link_expected_income(request: web.Request) -> web.Response:
    try:
        income_id = int(request.match_info["income_id"])
        data = await request.json()
        if not isinstance(data, dict) or set(data) != {"operation_id"}:
            raise schemas.ValidationError("ожидается operation_id")
        operation_id = data["operation_id"]
        if isinstance(operation_id, bool) or not isinstance(operation_id, int) or operation_id <= 0:
            raise schemas.ValidationError("operation_id должен быть положительным целым числом")
        await cash_forecast.link_expected_income(income_id, operation_id)
    except schemas.ValidationError as exc:
        return _error(str(exc))
    except ValueError as exc:
        return _error(str(exc), 409)
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")
    return web.json_response({"linked": True})


def register(app: web.Application) -> None:
    app.router.add_get("/api/cash-forecast", forecast)
    app.router.add_put("/api/cash-forecast/reserve", save_reserve)
    app.router.add_post("/api/cash-forecast/reserve/transfers", transfer_reserve)
    app.router.add_post("/api/cash-forecast/incomes", add_expected_income)
    app.router.add_post("/api/cash-forecast/expenses", add_expected_expense)
    app.router.add_post("/api/cash-forecast/incomes/{income_id}/link", link_expected_income)
