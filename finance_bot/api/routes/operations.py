"""Операции."""

from aiohttp import web

from finance_bot.api import schemas
from finance_bot.api.context import BUDGET_BOT_KEY
from finance_bot.config import OPERATION_TYPES
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import operations as operation_service

from ._common import _error, overview_start_ts

PAGE_SIZE = 40


async def operations_payload(
    *,
    before: tuple | None = None,
    breakdown: bool = False,
    groups: tuple[str, ...] = (),
    flow: str | None = None,
    category: str | None = None,
    category_null: bool | None = None,
    type_: str | None = None,
    q: str | None = None,
    needs_review: bool | None = None,
    op_date=None,
    date_from=None,
    start_ts=None,
    date_to=None,
    deleted: bool | None = None,
) -> dict:
    if category == "Без категории":
        # Отображаемое имя NULL — не категория; фильтруем отдельным признаком.
        category = None
        if category_null is None:
            category_null = True
    query = (q or "").strip()[:100] or None
    filters = dict(
        category=category, category_null=category_null, type_=type_, query=query,
        needs_review=needs_review, op_date=op_date, date_from=date_from,
        date_to=date_to, deleted=deleted, start_ts=start_ts,
    )
    if groups:
        filters["groups"] = groups
    list_filters = {**filters, "flow": flow} if flow else filters
    rows = await queries.list_operations(before=before, limit=PAGE_SIZE + 1, **list_filters)
    has_more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    ids = [row["id"] for row in rows]
    annotations = await queries.card_annotations(ids)
    debt_annotations = await queries.personal_debt_annotations(ids)
    for row in rows:
        row.update(annotations.get(row["id"], {}))
        row.update(debt_annotations.get(row["id"], {}))
    next_cursor = schemas.encode_cursor(rows[-1]["op_date"], rows[-1]["id"]) \
        if has_more and rows else None
    totals = await queries.operations_totals(**list_filters)
    payload = {
        "items": [schemas.operation_json(row) for row in rows],
        "next_cursor": next_cursor,
        "totals": {
            "total_count": totals["total_count"],
            "expense": schemas.money_string(totals["expense"]),
            "income": schemas.money_string(totals["income"]),
            "transfer": schemas.money_string(totals["transfer"]),
        },
    }
    if breakdown and before is None:
        payload["breakdown"] = await queries.history_breakdown(**filters)
    return payload


async def annotated_operation_json(operation: dict) -> dict:
    op_id = operation["id"]
    result = dict(operation)
    result.update((await queries.card_annotations([op_id])).get(op_id, {}))
    result.update(
        (await queries.personal_debt_annotations([op_id])).get(op_id, {})
    )
    return schemas.operation_json(result)


async def operations(request: web.Request) -> web.Response:
    try:
        before = schemas.decode_cursor(request.query["before"]) \
            if request.query.get("before") else None
        flow = request.query.get("flow") or None
        if flow not in (None, "expense", "income"):
            raise schemas.ValidationError("неизвестное направление")
        groups = tuple(request.query.getall("group", []))
        if len(groups) > 200 or any(
            key not in ("none", "transfer") and not key.startswith(("доход:", "расход:"))
            for key in groups
        ):
            raise schemas.ValidationError("некорректный фильтр категорий")
        type_ = request.query.get("type") or None
        if type_ is not None and type_ not in OPERATION_TYPES:
            raise schemas.ValidationError("неизвестный тип операции")
        needs_review = schemas.query_bool(request.query.get("needs_review"))
        category_null = schemas.query_bool(request.query.get("category_null"))
        deleted = schemas.query_bool(request.query.get("deleted"))
        date_filter = schemas.iso_date(request.query["date"]) \
            if request.query.get("date") else None
        date_from = schemas.iso_date(request.query["date_from"]) \
            if request.query.get("date_from") else None
        date_to = schemas.iso_date(request.query["date_to"]) \
            if request.query.get("date_to") else None
        start_ts = await overview_start_ts(request, date_filter or date_from)
        if date_from is not None and date_to is not None and date_from > date_to:
            raise schemas.ValidationError("начало периода не может быть позже конца")
    except schemas.ValidationError as exc:
        return _error(str(exc))

    return web.json_response(await operations_payload(
        before=before,
        groups=groups,
        flow=flow,
        breakdown=request.query.get("breakdown") == "1",
        category=request.query.get("category") or None,
        category_null=category_null,
        type_=type_,
        q=request.query.get("q") or None,
        needs_review=needs_review,
        op_date=date_filter,
        date_from=date_from,
        date_to=date_to,
        deleted=deleted,
        start_ts=start_ts,
    ))


async def create_operation(request: web.Request) -> web.Response:
    idempotency_key = request.headers.get("Idempotency-Key")
    if idempotency_key:
        stored = await queries.get_idempotent_response(idempotency_key)
        if stored is not None:
            status, payload = stored
            return web.json_response(payload, status=status)

    try:
        fields = schemas.operation_create(
            await request.json(), effective_today()
        )
        operation, _ = await operation_service.create_operation(
            **fields, source="tma-ручной",
        )
    except operation_service.MissingCard as exc:
        return _error(str(exc), 404)
    except queries.DebtPaymentError as exc:
        return _error(str(exc), 409)
    except (schemas.ValidationError, ValueError) as exc:
        return _error(str(exc))
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")

    if operation["type"] == "расход":
        await budget_service.notify_after_new_expense(
            request.app.get(BUDGET_BOT_KEY), operation["op_date"]
        )
    payload = schemas.operation_json(operation)
    if idempotency_key:
        # Повторный запрос с тем же ключом в течение 24 часов вернёт этот ответ.
        await queries.save_idempotent_response(idempotency_key, 201, payload)
    return web.json_response(payload, status=201)


async def patch_operation(request: web.Request) -> web.Response:
    try:
        op_id = int(request.match_info["id"])
        current = await queries.get_operation(op_id)
        if current is None:
            return _error("операция не найдена", 404)
        if current.get("source") == "balance_adjustment":
            return _error("корректировку можно только отменить", 409)
        payload = await request.json()
        fields = schemas.operation_patch(payload, current)
    except schemas.CategoryConflict as exc:
        return _error(str(exc), 409)
    except (ValueError, schemas.ValidationError) as exc:
        return _error(str(exc))
    except (web.HTTPBadRequest, TypeError):
        return _error("некорректный JSON")

    try:
        updated = await queries.patch_operation(op_id, fields)
    except queries.DebtPaymentError as exc:
        return _error(str(exc), 409)
    if updated is None:
        return _error("операция не найдена", 404)
    return web.json_response(await annotated_operation_json(updated))


async def confirm_operation(request: web.Request) -> web.Response:
    try:
        op_id = int(request.match_info["id"])
    except ValueError:
        return _error("некорректный id")
    operation = await queries.confirm_operation(op_id)
    if operation is None:
        return _error("операция не найдена", 404)
    return web.json_response(await annotated_operation_json(operation))


async def delete_operation(request: web.Request) -> web.Response:
    try:
        op_id = int(request.match_info["id"])
    except ValueError:
        return _error("некорректный id")
    try:
        operation = await queries.soft_delete_operation(op_id)
    except queries.DebtPaymentError as exc:
        return _error(str(exc), 409)
    if operation is None:
        return _error("операция не найдена", 404)
    return web.json_response({"deleted": True, "id": op_id})


async def restore_operation(request: web.Request) -> web.Response:
    try:
        op_id = int(request.match_info["id"])
    except ValueError:
        return _error("некорректный id")
    try:
        operation = await queries.restore_operation(op_id)
    except queries.DebtPaymentError as exc:
        return _error(str(exc), 409)
    if operation is None:
        return _error("операция не найдена", 404)
    return web.json_response(await annotated_operation_json(operation))


def register(app: web.Application) -> None:
    app.router.add_get("/api/operations", operations)
    app.router.add_post("/api/operations", create_operation)
    app.router.add_patch("/api/operations/{id}", patch_operation)
    app.router.add_post("/api/operations/{id}/confirm", confirm_operation)
    app.router.add_delete("/api/operations/{id}", delete_operation)
    app.router.add_post("/api/operations/{id}/restore", restore_operation)
