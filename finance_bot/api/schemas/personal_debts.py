"""Валидация личных долгов и их журнала."""

from datetime import date

from ._common import (
    ValidationError,
    _nullable_date,
    _payload,
    _required_text,
    _text,
    iso_date,
    money,
    nonnegative_money,
)


def _cash_effect(value: object) -> str:
    result = value if value is not None else "movement"
    if result not in {"movement", "already_in_balance"}:
        raise ValidationError("неизвестный денежный эффект платежа")
    return result


def personal_debt_create(payload: object, today: date) -> dict:
    data = _payload(payload, {
        "person", "direction", "principal", "opened_at", "due_date", "comment",
        "cash_effect", "idempotency_key",
    }, require_values=False)
    direction = data.get("direction")
    if direction not in {"owed_to_me", "i_owe"}:
        raise ValidationError("неизвестное направление долга")
    return {
        "person": _required_text(data.get("person"), "person", 120),
        "direction": direction,
        "principal": money(data.get("principal")),
        "opened_at": iso_date(data["opened_at"]) if data.get("opened_at") else today,
        "due_date": _nullable_date(data.get("due_date"), "due_date"),
        "comment": _text(data.get("comment"), "comment", 500),
        "operation_id": None,
        "cash_effect": _cash_effect(data.get("cash_effect")),
        "idempotency_key": _text(
            data.get("idempotency_key"), "idempotency_key", 120
        ),
    }


def personal_debt_advance(payload: object, today: date) -> dict:
    data = _payload(payload, {
        "amount", "date", "idempotency_key", "cash_effect",
    }, require_values=False)
    return {
        "amount": money(data.get("amount")),
        "date": iso_date(data["date"]) if data.get("date") else today,
        "idempotency_key": _text(
            data.get("idempotency_key"), "idempotency_key", 120
        ),
        "cash_effect": _cash_effect(data.get("cash_effect")),
    }


def personal_debt_patch(payload: object, current: dict) -> dict:
    data = _payload(payload, {
        "person", "direction", "principal", "balance", "opened_at",
        "due_date", "comment", "status",
    })
    result: dict = {}
    if "person" in data:
        result["person"] = _required_text(data["person"], "person", 120)
    if "direction" in data:
        if data["direction"] not in {"owed_to_me", "i_owe"}:
            raise ValidationError("неизвестное направление долга")
        result["direction"] = data["direction"]
    if "principal" in data:
        result["principal"] = money(data["principal"])
    if "balance" in data:
        result["balance"] = nonnegative_money(data["balance"])
    if "opened_at" in data:
        result["opened_at"] = iso_date(data["opened_at"])
    if "due_date" in data:
        result["due_date"] = _nullable_date(data["due_date"], "due_date")
    if "comment" in data:
        result["comment"] = _text(data["comment"], "comment", 500)
    if "status" in data:
        if data["status"] not in {"open", "closed"}:
            raise ValidationError("неизвестный статус личного долга")
        result["status"] = data["status"]
    final_principal = result.get("principal", current["principal"])
    if (
        final_principal != current["principal"]
        and current.get("ledger_locked") is False
        and current["balance"] == current["principal"]
    ):
        result.setdefault("balance", final_principal)
        result.setdefault("status", current["status"])
    final_balance = result.get("balance", current["balance"])
    if final_principal < final_balance:
        raise ValidationError("principal не может быть меньше текущего остатка")
    return result
