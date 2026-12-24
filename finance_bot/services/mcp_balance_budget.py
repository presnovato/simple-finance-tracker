"""Остаток денег и недельный бюджет через MCP: чтение и запись."""

from datetime import datetime, timezone
from decimal import Decimal

from finance_bot.api import schemas
from finance_bot.api.routes.balance import (
    MAX_HISTORY_DAYS,
    _cash_balance_payload,
)
from finance_bot.api.routes.budget import _budget_json, _budget_settings_json
from finance_bot.config import EXPENSE_CATEGORIES
from finance_bot.core.balance import calculate_cash_on_hand
from finance_bot.database import queries
from finance_bot.services import balance as balance_service
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations
from finance_bot.services.mcp_operations import (
    INPUT_ERRORS,
    _idempotent_write,
    _invalid,
)


def effective_today():
    return mcp_operations.effective_today()


async def get_balance() -> dict:
    snapshot = await balance_service.get_snapshot()
    if snapshot is None:
        return {"has_anchor": False}
    return _cash_balance_payload(snapshot)


def _history_bounds(date_from: object, date_to: object):
    start = schemas.iso_date(date_from)
    end = schemas.iso_date(date_to)
    if start > end:
        raise schemas.ValidationError("начало периода не может быть позже конца")
    if (end - start).days >= MAX_HISTORY_DAYS:
        raise schemas.ValidationError("период истории слишком длинный")
    return start, end


async def get_balance_history(date_from: object, date_to: object) -> dict:
    start, end = _history_bounds(date_from, date_to)
    rows = await queries.list_balance_snapshots(start, end)
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "items": [
            {
                "date": row["snapshot_date"].isoformat(),
                "amount": schemas.money_string(row["amount"]),
            }
            for row in rows
        ],
    }


async def get_budget(week_start: object = None) -> dict:
    today = effective_today()
    parsed = (
        None
        if week_start is None or week_start == ""
        else schemas.budget_week_start(week_start, today)
    )
    report = await budget_service.get_budget(parsed, today=today)
    return _budget_json(report)


async def get_settings() -> dict:
    return _budget_settings_json(await budget_service.get_settings())


async def set_anchor(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_set_balance_anchor",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _set_anchor(payload, dry_run=dry_run),
    )


def _anchor_preview(fields: dict, totals: dict) -> dict:
    amount = calculate_cash_on_hand(
        fields["amount"],
        totals["income"],
        totals["expense"],
        totals.get("transfer_in", Decimal("0")),
        totals.get("transfer_out", Decimal("0")),
    )
    return {
        "amount": schemas.money_string(amount),
        "anchor_date": fields["anchor_date"].isoformat(),
        "anchor_amount": schemas.money_string(fields["amount"]),
        "has_anchor": True,
    }


async def _set_anchor(payload: object, *, dry_run: bool) -> dict:
    if not isinstance(payload, dict):
        return _invalid(schemas.ValidationError("ожидается JSON-объект"))
    try:
        if "amount" in payload and not isinstance(payload["amount"], str):
            raise schemas.ValidationError("amount must be a string")
        fields = schemas.balance_anchor(payload, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    current = await balance_service.get_snapshot()
    before = (
        _cash_balance_payload(current)
        if current is not None else {"has_anchor": False}
    )
    if dry_run:
        anchor_ts = datetime.now(timezone.utc).replace(microsecond=0)
        totals = await queries.totals_since(fields["anchor_date"], anchor_ts)
        return {
            "dry_run": True,
            "updated": False,
            "before": before,
            "after": _anchor_preview(fields, totals),
        }
    await balance_service.set_anchor(fields["amount"], fields["anchor_date"])
    snapshot = await balance_service.get_snapshot()
    if snapshot is None:
        raise RuntimeError("не удалось прочитать сохранённый якорь")
    return {"updated": True, "balance": _cash_balance_payload(snapshot)}


async def update_budget_settings(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_update_budget_settings",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _update_budget_settings(payload, dry_run=dry_run),
    )


async def _update_budget_settings(payload: object, *, dry_run: bool) -> dict:
    try:
        if not isinstance(payload, dict):
            raise schemas.ValidationError("ожидается JSON-объект")
        fields = schemas.budget_settings(payload)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    existing = await budget_service.get_settings()
    allowed = set(EXPENSE_CATEGORIES) | {
        item["category"] for item in existing.get("categories", [])
    }
    if any(item["category"] not in allowed for item in fields["categories"]):
        return _invalid(
            schemas.ValidationError(
                "новый лимит можно создать только для активной категории"
            )
        )
    before = _budget_settings_json(existing)
    if dry_run:
        preview = {
            "overall_limit": fields["overall_limit"],
            "categories": budget_service._ordered_categories(
                fields["categories"]
            ),
        }
        return {
            "dry_run": True,
            "updated": False,
            "before": before,
            "after": _budget_settings_json(preview),
        }
    settings = await budget_service.save_settings(
        fields["overall_limit"], fields["categories"], today=effective_today()
    )
    return {"updated": True, "settings": _budget_settings_json(settings)}
