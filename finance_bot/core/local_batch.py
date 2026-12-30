"""Общий локальный разбор текста для Telegram и TMA.

Парсер операций детерминированный и не требует ИИ. Специальные сценарии
(правки, долги, кредитные карты, подписки) остаются на прежнем пути: их
нельзя уверенно записать без классификатора и проверок раздела «Долги».
"""

from __future__ import annotations

import re
from datetime import date

from finance_bot.core.debts import may_contain_debt_intent
from finance_bot.core.local_capture import parse_local_operation

_BATCH_SPLIT = re.compile(r"[;\r\n]+")
_CARD_TAG_MARKER = "#кредитка_"
_SUBSCRIPTION_PERIOD = re.compile(
    r"\bежемесячн\w*|\bежегодн\w*|/\s*(?:мес|год)\b"
    r"|\bв\s+(?:месяц|год)\b|\bраз\s+в\s+(?:месяц|год)\b",
    re.IGNORECASE,
)
_SUBSCRIPTION_WORD = re.compile(r"\bподписк\w*", re.IGNORECASE)
_EXPLICIT_OPERATION_LABEL = re.compile(
    r"\b(?:расход|доход|трата|покупка|оплата|списание|поступление|купил[а]?|потратил[а]?)\b",
    re.IGNORECASE,
)


def _looks_like_subscription(text: str) -> bool:
    if _SUBSCRIPTION_PERIOD.search(text):
        return True
    if _SUBSCRIPTION_WORD.search(text):
        # «расход 600 подписки» — обычная трата с категорией, а не создание
        # регулярного платежа; без явной метки слово «подписка» оставляем ИИ.
        return _EXPLICIT_OPERATION_LABEL.search(text) is None
    return False


def allows_local_parse(text: str) -> bool:
    """False для текста, который должен пройти прежний специальный путь."""
    raw = text or ""
    folded = raw.casefold().replace("ё", "е")
    if _CARD_TAG_MARKER in folded:
        return False
    if may_contain_debt_intent(raw):
        return False
    if _looks_like_subscription(raw):
        return False
    return True


def parse_local_single(text: str, today: date) -> dict | None:
    """Одна операция локально; None — исходный путь с ИИ или подсказкой."""
    raw = (text or "").strip()
    if not raw or not allows_local_parse(raw):
        return None
    parsed = parse_local_operation(raw, today)
    if not isinstance(parsed, dict) or parsed.get("intent") == "subscription":
        return None
    return parsed


def parse_local_batch(text: str, today: date) -> list[dict] | None:
    """Список операций, только если каждая строка разобрана локально.

    Строки делятся только по ``;`` и переводу строки. Если хотя бы одна
    строка не разобрана, возвращаем None: вызывающий код передаёт исходный
    текст целиком в прежний путь, ничего не теряя и не склеивая заново.
    """
    rows = [row.strip() for row in _BATCH_SPLIT.split(text or "") if row.strip()]
    if not rows:
        return None
    items: list[dict] = []
    for row in rows:
        parsed = parse_local_single(row, today)
        if parsed is None:
            return None
        items.append(parsed)
    return items
