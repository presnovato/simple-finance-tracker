"""Чистая логика кредитов и личных долгов."""

import json
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from finance_bot.core.parsing import parse_amount, validate_operation_date

DEBT_INTENTS = {
    "expense", "debt_payment", "personal_debt_new", "personal_debt_repay"
}
PERSONAL_DIRECTIONS = {"owed_to_me", "i_owe"}
ZERO = Decimal("0")
DEBT_MARKERS = (
    "долг", "долж", "кредит", "рассроч", "займ", "заем", "занял", "заняла",
    "одолж", "вернул", "вернула", "погаш", "дал ", "дала ",
)


def may_contain_debt_intent(text: str) -> bool:
    """Не отправляет обычную трату в дополнительный LLM-классификатор."""
    normalized = text.casefold().replace("ё", "е")
    return any(marker in normalized for marker in DEBT_MARKERS)


def normalize_match_text(value: str | None) -> str:
    normalized = (value or "").casefold().replace("ё", "е")
    return re.sub(r"[^a-zа-я0-9]+", "", normalized)


def match_records(query: str | None, records: list[dict], field: str) -> list[dict]:
    """Точный матч имеет приоритет; затем — безопасный матч по подстроке."""
    needle = normalize_match_text(query)
    if not needle:
        return records
    exact = [row for row in records if normalize_match_text(row.get(field)) == needle]
    if exact:
        return exact
    matches = []
    for row in records:
        value = normalize_match_text(row.get(field))
        # Пустое поле не должно совпадать с любым запросом: "" in needle всегда True.
        if value and (needle in value or value in needle):
            matches.append(row)
    return matches


def estimate_principal(
    amount: Decimal, balance: Decimal, annual_rate: Decimal | None
) -> Decimal:
    """Оценивает часть платежа, ушедшую в тело кредита.

    Проценты за месяц = остаток × ставка / 12; остальное — тело. Без ставки
    весь платёж считается телом (рассрочка). Результат в [0, остаток].
    """
    interest = ZERO
    if annual_rate:
        interest = (balance * annual_rate / Decimal("1200")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    principal = amount - interest
    return max(ZERO, min(principal, balance))


def _json_object(raw: str) -> dict:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    candidates = [text]
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match and match.group(0) != text:
        candidates.append(match.group(0))
    for candidate in candidates:
        try:
            value = json.loads(candidate)
            if isinstance(value, dict):
                return value
        except (json.JSONDecodeError, TypeError):
            continue
    raise ValueError("JSON-объект не найден")


def _optional_date(value: object) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def parse_debt_intent_response(raw: str, default_date: date) -> dict:
    """Нормализует ответ отдельного долгового классификатора без исключений."""
    fallback = {
        "intent": "expense", "amount": None, "creditor": None,
        "person": None, "direction": None, "date": default_date,
        "due_date": None, "comment": None, "needs_review": False,
    }
    try:
        data = _json_object(raw)
    except ValueError:
        return fallback

    intent = str(data.get("intent") or "expense").strip().lower()
    if intent not in DEBT_INTENTS:
        return fallback
    if intent == "expense":
        return fallback

    amount = parse_amount(data.get("amount"))
    parsed_date, date_review = validate_operation_date(
        _optional_date(data.get("date")), default_date
    )
    direction = str(data.get("direction") or "").strip().lower() or None
    creditor = str(data.get("creditor") or "").strip() or None
    person = str(data.get("person") or "").strip() or None
    comment = str(data.get("comment") or "").strip() or None
    due_date = _optional_date(data.get("due_date"))

    needs_review = bool(data.get("needs_review")) or date_review
    if amount is None or amount <= 0:
        needs_review = True
    if intent == "debt_payment" and not creditor:
        needs_review = True
    if intent.startswith("personal_debt"):
        if not person or direction not in PERSONAL_DIRECTIONS:
            needs_review = True

    return {
        "intent": intent,
        "amount": amount,
        "creditor": creditor,
        "person": person,
        "direction": direction,
        "date": parsed_date,
        "due_date": due_date,
        "comment": comment,
        "needs_review": needs_review,
    }


def add_months(value: date, months: int = 1, *, payment_day: int | None = None) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    return date(year, month, min(payment_day or value.day, monthrange(year, month)[1]))


def forecast_closure_date(
    balance: Decimal,
    payments: list[tuple[date, Decimal]],
    today: date,
    *,
    window: int = 6,
) -> date | None:
    """Прогноз по средней части платежа, ушедшей в тело; двух точек — минимум."""
    positive = sorted(
        ((paid_at, amount) for paid_at, amount in payments if amount > 0),
        key=lambda item: item[0],
    )[-window:]
    if balance <= 0 or len(positive) < 2:
        return None
    average = sum((amount for _, amount in positive), Decimal("0")) / len(positive)
    if average <= 0:
        return None
    months = int((balance / average).to_integral_value(rounding=ROUND_CEILING))
    anchor = max(today, positive[-1][0])
    return add_months(anchor, months)


def repaid_principal(principal: Decimal, balance: Decimal) -> Decimal:
    """Возвращает погашенное тело из текущего остатка тела кредита."""
    if principal <= 0:
        return ZERO
    return max(ZERO, min(principal, principal - balance))


def progress_percent(principal: Decimal, balance: Decimal) -> Decimal:
    if principal <= 0:
        return Decimal("0.00")
    paid = repaid_principal(principal, balance)
    return (paid * Decimal("100") / principal).quantize(Decimal("0.01"))


def debt_curve(
    total_principal: Decimal,
    payments: list[tuple[date, Decimal]],
) -> list[dict]:
    """Помесечная кривая остатка по фактическим платежам."""
    if total_principal <= 0:
        return []
    monthly: dict[str, Decimal] = {}
    for paid_at, amount in payments:
        key = paid_at.strftime("%Y-%m")
        monthly[key] = monthly.get(key, Decimal("0")) + max(amount, Decimal("0"))
    balance = total_principal
    result: list[dict] = []
    for month in sorted(monthly):
        balance = max(Decimal("0"), balance - monthly[month])
        result.append({"month": month, "balance": balance})
    return result


def debt_payoff_curve(
    debts: list[dict], today: date, days: int = 90, *, forward_only: bool = False,
) -> list[dict]:
    """Daily category balances; unknown history or schedules remain gaps."""
    start = today if forward_only else today - timedelta(days=days)
    points = {
        start + timedelta(days=offset): {
            "date": (start + timedelta(days=offset)).isoformat(),
            "loans_actual": None, "cards_actual": None,
            "loans_forecast": None, "cards_forecast": None,
        }
        for offset in range((today - start).days + days + 1)
    }
    for kind, actual_key, forecast_key in (
        ("loan", "loans_actual", "loans_forecast"),
        ("credit_card", "cards_actual", "cards_forecast"),
    ):
        rows = [debt for debt in debts if debt.get("kind") == kind and debt.get("status") == "active"]
        if not rows:
            continue
        trusted_from: dict[int, date | None] = {}
        for debt in rows:
            events = sorted(debt.get("history", []), key=lambda event: (event["pay_date"], event.get("id", 0)))
            balance = debt["principal"]
            known = debt.get("opened_at") is not None
            last_adjustment = None
            for event in events:
                if event["pay_date"] > today:
                    break
                if event["kind"] == "adjustment":
                    balance, known = event["amount"], True
                    last_adjustment = event["pay_date"]
                elif kind == "loan" and event["kind"] == "payment":
                    if event.get("principal_amount") is None:
                        known = False
                    elif known:
                        balance = max(ZERO, balance - event["principal_amount"])
                elif kind == "credit_card" and event["kind"] == "card_movement" and known:
                    delta = event["amount"] if event["card_effect"] == "purchase" else -event["amount"]
                    balance = max(ZERO, balance + delta)
            trusted_from[debt["id"]] = (
                debt.get("opened_at") if known and balance == debt["balance"]
                else last_adjustment if last_adjustment is not None else None
            )
        for day in points:
            if day > today:
                continue
            balances: list[Decimal] = []
            for debt in rows:
                if debt.get("opened_at") is not None and debt["opened_at"] > day:
                    balances.append(ZERO)
                    continue
                if trusted_from[debt["id"]] is None or day < trusted_from[debt["id"]]:
                    continue
                balance = debt["principal"]
                known = debt.get("opened_at") is not None
                events = sorted(debt.get("history", []), key=lambda event: (event["pay_date"], event.get("id", 0)))
                for event in events:
                    if event["pay_date"] > day:
                        break
                    if event["kind"] == "adjustment":
                        balance, known = event["amount"], True
                    elif kind == "loan" and event["kind"] == "payment":
                        if event.get("principal_amount") is None:
                            known = False
                        elif known:
                            balance = max(ZERO, balance - event["principal_amount"])
                    elif kind == "credit_card" and event["kind"] == "card_movement":
                        if known:
                            delta = event["amount"] if event["card_effect"] == "purchase" else -event["amount"]
                            balance = max(ZERO, balance + delta)
                if known:
                    balances.append(balance)
            if len(balances) == len(rows):
                points[day][actual_key] = sum(balances, ZERO)

        # Current balances are the authoritative anchor even when older history is incomplete.
        current = sum((debt["balance"] for debt in rows), ZERO)
        points[today][actual_key] = current
        if kind == "loan":
            balances = {debt["id"]: debt["balance"] for debt in rows}
            next_dates = {debt["id"]: debt.get("next_payment_date") for debt in rows}
            for debt in rows:
                scheduled = next_dates[debt["id"]]
                amount = debt.get("next_payment_amount") or debt.get("min_payment")
                if scheduled is None or amount is None or amount <= 0 or debt.get("rate") is None:
                    balances = {}
                    break
                while scheduled <= today:
                    scheduled = add_months(scheduled, payment_day=debt.get("payment_day") or debt["next_payment_date"].day)
                next_dates[debt["id"]] = scheduled
            if not balances:
                continue
            for offset in range(1, days + 1):
                day = today + timedelta(days=offset)
                for debt in rows:
                    scheduled = next_dates[debt["id"]]
                    if day == scheduled and balances[debt["id"]] > 0:
                        amount = debt.get("next_payment_amount") or debt["min_payment"]
                        balance = balances[debt["id"]]
                        balances[debt["id"]] -= estimate_principal(amount, balance, debt.get("rate"))
                        next_dates[debt["id"]] = add_months(scheduled, payment_day=debt.get("payment_day") or debt["next_payment_date"].day)
                points[day][forecast_key] = sum(balances.values(), ZERO)
        else:
            if any((debt.get("next_payment_date") or date.min) < today and debt["balance"] > 0 for debt in rows):
                continue
            for offset in range(1, days + 1):
                day = today + timedelta(days=offset)
                points[day][forecast_key] = sum(
                    (ZERO if not debt["balance"] or debt["next_payment_date"] <= day else debt["balance"] for debt in rows),
                    ZERO,
                )
    return list(points.values())
