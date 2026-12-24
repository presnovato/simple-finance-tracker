"""Операции записи для MCP: валидация, дубли, карты, уведомления."""

from decimal import InvalidOperation

from finance_bot.api import schemas
from finance_bot.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES, OPERATION_TYPES
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import operations as operation_service

MAX_SQLITE_INT = 2**63 - 1
PATCH_FIELDS = {
    "amount", "category", "op_date", "type", "comment", "account", "note",
    "transfer_direction",
}
INPUT_ERRORS = (schemas.ValidationError, ValueError, InvalidOperation)


def _invalid(exc: ValueError) -> dict:
    return {"error": "invalid_tool_request", "detail": str(exc)}


def _debt_error(exc: queries.DebtPaymentError) -> dict:
    return {"error": "debt_rule_violation", "detail": str(exc)}


def _not_found() -> dict:
    return {"error": "not_found"}


def _valid_id(op_id: object) -> bool:
    return (
        not isinstance(op_id, bool)
        and isinstance(op_id, int)
        and 0 < op_id <= MAX_SQLITE_INT
    )


def _expected_matches(current: dict, expected: object) -> bool:
    if expected is None:
        return True
    if not isinstance(expected, dict):
        raise schemas.ValidationError("expected должен быть объектом")
    unknown = set(expected) - PATCH_FIELDS
    if unknown:
        raise schemas.ValidationError(
            f"неизвестные поля expected: {', '.join(sorted(unknown))}"
        )
    for field, value in expected.items():
        if field == "amount":
            expected_value = schemas.money(value)
            actual_value = current["amount"]
        elif field == "op_date":
            expected_value = schemas.iso_date(value)
            actual_value = current["op_date"]
        elif field == "transfer_direction":
            expected_value = schemas.transfer_direction(value)
            actual_value = current.get("transfer_direction")
        else:
            if value is not None and not isinstance(value, str):
                raise schemas.ValidationError(f"поле expected {field} должно быть строкой")
            if field == "type" and value not in OPERATION_TYPES:
                raise schemas.ValidationError("неизвестный тип операции в expected")
            expected_value = value.strip() or None if isinstance(value, str) else value
            actual_value = current.get(field)
        if expected_value != actual_value:
            return False
    return True


def _validate_final(fields: dict, current: dict) -> None:
    final_date = fields.get("op_date", current["op_date"])
    if final_date > effective_today():
        raise schemas.ValidationError("дата операции не может быть в будущем")
    if "category" in fields or "type" in fields:
        final_type = fields.get("type", current["type"])
        final_category = fields.get("category", current.get("category"))
        # operation_patch уже обнуляет категорию перевода.
        if final_type != "перевод":
            allowed = (
                EXPENSE_CATEGORIES if final_type == "расход" else INCOME_CATEGORIES
            )
            if final_category not in allowed:
                raise schemas.ValidationError("неизвестная категория операции")


def _preview_create(fields: dict) -> dict:
    preview = {
        "op_date": fields["op_date"],
        "type": fields["type_"],
        "amount": fields["amount"],
        "category": fields["category"],
        "comment": fields["comment"],
        "account": fields["account"],
        "transfer_direction": fields["transfer_direction"],
        "needs_review": False,
        "source": "mcp",
    }
    return schemas.operation_json(preview)


async def _card_preview(fields: dict) -> dict:
    preview = _preview_create(fields)
    card_command = await operation_service.resolve_card_command(
        type_=fields["type_"],
        amount=fields["amount"],
        category=fields["category"],
        comment=fields["comment"],
        transfer_direction=fields["transfer_direction"],
    )
    if card_command is None:
        return preview
    command, card = card_command
    if command["status"] == "repayment":
        if fields["amount"] > card["balance"]:
            raise queries.DebtPaymentError("погашение больше текущего долга карты")
        preview.update(type="перевод", category=None, transfer_direction="out")
    else:
        preview.update(type="расход", category=command["category"])
    # post_card_operation не сохраняет account.
    preview["account"] = None
    return preview


async def create(
    payload: object,
    *,
    dry_run: bool = False,
    allow_duplicate: bool = False,
    bot=None,
) -> dict:
    try:
        fields = schemas.operation_create(payload, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)

    duplicate_id = await queries.find_possible_duplicates(
        fields["op_date"], fields["amount"], fields["type_"], fields["category"]
    )
    if duplicate_id is not None and allow_duplicate is not True:
        duplicate = await queries.get_operation(duplicate_id)
        result = {
            "error": "possible_duplicate",
            "duplicate_id": duplicate_id,
            "duplicate": (
                schemas.operation_json(duplicate) if duplicate is not None else None
            ),
        }
        return result

    try:
        if dry_run:
            return {
                "dry_run": True,
                "created": False,
                "operation": await _card_preview(fields),
            }
        operation, _ = await operation_service.create_operation(
            **fields, source="mcp",
        )
    except operation_service.MissingCard:
        return {"error": "card_not_found"}
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)

    if operation["type"] == "расход":
        await budget_service.notify_after_new_expense(bot, operation["op_date"])
    return {
        "created": True,
        "operation": schemas.operation_json(operation),
        "replayed": False,
    }


async def update(
    op_id: object,
    changes: object,
    *,
    expected: object = None,
    dry_run: bool = False,
) -> dict:
    if not _valid_id(op_id):
        return _not_found()
    current = await queries.get_operation(op_id)
    if current is None:
        return _not_found()
    try:
        fields = schemas.operation_patch(changes, current)
        _validate_final(fields, current)
        if not _expected_matches(current, expected):
            return {"error": "conflict"}
    except INPUT_ERRORS as exc:
        return _invalid(exc)

    try:
        updated = await queries.patch_operation(op_id, fields, dry_run=dry_run)
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except ValueError as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    result = {"operation": schemas.operation_json(updated)}
    if dry_run:
        result.update(dry_run=True, updated=False)
    else:
        result["updated"] = True
    return result


async def confirm(op_id: object) -> dict:
    if not _valid_id(op_id):
        return _not_found()
    operation = await queries.confirm_operation(op_id)
    if operation is None:
        return _not_found()
    return {"confirmed": True, "operation": schemas.operation_json(operation)}


async def delete(op_id: object, *, confirm: object = None) -> dict:
    if not _valid_id(op_id):
        return _not_found()
    current = await queries.get_operation(op_id, include_deleted=True)
    if current is None:
        return _not_found()
    links = await queries.operation_links(op_id)
    if current["deleted_at"] is not None:
        result = {"deleted": True, "already_deleted": True}
        if links:
            result["links"] = links
        return result
    if confirm is not True:
        result = {
            "error": "confirmation_required",
            "operation": schemas.operation_json(current),
        }
        if links:
            result["links"] = links
        return result
    try:
        operation = await queries.soft_delete_operation(op_id)
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    if operation is None:
        return _not_found()
    result = {"deleted": True, "id": op_id}
    if links:
        result["links"] = links
    return result


async def restore(op_id: object) -> dict:
    if not _valid_id(op_id):
        return _not_found()
    current = await queries.get_operation(op_id, include_deleted=True)
    if current is None:
        return _not_found()
    if current["deleted_at"] is None:
        return {"restored": False, "already_active": True}
    try:
        operation = await queries.restore_operation(op_id)
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    if operation is None:
        return _not_found()
    return {"restored": True, "operation": schemas.operation_json(operation)}
