"""Личные долги через MCP: чтение и запись."""

from finance_bot.api import schemas
from finance_bot.database import queries
from finance_bot.database.queries.personal_debts import validate_ledger_patch
from finance_bot.services import mcp_operations
from finance_bot.services.mcp_operations import (
    INPUT_ERRORS,
    _debt_error,
    _idempotent_write,
    _invalid,
    _not_found,
    _valid_id,
)

PERSONAL_DEBT_PATCH_FIELDS = {
    "person", "direction", "principal", "balance", "opened_at",
    "due_date", "comment", "status",
}
MONEY_FIELDS = ("principal", "balance")


def effective_today():
    return mcp_operations.effective_today()


async def list_debts(status: str | None = None, *, archived: bool = False) -> dict:
    rows = await queries.list_personal_debts(status, archived=archived)
    return {"items": [schemas.operation_json(row) for row in rows]}


async def get_debt(debt_id: int) -> dict | None:
    debt = await queries.get_personal_debt(debt_id)
    if debt is None:
        return None
    result = schemas.operation_json(debt)
    history = await queries.personal_debt_history(debt_id)
    result["payments"] = [schemas.operation_json(row) for row in history]
    return result


def _money_strings(payload: dict, fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in payload and not isinstance(payload[field], str):
            raise schemas.ValidationError(f"{field} must be a string")


def _expected_matches(current: dict, expected: object) -> bool:
    if expected is None:
        return True
    if not isinstance(expected, dict):
        raise schemas.ValidationError("expected должен быть объектом")
    unknown = set(expected) - PERSONAL_DEBT_PATCH_FIELDS
    if unknown:
        raise schemas.ValidationError(
            f"неизвестные поля expected: {', '.join(sorted(unknown))}"
        )
    for field, value in expected.items():
        if field == "principal":
            if not isinstance(value, str):
                raise schemas.ValidationError("principal must be a string")
            expected_value = schemas.money(value)
            actual_value = current["principal"]
        elif field == "balance":
            if not isinstance(value, str):
                raise schemas.ValidationError("balance must be a string")
            expected_value = schemas.nonnegative_money(value)
            actual_value = current["balance"]
        elif field == "opened_at":
            expected_value = schemas.iso_date(value)
            actual_value = current["opened_at"]
        elif field == "due_date":
            expected_value = None if value in (None, "") else schemas.iso_date(value)
            actual_value = current.get("due_date")
        elif field == "comment":
            if value is not None and not isinstance(value, str):
                raise schemas.ValidationError("поле expected comment должно быть строкой")
            expected_value = value.strip() or None if isinstance(value, str) else value
            actual_value = current.get("comment")
        elif field == "person":
            if not isinstance(value, str):
                raise schemas.ValidationError("поле expected person должно быть строкой")
            expected_value = value.strip() or None
            actual_value = current.get("person")
        elif field == "direction":
            if value not in {"owed_to_me", "i_owe"}:
                raise schemas.ValidationError("неизвестное направление долга")
            expected_value = value
            actual_value = current.get("direction")
        else:
            if value not in {"open", "closed"}:
                raise schemas.ValidationError("неизвестный статус личного долга")
            expected_value = value
            actual_value = current.get("status")
        if expected_value != actual_value:
            return False
    return True


async def create(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_create_personal_debt",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _create(payload, dry_run=dry_run),
    )


async def _create(payload: object, *, dry_run: bool) -> dict:
    try:
        if isinstance(payload, dict):
            _money_strings(payload, ("principal",))
            # S09 MCP create records an existing debt without moving cash.
            data = {**payload, "cash_effect": "already_in_balance"}
        else:
            data = payload
        fields = schemas.personal_debt_create(data, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        preview = {
            "person": fields["person"],
            "direction": fields["direction"],
            "principal": fields["principal"],
            "balance": fields["principal"],
            "opened_at": fields["opened_at"],
            "due_date": fields["due_date"],
            "comment": fields["comment"],
            "status": "open",
            "operation_id": fields["operation_id"],
            "archived": False,
            "cash_effect": fields["cash_effect"],
        }
        return {
            "dry_run": True,
            "created": False,
            "debt": schemas.operation_json(preview),
        }
    try:
        debt = await queries.insert_personal_debt(**fields)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    return {
        "created": True,
        "debt": schemas.operation_json(debt),
        "replayed": False,
    }


async def update(
    debt_id: object,
    changes: object,
    *,
    idempotency_key: object = None,
    expected: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = {"id": debt_id, "changes": changes}
    if expected is not None:
        arguments["expected"] = expected
    return await _idempotent_write(
        "finance_update_personal_debt",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _update(
            debt_id, changes, expected=expected, dry_run=dry_run
        ),
    )


async def _update(
    debt_id: object,
    changes: object,
    *,
    expected: object,
    dry_run: bool,
) -> dict:
    if not _valid_id(debt_id):
        return _not_found()
    current = await queries.get_personal_debt(debt_id)
    if current is None:
        return _not_found()
    try:
        if not isinstance(changes, dict):
            raise schemas.ValidationError("changes must be an object")
        _money_strings(changes, MONEY_FIELDS)
        fields = schemas.personal_debt_patch(changes, current)
        validate_ledger_patch(current, fields)
        if expected is not None:
            if not isinstance(expected, dict):
                raise schemas.ValidationError("expected должен быть объектом")
            _money_strings(expected, MONEY_FIELDS)
        if not _expected_matches(current, expected):
            return {"error": "conflict"}
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    preview = {**current, **fields}
    if "balance" in fields and "status" not in fields:
        preview["status"] = "closed" if fields["balance"] <= 0 else "open"
    if dry_run:
        return {
            "dry_run": True,
            "updated": False,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(preview),
        }
    try:
        updated = await queries.patch_personal_debt(debt_id, fields)
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    return {"updated": True, "debt": schemas.operation_json(updated)}


async def set_archived(
    debt_id: object,
    archived: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = {"id": debt_id, "archived": archived}
    return await _idempotent_write(
        "finance_set_personal_debt_archived",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _set_archived(debt_id, archived, dry_run=dry_run),
    )


async def _set_archived(
    debt_id: object,
    archived: object,
    *,
    dry_run: bool,
) -> dict:
    if not isinstance(archived, bool):
        return _invalid(schemas.ValidationError("archived must be a boolean"))
    if not _valid_id(debt_id):
        return _not_found()
    current = await queries.get_personal_debt(debt_id)
    if current is None:
        return _not_found()
    already = bool(current.get("archived")) == archived
    if dry_run:
        preview = {**current, "archived": archived}
        result = {
            "dry_run": True,
            "archived": archived,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(preview),
        }
        if already:
            key = "already_archived" if archived else "already_active"
            result[key] = True
        return result
    if already:
        result = {"archived": archived}
        key = "already_archived" if archived else "already_active"
        result[key] = True
        return result
    try:
        updated = await queries.set_personal_debt_archived(debt_id, archived)
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    return {"archived": archived, "debt": schemas.operation_json(updated)}


def _check_payment_rules(debt: dict, fields: dict) -> None:
    if debt["archived"]:
        raise queries.DebtPaymentError("архивный долг нельзя оплачивать")
    if debt["status"] != "open":
        raise queries.DebtPaymentError("закрытый долг нельзя оплачивать")
    amount = fields["amount"]
    if amount <= 0:
        raise queries.DebtPaymentError("сумма платежа должна быть больше нуля")
    if amount > debt["balance"]:
        raise queries.DebtPaymentError("платёж не может быть больше остатка")


async def pay(
    debt_id: object,
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = {"id": debt_id}
    if isinstance(payload, dict):
        arguments.update(payload)
    else:
        arguments["payload"] = payload
    return await _idempotent_write(
        "finance_pay_personal_debt",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _pay(
            debt_id, payload, idempotency_key=idempotency_key, dry_run=dry_run
        ),
    )


async def _pay(
    debt_id: object,
    payload: object,
    *,
    idempotency_key: object,
    dry_run: bool,
) -> dict:
    if not _valid_id(debt_id):
        return _not_found()
    if not isinstance(payload, dict):
        return _invalid(schemas.ValidationError("ожидается JSON-объект"))
    data = dict(payload)
    if "amount" not in data or data.get("amount") is None:
        return _invalid(schemas.ValidationError("amount обязателен"))
    if not isinstance(data["amount"], str):
        return _invalid(schemas.ValidationError("amount must be a string"))
    data["idempotency_key"] = idempotency_key
    try:
        fields = schemas.debt_payment(data, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if fields["payment_type"] != "regular":
        return {
            "error": "invalid_tool_request",
            "detail": "досрочный платёж доступен только для кредитов",
        }
    if dry_run:
        current = await queries.get_personal_debt(debt_id)
        if current is None:
            return _not_found()
        try:
            _check_payment_rules(current, fields)
        except queries.DebtPaymentError as exc:
            return _debt_error(exc)
        new_balance = current["balance"] - fields["amount"]
        after = {
            **current,
            "balance": new_balance,
            "status": "closed" if new_balance <= 0 else "open",
        }
        return {
            "dry_run": True,
            "paid": False,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(after),
            "operation_created": fields["cash_effect"] == "movement",
        }
    try:
        updated = await queries.create_personal_debt_payment(
            debt_id,
            fields["date"],
            fields["amount"],
            fields["idempotency_key"],
            cash_effect=fields["cash_effect"],
        )
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    return {"paid": True, "debt": schemas.operation_json(updated)}
