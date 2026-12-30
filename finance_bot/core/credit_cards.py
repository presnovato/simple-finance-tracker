"""Детерминированный разбор тега кредитной карты.

Тег выбирает карту и не решает, покупка это или погашение.
Проценты, комиссии и возвраты здесь не считаются.
"""

import re

from finance_bot.config import EXPENSE_CATEGORIES
from finance_bot.core.parsing import parse_amount

_TAG = re.compile(r"#кредитка_([0-9a-zа-яё_-]+)", re.IGNORECASE)
_AMOUNT = re.compile(r"(?<!\d)(\d[\d \u00a0\u202f]*(?:[.,]\d{1,2})?)(?!\d)")
DEBIT_CARD = re.compile(r"\b(?:дебетов\w*|дебетк\w*|debit)\b", re.I)
CREDIT_CARD = re.compile(
    r"(?<!\w)(?:кредитк\w*|кредитн\w+\s+карт\w*|карт\w+\s+кредитн\w*|credit\s+cards?)\b",
    re.I,
)
_REPAYMENT = re.compile(r"погаш", re.IGNORECASE)


def normalize_card_tag(value: str) -> str:
    tag = value.strip().casefold().replace("ё", "е")
    if not re.fullmatch(r"[0-9a-zа-я_-]+", tag):
        raise ValueError("тег карты может содержать буквы, цифры, _ и -")
    return tag


def parse_credit_card_command(text: str) -> dict | None:
    """Возвращает команду или None, если тега карты в тексте нет.

    status: purchase, repayment, clarify.
    Сумма не подменяется и не обрезается.
    """
    tags = [normalize_card_tag(item) for item in _TAG.findall(text or "")]
    if not tags:
        return None
    if len(tags) > 1 or len(set(tags)) > 1:
        return {"status": "clarify", "reason": "несколько карт", "tag": None}

    tag = tags[0]
    rest = _TAG.sub(" ", text)
    if DEBIT_CARD.search(rest):
        return {"status": "clarify", "reason": "дебетовая карта", "tag": tag}
    amounts = [parse_amount(item) for item in _AMOUNT.findall(rest)]
    amounts = [item for item in amounts if item is not None]
    if len(amounts) != 1:
        return {"status": "clarify", "reason": "сумма", "tag": tag}
    amount = amounts[0]
    if amount <= 0:
        return {"status": "clarify", "reason": "сумма", "tag": tag, "amount": amount}

    folded = rest.casefold().replace("ё", "е")
    categories = [
        category for category in sorted(EXPENSE_CATEGORIES, key=len, reverse=True)
        if category.casefold().replace("ё", "е") in folded
    ]
    repayment = _REPAYMENT.search(folded) is not None
    if repayment and categories:
        return {"status": "clarify", "reason": "направление", "tag": tag, "amount": amount}
    if repayment:
        return {
            "status": "repayment",
            "tag": tag,
            "amount": amount,
            "category": None,
        }
    if len(categories) == 1:
        return {
            "status": "purchase",
            "tag": tag,
            "amount": amount,
            "category": categories[0],
        }
    return {"status": "clarify", "reason": "направление", "tag": tag, "amount": amount}
