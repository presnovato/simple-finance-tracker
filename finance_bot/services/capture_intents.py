"""Долговые намерения и явные правки в текстовом захвате без Telegram-типов.

TMA вызывает ``dispatch_text_intent`` до обычного разбора операции. Сервис
повторяет решения бота: правка не создаёт операцию, тег карты не уходит
долговому классификатору, а неоднозначный долг безопасно отправляет в раздел
«Долги». Сообщения возвращаются вызывающему коду, а не отправляются в чат.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from finance_bot.core.dates import (
    effective_today,
    resolve_relative_date,
    split_explicit_date_prefix,
)
from finance_bot.core.debts import (
    DEBT_INTENTS,
    match_records,
    may_contain_debt_intent,
)
from finance_bot.core.parsing import validate_operation_date
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import llm

# Тот же источник, что у долгового захвата бота: так комментарий и проводка
# личного долга совпадают в обоих каналах.
DEBT_SOURCE = "бот-долг"
REAL_DEBT_INTENTS = DEBT_INTENTS - {"expense"}

CORRECTION_TEXT = (
    "✏️ Чтобы исправить операцию, открой раздел «История», выбери нужную "
    "запись и измени её там. Новую операцию не записал."
)
REPLAY_TEXT = "Операция уже записана."

# Явная просьба исправить без адресата. Обычная покупка («такси 540») под
# шаблон не попадает и остаётся новым вводом.
_EXPLICIT_CORRECTION_RE = re.compile(
    r"\b(?:исправь(?:те)?|поправь(?:те)?|измени(?:те)?|поменяй(?:те)?|замени(?:те)?|переправь)\b"
    r"|\b(?:исправить|поправить|изменить|поменять|заменить|переправить)\s+"
    r"(?:сумм\w*|категори\w*|комментари\w*|дат[ауые]|тип|сч[её]т|операци\w*|запись|на\s+\d+)\b",
    re.IGNORECASE,
)


def is_explicit_correction(text: str | None) -> bool:
    return bool(text and _EXPLICIT_CORRECTION_RE.search(text))


def money(value) -> str:
    """1250.50 → «1 250,50₽»: в подтверждениях копейки не округляем."""
    amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted}₽"


def credit_label(row: dict) -> str:
    title = row.get("loan_name") or row["creditor"]
    if row.get("loan_name") and row.get("creditor"):
        title = f"{title} · {row['creditor']}"
    if row.get("contract_ref"):
        title = f"{title} · {row['contract_ref']}"
    return title


def balance_note(debt: dict) -> str:
    if debt.get("status") == "closed":
        return "🎉 кредит закрыт по оценке. Проверь в TMA."
    return (
        f"остаток тела ≈ {money(debt['balance'])} (оценка по ставке). "
        "Если банк показывает другой остаток — скорректируй его в TMA."
    )


def match_credits(query: str | None, records: list[dict]) -> list[dict]:
    if not query:
        return records
    matches = match_records(query, records, "creditor")
    for row in match_records(query, records, "loan_name"):
        if row not in matches:
            matches.append(row)
    return matches


def resolve_intent_date(intent: dict, text: str, today: date) -> None:
    explicit_date, _ = split_explicit_date_prefix(text, today)
    resolved = explicit_date or resolve_relative_date(text, today)
    if resolved is not None:
        intent["date"], date_review = validate_operation_date(resolved, today)
        intent["needs_review"] = bool(intent.get("needs_review")) or date_review


def _has_card_tag(text: str) -> bool:
    return "#кредитка_" in text.casefold().replace("ё", "е")


def _source_ids(key: str) -> tuple[int, int]:
    # Ленивый импорт не создаёт цикл, если вызывающий код кладёт dispatch
    # внутрь capture_intake.capture_text.
    from finance_bot.services.capture_intake import source_ids

    return source_ids("intent:" + key)


def _personal_key(key: str) -> str:
    return "tma:intent:" + key


def _result(status: str, saved: bool, message: str) -> dict:
    return {"status": status, "saved": saved, "message": message}


def _error(message: str) -> dict:
    return _result("error", False, message)


def _saved(message: str) -> dict:
    return _result("saved", True, message)


def _replayed() -> dict:
    return _result("saved", False, REPLAY_TEXT)


async def _credit_payment(intent: dict, *, key: str, bot) -> dict:
    amount = intent.get("amount")
    if amount is None or amount <= 0:
        return _error("⚠️ Не нашёл сумму платежа по кредиту. Уточни её текстом.")
    creditor = intent.get("creditor")
    creditor_name = creditor or "кредит"
    comment = intent.get("comment") or f"Платёж по кредиту {creditor_name}"

    debts = await queries.list_debts("active")
    # Кредитные карты платят через покупку или погашение с тегом, не через этот путь.
    active = [row for row in debts if row.get("kind") != "credit_card"]
    matches = match_credits(creditor, active)
    if len(matches) != 1:
        if not matches and match_credits(
            creditor,
            [row for row in debts if row.get("kind") == "credit_card"],
        ):
            return _error(
                f"⚠️ «{creditor}» — кредитная карта. Покупку или погашение "
                "по ней запиши с тегом #кредитка_тег. Платёж "
                f"{money(amount)} не записан."
            )
        candidates = matches or active
        if not candidates:
            return _error(
                f"⚠️ Не нашёл активный кредит. Платёж {money(amount)} "
                "не записан."
            )
        if creditor:
            message = (
                f"⚠️ Не нашёл однозначный кредит «{creditor}» для платежа "
                f"{money(amount)}. Открой раздел «Долги», выбери кредит и "
                "запиши платёж там — пока ничего не записал."
            )
        else:
            message = (
                f"⚠️ Нашёл несколько кредитов для платежа {money(amount)}. "
                "Открой раздел «Долги», выбери нужный и запиши платёж там — "
                "пока ничего не записал."
            )
        return _error(message)

    chat_id, message_id = _source_ids(key)
    op_date = intent["date"]
    operation_id, replayed = await queries.insert_operation_once(
        op_date=op_date,
        type_="расход",
        amount=amount,
        category="Финансовые обязательства",
        comment=comment,
        account=None,
        source=DEBT_SOURCE,
        needs_review=True,
        transfer_direction=None,
        source_chat_id=chat_id,
        source_message_id=message_id,
        source_item_index=0,
    )
    if not replayed:
        await budget_service.notify_after_new_expense(bot, op_date)
    try:
        debt = await queries.record_debt_payment(
            matches[0]["id"],
            operation_id,
            op_date,
            amount,
            estimate_principal=True,
        )
    except queries.DebtPaymentError:
        debt = None
    if debt is None:
        return _error(
            "⚠️ Расход записан, но кредит не удалось обновить. Проверь TMA."
        )
    if replayed:
        return _replayed()
    text = (
        f"✅ Записал: расход {money(amount)} · Финансовые обязательства\n"
        f"{credit_label(debt)}: {balance_note(debt)}"
    )
    return _saved(text)


async def _personal_new(intent: dict, *, key: str) -> dict:
    amount = intent.get("amount")
    person = intent.get("person")
    direction = intent.get("direction")
    if (
        amount is None
        or amount <= 0
        or not person
        or direction not in {"owed_to_me", "i_owe"}
    ):
        return _error(
            "⚠️ Не разобрал личный долг. Укажи имя, сумму и кто кому должен."
        )
    direction_text = "мне должны" if direction == "owed_to_me" else "я должен"
    comment = intent.get("comment") or f"Личный долг: {person}"
    try:
        await queries.insert_personal_debt(
            person=person,
            direction=direction,
            principal=amount,
            opened_at=intent["date"],
            due_date=intent.get("due_date"),
            comment=comment,
            operation_id=None,
            cash_effect="movement",
            source=DEBT_SOURCE,
            needs_review=bool(intent.get("needs_review")),
            idempotency_key=_personal_key(key),
        )
    except queries.DebtPaymentError as exc:
        return _error(f"⚠️ Не записал долг: {exc}.")
    return _saved(
        f"✅ Записал личный долг: {person} · {direction_text} · "
        f"{money(amount)}"
    )


async def _personal_repay(intent: dict, *, key: str) -> dict:
    amount = intent.get("amount")
    if amount is None or amount <= 0:
        return _error("⚠️ Не нашёл сумму возврата долга. Уточни её текстом.")
    active = await queries.list_personal_debts("open")
    direction = intent.get("direction")
    if direction in {"owed_to_me", "i_owe"}:
        active = [row for row in active if row["direction"] == direction]
    person = intent.get("person")
    matches = match_records(person, active, "person")
    if len(matches) != 1:
        candidates = matches or active
        if not candidates:
            return _error(
                f"⚠️ Не нашёл открытый личный долг. Возврат {money(amount)} "
                "не записан."
            )
        return _error(
            f"⚠️ Нашёл возврат {money(amount)}, но не понял личный долг. "
            "Открой раздел «Долги», выбери человека и запиши возврат там — "
            "пока ничего не записал."
        )
    comment = intent.get("comment") or (
        f"Возврат долга: {person or 'без имени'}"
    )
    try:
        result = await queries.create_personal_debt_payment(
            matches[0]["id"],
            intent["date"],
            amount,
            idempotency_key=_personal_key(key),
            cash_effect="movement",
            comment=comment,
            source=DEBT_SOURCE,
            needs_review=bool(intent.get("needs_review")),
            return_operation_details=True,
        )
    except queries.DebtPaymentError as exc:
        return _error(
            f"⚠️ Возврат {money(amount)} не записан: {exc}."
        )
    if result is None:
        return _error("⚠️ Личный долг не найден.")
    if result.get("operation_created") is False:
        return _replayed()
    debt = result["debt"]
    text = (
        f"✅ Записал возврат: {money(amount)}\n"
        f"{debt['person']}: осталось {money(debt['balance'])}"
    )
    if debt.get("status") == "closed":
        text += "\n🎉 Личный долг закрыт."
    return _saved(text)


async def dispatch_text_intent(
    text: str,
    *,
    key: str,
    bot=None,
    today: date | None = None,
) -> dict | None:
    """Вернуть результат долгового намерения или правки; None — обычный ввод."""
    today = today or effective_today()
    raw = (text or "").strip()
    if not raw:
        return None
    if is_explicit_correction(raw):
        return _result("correction", False, CORRECTION_TEXT)
    # Тег кредитной карты разбирает обычный путь захвата: долговой
    # классификатор не должен перехватывать покупку или погашение по карте.
    if _has_card_tag(raw):
        return None
    if not may_contain_debt_intent(raw):
        return None
    intent = await llm.extract_debt_intent(raw, today)
    if not isinstance(intent, dict):
        return None
    kind = intent.get("intent")
    if kind not in REAL_DEBT_INTENTS:
        return None
    resolve_intent_date(intent, raw, today)
    if kind == "debt_payment":
        return await _credit_payment(intent, key=key, bot=bot)
    if kind == "personal_debt_new":
        return await _personal_new(intent, key=key)
    return await _personal_repay(intent, key=key)
