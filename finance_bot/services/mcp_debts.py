"""Кредиты и кредитные карты через MCP: чтение и правка без движения денег."""

import sqlite3
from decimal import Decimal, InvalidOperation

from finance_bot.api import schemas
from finance_bot.api.routes.debts import _debt_with_forecast, debts_summary_data
from finance_bot.core.credit_cards import normalize_card_tag
from finance_bot.database import queries
from finance_bot.database.queries.debts import _next_payment_after, _stored_debt, _with_card_minimum
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations
from finance_bot.services.mcp_operations import (
    INPUT_ERRORS,
    _debt_error,
    _idempotent_write,
    _invalid,
    _not_found,
    _valid_id,
)

DEBT_PATCH_FIELDS = {
    "creditor", "loan_name", "contract_ref", "principal", "rate",
    "min_payment", "minimum_payment_percent", "credit_limit", "next_payment_amount", "opened_at", "next_payment_date",
    "priority", "due_date", "maturity_date", "status", "card_tag",
}
STRING_FIELDS = (
    "creditor", "loan_name", "contract_ref", "principal", "rate",
    "min_payment", "minimum_payment_percent", "credit_limit", "next_payment_amount", "opened_at", "next_payment_date",
    "due_date", "maturity_date", "kind", "card_tag",
)


def effective_today():
    return mcp_operations.effective_today()


async def list_debts(status: str | None = None, *, archived: bool = False) -> dict:
    rows = await queries.list_debts(status, archived=archived)
    return {"items": [await _debt_with_forecast(row) for row in rows]}


async def get_debt(debt_id: int) -> dict | None:
    debt = await queries.get_debt(debt_id)
    if debt is None:
        return None
    result = await _debt_with_forecast(debt)
    history = await queries.debt_history(debt_id)
    result["history"] = [schemas.operation_json(row) for row in history]
    return result


async def get_summary() -> dict:
    return await debts_summary_data()


def _check_strings(payload: dict) -> None:
    for field in STRING_FIELDS:
        if (
            field in payload
            and payload[field] is not None
            and not isinstance(payload[field], str)
        ):
            raise schemas.ValidationError(f"{field} must be a string")


def _rate_expected(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(value).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise schemas.ValidationError("некорректная ставка") from exc
    return result


def _priority_expected(value: object) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise schemas.ValidationError("priority должен быть целым числом")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise schemas.ValidationError("priority должен быть целым числом") from exc
    if str(result) != str(value).strip() or not 1 <= result <= 999:
        raise schemas.ValidationError("priority должен быть целым числом от 1 до 999")
    return result


def _expected_matches(current: dict, expected: object) -> bool:
    if expected is None:
        return True
    if not isinstance(expected, dict):
        raise schemas.ValidationError("expected должен быть объектом")
    unknown = set(expected) - DEBT_PATCH_FIELDS
    if unknown:
        raise schemas.ValidationError(
            f"неизвестные поля expected: {', '.join(sorted(unknown))}"
        )
    for field, value in expected.items():
        if field == "principal":
            expected_value = schemas.money(value)
            actual_value = current["principal"]
        elif field in {"min_payment", "next_payment_amount", "credit_limit"}:
            expected_value = None if value in (None, "") else schemas.money(value)
            actual_value = current.get(field)
        elif field in {"rate", "minimum_payment_percent"}:
            expected_value = _rate_expected(value)
            actual_value = current.get(field)
        elif field in {"opened_at", "next_payment_date", "due_date", "maturity_date"}:
            expected_value = None if value in (None, "") else schemas.iso_date(value)
            actual_field = {
                "opened_at": "opened_at",
                "next_payment_date": "next_payment_date",
                "due_date": "due_date",
                "maturity_date": "due_date",
            }[field]
            actual_value = current.get(actual_field)
        elif field == "priority":
            expected_value = _priority_expected(value)
            actual_value = current.get("priority")
        elif field == "status":
            if value not in {"active", "closed"}:
                raise schemas.ValidationError("неизвестный статус кредита")
            expected_value = value
            actual_value = current.get("status")
        elif field == "card_tag":
            if not isinstance(value, str):
                raise schemas.ValidationError("тег карты должен быть строкой")
            try:
                expected_value = normalize_card_tag(value)
            except ValueError as exc:
                raise schemas.ValidationError(str(exc)) from exc
            actual_value = current.get("card_tag")
        else:
            expected_value = value.strip() or None if isinstance(value, str) else value
            actual_value = current.get(field)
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
        "finance_create_debt",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _create(payload, dry_run=dry_run),
    )


async def _create(payload: object, *, dry_run: bool) -> dict:
    try:
        if isinstance(payload, dict):
            _check_strings(payload)
        fields = schemas.debt_create(payload)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        preview = {
            **fields,
            "balance": fields["principal"],
            "status": "active",
            "archived": False,
            "payment_count": 0,
            "history_count": 0,
        }
        return {
            "dry_run": True,
            "created": False,
            "debt": schemas.operation_json(_with_card_minimum(preview)),
        }
    try:
        debt = await queries.insert_debt(**fields)
    except sqlite3.IntegrityError:
        return {"error": "conflict", "detail": "карта с таким тегом уже есть"}
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    return {
        "created": True,
        "debt": await _debt_with_forecast(debt),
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
        "finance_update_debt",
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
    stored = await _stored_debt(debt_id)
    if stored is None:
        return _not_found()
    current = _with_card_minimum(stored.copy())
    try:
        if not isinstance(changes, dict):
            raise schemas.ValidationError("changes must be an object")
        _check_strings(changes)
        fields = schemas.debt_patch(changes, current)
        if expected is not None:
            if not isinstance(expected, dict):
                raise schemas.ValidationError("expected должен быть объектом")
            _check_strings(expected)
        if not _expected_matches(current, expected):
            return {"error": "conflict"}
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        preview = _with_card_minimum({**stored, **fields})
        return {
            "dry_run": True,
            "updated": False,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(preview),
        }
    try:
        updated = await queries.patch_debt(debt_id, fields)
    except sqlite3.IntegrityError:
        return {"error": "conflict", "detail": "карта с таким тегом уже есть"}
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    if updated is None:
        return _not_found()
    return {"updated": True, "debt": await _debt_with_forecast(updated)}


async def adjust(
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
        "finance_adjust_debt_balance",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _adjust(debt_id, payload, dry_run=dry_run),
    )


async def _adjust(
    debt_id: object,
    payload: object,
    *,
    dry_run: bool,
) -> dict:
    if not _valid_id(debt_id):
        return _not_found()
    if not isinstance(payload, dict):
        return _invalid(schemas.ValidationError("ожидается JSON-объект"))
    current = await queries.get_debt(debt_id)
    if current is None:
        return _not_found()
    try:
        if "balance" in payload and not isinstance(payload["balance"], str):
            raise schemas.ValidationError("balance must be a string")
        fields = schemas.debt_adjust(payload, effective_today(), current)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if current["archived"]:
        return _debt_error(
            queries.DebtPaymentError("архивный долг нельзя корректировать")
        )
    after = _with_card_minimum({**current, "balance": fields["balance"]})
    after["status"] = (
        "closed"
        if current.get("kind") != "credit_card" and fields["balance"] <= 0
        else "active"
    )
    difference = fields["balance"] - current["balance"]
    if dry_run:
        return {
            "dry_run": True,
            "adjusted": False,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(after),
            "difference": schemas.money_string(difference),
        }
    try:
        updated = await queries.adjust_debt_balance(
            debt_id, fields["balance"], fields["date"], fields["reason"]
        )
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    return {
        "adjusted": True,
        "debt": await _debt_with_forecast(updated),
        "difference": schemas.money_string(difference),
    }


async def set_archived(
    debt_id: object,
    archived: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = {"id": debt_id, "archived": archived}
    return await _idempotent_write(
        "finance_set_debt_archived",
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
    current = await queries.get_debt(debt_id)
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
        updated = await queries.set_debt_archived(debt_id, archived)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if updated is None:
        return _not_found()
    return {"archived": archived, "debt": await _debt_with_forecast(updated)}


def _check_payment_rules(debt: dict, fields: dict) -> None:
    if debt["archived"]:
        raise queries.DebtPaymentError("архивный долг нельзя оплачивать")
    if debt.get("kind") == "credit_card":
        raise queries.DebtPaymentError(
            "кредитную карту оплачивают через покупку или погашение"
        )
    if debt["status"] != "active":
        raise queries.DebtPaymentError("закрытый долг нельзя оплачивать")
    if fields["amount"] <= 0:
        raise queries.DebtPaymentError("сумма платежа должна быть больше нуля")
    principal_amount = fields["principal_amount"]
    if principal_amount is not None and principal_amount > debt["balance"]:
        raise queries.DebtPaymentError(
            "часть платежа в тело не может быть больше остатка"
        )


def _payment_date(payload: object):
    if isinstance(payload, dict) and payload.get("date"):
        return schemas.iso_date(payload["date"])
    return effective_today()


async def pay(
    debt_id: object,
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
    bot=None,
) -> dict:
    arguments = {"id": debt_id}
    if isinstance(payload, dict):
        arguments.update(payload)
    else:
        arguments["payload"] = payload
    result = await _idempotent_write(
        "finance_pay_debt",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _pay(
            debt_id, payload, idempotency_key=idempotency_key, dry_run=dry_run
        ),
    )
    if (
        result.get("paid") is True
        and result.get("replayed") is not True
        and result.get("operation_created") is True
    ):
        await budget_service.notify_after_new_expense(bot, _payment_date(payload))
    return result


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
    if (
        "principal_amount" in data
        and data["principal_amount"] is not None
        and not isinstance(data["principal_amount"], str)
    ):
        return _invalid(
            schemas.ValidationError("principal_amount must be a string")
        )
    data["idempotency_key"] = idempotency_key
    try:
        fields = schemas.debt_payment(data, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        current = await queries.get_debt(debt_id)
        if current is None:
            return _not_found()
        try:
            _check_payment_rules(current, fields)
        except queries.DebtPaymentError as exc:
            return _debt_error(exc)
        applied_principal = fields["principal_amount"] or Decimal("0")
        new_balance = current["balance"] - applied_principal
        after = {
            **current,
            "balance": new_balance,
            "status": "closed" if new_balance <= 0 else "active",
            "next_payment_date": _next_payment_after(
                current, fields["payment_type"], fields["date"]
            ),
        }
        return {
            "dry_run": True,
            "paid": False,
            "before": schemas.operation_json(current),
            "after": schemas.operation_json(after),
            "operation_created": fields["cash_effect"] == "movement",
        }
    try:
        payment = await queries.create_debt_payment(
            debt_id,
            fields["date"],
            fields["amount"],
            fields["idempotency_key"],
            fields["payment_type"],
            cash_effect=fields["cash_effect"],
            principal_amount=fields["principal_amount"],
            return_operation_details=True,
        )
    except queries.DebtPaymentError as exc:
        return _debt_error(exc)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if payment is None:
        return _not_found()
    return {
        "paid": True,
        "debt": await _debt_with_forecast(payment["debt"]),
        "operation_created": payment.get("operation_created", False),
    }
