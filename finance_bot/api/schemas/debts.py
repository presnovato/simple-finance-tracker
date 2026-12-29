"""Валидация кредитов.

Выделено из ``schemas.py`` при разбиении oversized-модуля; код перенесён без
изменений.
"""

from datetime import date
from decimal import Decimal

from finance_bot.core.credit_cards import normalize_card_tag

from ._common import (
    ValidationError,
    _nullable_date,
    _payload,
    _percentage,
    _priority,
    _rate,
    _required_text,
    _text,
    iso_date,
    money,
    nonnegative_money,
)


def _credit_limit(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    return money(value)


def debt_create(payload: object) -> dict:
    data = _payload(payload, {
        "creditor", "loan_name", "contract_ref", "principal", "rate",
        "min_payment", "next_payment_amount", "opened_at",
        "next_payment_date", "minimum_payment_percent", "credit_limit",
        "priority", "due_date", "maturity_date", "kind", "card_tag",
    }, require_values=False)
    kind = data.get("kind") or "loan"
    if kind not in {"loan", "credit_card"}:
        raise ValidationError("неизвестный вид долга")
    if kind == "credit_card":
        try:
            card_tag = normalize_card_tag(str(data.get("card_tag") or ""))
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        return {
            "creditor": _required_text(data.get("creditor"), "creditor", 120),
            "loan_name": None, "contract_ref": None,
            "principal": nonnegative_money(data.get("principal"), "principal"),
            "rate": None,
            "min_payment": money(data["min_payment"])
                if data.get("min_payment") not in (None, "") else None,
            "next_payment_amount": money(data["next_payment_amount"])
                if data.get("next_payment_amount") not in (None, "")
                else (money(data["min_payment"]) if data.get("min_payment") not in (None, "") else None),
            "minimum_payment_percent": _percentage(data.get("minimum_payment_percent")),
            "credit_limit": _credit_limit(data.get("credit_limit")),
            "opened_at": None,
            "next_payment_date": _nullable_date(data.get("next_payment_date"), "next_payment_date"),
            "priority": _priority(data.get("priority")),
            "due_date": None, "kind": kind, "card_tag": card_tag,
        }
    if data.get("minimum_payment_percent") not in (None, ""):
        raise ValidationError("minimum_payment_percent доступен только для кредитной карты")
    if data.get("credit_limit") not in (None, ""):
        raise ValidationError("credit_limit доступен только для кредитной карты")
    maturity_value = data.get("maturity_date", data.get("due_date"))
    if "maturity_date" in data and "due_date" in data:
        if _nullable_date(data.get("maturity_date"), "maturity_date") != \
                _nullable_date(data.get("due_date"), "due_date"):
            raise ValidationError("maturity_date и due_date должны совпадать")
    min_payment = money(data["min_payment"]) \
        if data.get("min_payment") not in (None, "") else None
    next_payment_amount = money(data["next_payment_amount"]) \
        if data.get("next_payment_amount") not in (None, "") \
        else min_payment
    next_payment_date = _nullable_date(
        data.get("next_payment_date"), "next_payment_date"
    )
    return {
        "creditor": _required_text(data.get("creditor"), "creditor", 120),
        "loan_name": _text(data.get("loan_name"), "loan_name", 160),
        "contract_ref": _text(data.get("contract_ref"), "contract_ref", 80),
        "principal": money(data.get("principal")),
        "rate": _rate(data.get("rate")),
        "min_payment": min_payment,
        "next_payment_amount": next_payment_amount,
        "opened_at": _nullable_date(data.get("opened_at"), "opened_at"),
        "next_payment_date": next_payment_date,
        "priority": _priority(data.get("priority")),
        "due_date": _nullable_date(maturity_value, "maturity_date"),
        "kind": "loan", "card_tag": None, "credit_limit": None,
    }


def debt_patch(payload: object, current: dict) -> dict:
    data = _payload(payload, {
        "creditor", "loan_name", "contract_ref", "principal", "rate",
        "min_payment", "next_payment_amount", "opened_at",
        "next_payment_date", "minimum_payment_percent", "credit_limit",
        "priority", "due_date", "maturity_date", "status", "card_tag",
    })
    if "minimum_payment_percent" in data and current.get("kind") != "credit_card":
        raise ValidationError("minimum_payment_percent доступен только для кредитной карты")
    if "credit_limit" in data and current.get("kind") != "credit_card":
        raise ValidationError("credit_limit доступен только для кредитной карты")
    if "card_tag" in data and current.get("kind") != "credit_card":
        raise ValidationError("card_tag доступен только для кредитной карты")
    result: dict = {}
    if "creditor" in data:
        result["creditor"] = _required_text(data["creditor"], "creditor", 120)
    if "loan_name" in data:
        result["loan_name"] = _text(data["loan_name"], "loan_name", 160)
    if "contract_ref" in data:
        result["contract_ref"] = _text(data["contract_ref"], "contract_ref", 80)
    if "principal" in data:
        result["principal"] = money(data["principal"])
        if result["principal"] < current["balance"]:
            raise ValidationError("principal не может быть меньше текущего остатка")
    if "rate" in data:
        result["rate"] = _rate(data["rate"])
    if "min_payment" in data:
        result["min_payment"] = money(data["min_payment"]) \
            if data["min_payment"] not in (None, "") else None
        if "next_payment_amount" not in data:
            result["next_payment_amount"] = result["min_payment"]
    if "next_payment_amount" in data:
        result["next_payment_amount"] = money(data["next_payment_amount"]) \
            if data["next_payment_amount"] not in (None, "") else None
    if "minimum_payment_percent" in data:
        result["minimum_payment_percent"] = _percentage(data["minimum_payment_percent"])
    if "credit_limit" in data:
        result["credit_limit"] = _credit_limit(data["credit_limit"])
    if "card_tag" in data:
        if not isinstance(data["card_tag"], str):
            raise ValidationError("тег карты должен быть строкой")
        try:
            result["card_tag"] = normalize_card_tag(data["card_tag"])
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
    if "opened_at" in data:
        result["opened_at"] = _nullable_date(data["opened_at"], "opened_at")
    if "next_payment_date" in data:
        result["next_payment_date"] = _nullable_date(
            data["next_payment_date"], "next_payment_date"
        )
    if "priority" in data:
        result["priority"] = _priority(data["priority"])
    if "maturity_date" in data and "due_date" in data:
        if _nullable_date(data["maturity_date"], "maturity_date") != \
                _nullable_date(data["due_date"], "due_date"):
            raise ValidationError("maturity_date и due_date должны совпадать")
    if "maturity_date" in data:
        result["due_date"] = _nullable_date(data["maturity_date"], "maturity_date")
    elif "due_date" in data:
        result["due_date"] = _nullable_date(data["due_date"], "due_date")
    if "status" in data:
        if data["status"] not in {"active", "closed"}:
            raise ValidationError("неизвестный статус кредита")
        result["status"] = data["status"]
    return result


def debt_adjust(
    payload: object,
    today: date | None = None,
    current: dict | None = None,
) -> dict:
    data = _payload(payload, {"balance", "date", "reason"})
    if "balance" not in data:
        raise ValidationError("balance обязателен")
    balance = nonnegative_money(data["balance"])
    if (
        current is not None
        and current.get("kind") != "credit_card"
        and balance > current["principal"]
    ):
        raise ValidationError(
            "остаток не может быть больше первоначальной суммы"
        )
    return {
        "balance": balance,
        "date": iso_date(data["date"]) if data.get("date") else (today or date.today()),
        "reason": _required_text(data.get("reason"), "reason", 300),
    }


def card_repayment(payload: object, today: date | None = None) -> dict:
    data = _payload(
        payload,
        {"amount", "date", "idempotency_key"},
        require_values=False,
    )
    return {
        "amount": money(data.get("amount")),
        "date": iso_date(data["date"]) if data.get("date") else (today or date.today()),
        "idempotency_key": _text(
            data.get("idempotency_key"), "idempotency_key", 120
        ),
    }


def debt_payment(payload: object, today: date | None = None) -> dict:
    data = _payload(
        payload,
        {
            "amount", "principal_amount", "date", "idempotency_key",
            "payment_type", "cash_effect",
        },
        require_values=False,
    )
    amount = nonnegative_money(data.get("amount"))
    principal_amount = None
    if data.get("principal_amount") not in (None, ""):
        principal_amount = nonnegative_money(
            data["principal_amount"], "principal_amount"
        )
        if principal_amount > amount:
            raise ValidationError(
                "principal_amount не может быть больше суммы платежа"
            )
    idempotency_key = _text(data.get("idempotency_key"), "idempotency_key", 120)
    payment_type = data.get("payment_type", "regular")
    if payment_type not in {"regular", "early"}:
        raise ValidationError("неизвестный тип платежа")
    cash_effect = data.get("cash_effect", "movement")
    if cash_effect not in {"movement", "already_in_balance"}:
        raise ValidationError("неизвестный денежный эффект платежа")
    return {
        "amount": amount,
        "principal_amount": principal_amount,
        "date": iso_date(data["date"]) if data.get("date") else (today or date.today()),
        "idempotency_key": idempotency_key,
        "payment_type": payment_type,
        "cash_effect": cash_effect,
    }
