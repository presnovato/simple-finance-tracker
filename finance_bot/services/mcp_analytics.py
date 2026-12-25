"""Сводка, аналитика, поиск операций и крипта через MCP."""

from datetime import date
from decimal import Decimal

from finance_bot.api import schemas
from finance_bot.api.routes.analytics import category_comparison_payload
from finance_bot.api.routes.crypto import crypto_payload
from finance_bot.api.routes.operations import operations_payload
from finance_bot.api.routes.summary import summary_payload
from finance_bot.config import OPERATION_TYPES
from finance_bot.core.crypto import apply_crypto_transaction
from finance_bot.database import queries
from finance_bot.services import crypto as crypto_service
from finance_bot.services import mcp_operations
from finance_bot.services.mcp_operations import (
    INPUT_ERRORS,
    _idempotent_write,
    _invalid,
    _not_found,
    _valid_id,
)

MAX_SEARCH_DAYS = 3660


def effective_today():
    return mcp_operations.effective_today()


async def get_summary(month: object | None = None) -> dict:
    return await summary_payload(month, today=effective_today())


async def get_category_comparison(month: object | None = None) -> dict:
    return await category_comparison_payload(month, today=effective_today())


def _optional_bool(value: object, name: str) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise schemas.ValidationError(f"{name} must be a boolean")
    return value


def _search_date(value: object, name: str) -> date | None:
    if value is None:
        return None
    parsed = schemas.iso_date(value)
    if parsed.isoformat() != value:
        raise schemas.ValidationError(f"{name} должна быть в формате YYYY-MM-DD")
    return parsed


async def search_operations(
    *,
    date_from: object = None,
    date_to: object = None,
    date: object = None,
    type_: object = None,
    category: object = None,
    category_null: object = None,
    q: object = None,
    needs_review: object = None,
    deleted: object = None,
    cursor: object = None,
) -> dict:
    parsed_from = _search_date(date_from, "date_from")
    parsed_to = _search_date(date_to, "date_to")
    op_date = _search_date(date, "date")
    if parsed_from is not None and parsed_to is not None:
        if parsed_from > parsed_to:
            raise schemas.ValidationError(
                "начало периода не может быть позже конца"
            )
        if (parsed_to - parsed_from).days + 1 > MAX_SEARCH_DAYS:
            raise schemas.ValidationError(
                f"период поиска не может превышать {MAX_SEARCH_DAYS} дней"
            )
    if type_ is not None and type_ not in OPERATION_TYPES:
        raise schemas.ValidationError("неизвестный тип операции")
    if category is not None and (
        not isinstance(category, str) or not category.strip()
    ):
        raise schemas.ValidationError("category must be a non-empty string")
    if cursor is not None and (
        not isinstance(cursor, str) or not cursor.strip()
    ):
        raise schemas.ValidationError("cursor must be a non-empty string")
    parsed_cursor = schemas.decode_cursor(cursor) if cursor is not None else None
    category_null = _optional_bool(category_null, "category_null")
    needs_review = _optional_bool(needs_review, "needs_review")
    deleted = _optional_bool(deleted, "deleted")
    query = None
    if q is not None:
        if not isinstance(q, str):
            raise schemas.ValidationError("q должен быть строкой")
        query = q.strip()
        if len(query) > 100:
            raise schemas.ValidationError("q не может быть длиннее 100 символов")
        query = query or None
    return await operations_payload(
        before=parsed_cursor,
        category=category,
        category_null=category_null,
        type_=type_,
        q=query,
        needs_review=needs_review,
        op_date=op_date,
        date_from=parsed_from,
        date_to=parsed_to,
        deleted=deleted,
    )


async def get_crypto() -> dict:
    return await crypto_payload()


async def _holding_for(asset: str) -> dict | None:
    for holding in await queries.list_crypto_holdings():
        if holding["asset"] == asset:
            return holding
    return None


def _transaction_preview(fields: dict) -> dict:
    return {
        "asset": fields["asset"],
        "quantity_delta": schemas.decimal_string(fields["quantity_delta"]),
        "rub_amount": schemas.money_string(fields["rub_amount"]),
        "op_date": fields["op_date"].isoformat(),
        "operation_id": None,
        "comment": fields["comment"],
    }


def _operation_preview(fields: dict) -> dict:
    direction = "out" if fields["quantity_delta"] > 0 else "in"
    comment = fields["comment"] or (
        f"Покупка {fields['asset']}"
        if direction == "out"
        else f"Продажа {fields['asset']}"
    )
    return schemas.operation_json({
        "op_date": fields["op_date"],
        "type": "перевод",
        "amount": fields["rub_amount"],
        "category": None,
        "comment": comment,
        "account": None,
        "transfer_direction": direction,
        "source": "tma-крипта",
        "needs_review": False,
    })


async def create_crypto_transaction(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_create_crypto_transaction",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _create_crypto_transaction(payload, dry_run=dry_run),
    )


async def _create_crypto_transaction(
    payload: object, *, dry_run: bool
) -> dict:
    try:
        if not isinstance(payload, dict):
            raise schemas.ValidationError("ожидается JSON-объект")
        if "rub_amount" in payload and not isinstance(payload["rub_amount"], str):
            raise schemas.ValidationError("rub_amount must be a string")
        fields = schemas.crypto_transaction_create(payload, effective_today())
        holding = await _holding_for(fields["asset"])
        current_quantity = (
            holding["quantity"] if holding is not None else Decimal("0")
        )
        new_quantity = apply_crypto_transaction(
            current_quantity, fields["quantity_delta"]
        )
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        return {
            "dry_run": True,
            "created": False,
            "transaction": _transaction_preview(fields),
            "operation": _operation_preview(fields),
            "holding": {
                "asset": fields["asset"],
                "quantity": schemas.decimal_string(new_quantity),
                "previous_quantity": schemas.decimal_string(current_quantity),
                "created": holding is None,
            },
        }
    transaction = await queries.insert_crypto_transaction(**fields)
    operation = await queries.get_operation(transaction["operation_id"])
    updated_holding = await _holding_for(fields["asset"])
    return {
        "created": True,
        "transaction": schemas.crypto_transaction_json(transaction),
        "operation": (
            schemas.operation_json(operation) if operation is not None else None
        ),
        "holding": (
            schemas.crypto_holding_json(updated_holding)
            if updated_holding is not None else None
        ),
        "replayed": False,
    }


async def set_crypto_holding(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_set_crypto_holding",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _set_crypto_holding(payload, dry_run=dry_run),
    )


async def _set_crypto_holding(payload: object, *, dry_run: bool) -> dict:
    try:
        if not isinstance(payload, dict):
            raise schemas.ValidationError("ожидается JSON-объект")
        unknown = set(payload) - {"asset", "quantity"}
        if unknown:
            raise schemas.ValidationError(
                f"неизвестные поля: {', '.join(sorted(unknown))}"
            )
        asset = schemas.crypto_asset(payload.get("asset"))
        fields = schemas.crypto_holding_patch({"quantity": payload.get("quantity")})
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    current = await _holding_for(asset)
    before = schemas.crypto_holding_json(current) if current is not None else None
    if dry_run:
        preview = {"asset": asset, "quantity": fields["quantity"], "updated_at": None}
        if current is not None:
            preview["updated_at"] = current.get("updated_at")
        return {
            "dry_run": True,
            "updated": False,
            "created": current is None,
            "before": before,
            "after": schemas.crypto_holding_json(preview),
        }
    holding = await queries.patch_crypto_holding(asset, fields["quantity"])
    if holding is None:
        return _not_found()
    return {
        "updated": True,
        "created": current is None,
        "holding": schemas.crypto_holding_json(holding),
    }


async def delete_crypto_transaction(
    transaction_id: object,
    *,
    confirm: object = None,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    return await _idempotent_write(
        "finance_delete_crypto_transaction",
        idempotency_key,
        {"id": transaction_id, "confirm": confirm},
        dry_run=dry_run,
        action=lambda: _delete_crypto_transaction(
            transaction_id, confirm=confirm, dry_run=dry_run
        ),
    )


async def _delete_crypto_transaction(
    transaction_id: object, *, confirm: object, dry_run: bool
) -> dict:
    if not _valid_id(transaction_id):
        return _not_found()
    transaction = await queries.get_crypto_transaction(transaction_id)
    if transaction is None:
        return _not_found()
    asset = transaction["asset"]
    holding = await _holding_for(asset)
    current_quantity = holding["quantity"] if holding is not None else Decimal("0")
    try:
        new_quantity = apply_crypto_transaction(
            current_quantity, -Decimal(str(transaction["quantity_delta"]))
        )
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    preview_transaction = schemas.crypto_transaction_json(transaction)
    holding_preview = {
        "asset": asset,
        "quantity": schemas.decimal_string(current_quantity),
        "new_quantity": schemas.decimal_string(new_quantity),
    }
    if confirm is not True:
        return {
            "error": "confirmation_required",
            "transaction": preview_transaction,
            "holding": holding_preview,
        }
    if dry_run:
        return {
            "dry_run": True,
            "deleted": False,
            "transaction": preview_transaction,
            "holding": holding_preview,
        }
    deleted = await queries.delete_crypto_transaction(transaction_id)
    if deleted is None:
        return _not_found()
    updated_holding = await _holding_for(asset)
    return {
        "deleted": True,
        "transaction": schemas.crypto_transaction_json(deleted),
        "holding": (
            schemas.crypto_holding_json(updated_holding)
            if updated_holding is not None else None
        ),
    }


async def set_crypto_overview_visibility(
    visible: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    return await _idempotent_write(
        "finance_set_crypto_overview_visibility",
        idempotency_key,
        {"visible": visible},
        dry_run=dry_run,
        action=lambda: _set_crypto_overview_visibility(visible, dry_run=dry_run),
    )


async def _set_crypto_overview_visibility(
    visible: object, *, dry_run: bool
) -> dict:
    try:
        value = schemas.crypto_overview_patch({"visible": visible})
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    current = await crypto_service.is_overview_visible()
    if dry_run:
        return {
            "dry_run": True,
            "updated": False,
            "before": {"overview_visible": current},
            "after": {"overview_visible": value},
        }
    await crypto_service.set_overview_visible(value)
    return {"updated": True, "overview_visible": value}
