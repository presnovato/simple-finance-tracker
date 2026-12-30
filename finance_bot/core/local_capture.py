"""Локальный разбор простых операций без LLM.

Только строгий whitelist: одна сумма, понятные дата/знак/категория или
известный магазин. Всё остальное возвращает None и уходит в LLM/ручной ввод.
"""

import re
from datetime import date, timedelta

from finance_bot.config import (
    EXPENSE_CATEGORIES,
    INCOME_CATEGORIES,
    LARGE_AMOUNT_REVIEW_THRESHOLD,
)
from finance_bot.core.dates import split_explicit_date_prefix
from finance_bot.core.parsing import (
    RUBLE_CURRENCY, RUBLE_NUMBER, parse_amount, validate_operation_date,
)

_AMOUNT_RE = re.compile(
    r"(?<!\w)(?P<sign>[+\-−])?[ \u00a0\u202f]*(?P<number>" + RUBLE_NUMBER + r")"
    r"(?:[ \u00a0\u202f]*(?:" + RUBLE_CURRENCY + r"))?(?!\w)",
    re.IGNORECASE,
)
_REL_DATE_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё])(вчера|сегодня|позавчера)(?![A-Za-zА-Яа-яЁё])",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+(?:['’\-][A-Za-zА-Яа-яЁё0-9]+)*")

_INCOME_WORDS = {"доход", "приход", "зачисление", "поступление"}
_EXPENSE_WORDS = {"расход", "трата", "списание", "потратил", "потратила", "купил", "купила"}
_INCOME_REQUIRES_DIRECTION = {"Услуги", "Подарки", "Прочее"}

_EXPENSE_ALIASES = {
    "Жильё": [
        "Жильё", "аренда", "плата за аренду", "оплата аренды",
        "аренда квартиры", "квартплата", "коммуналка", "жкх",
        "коммунальные услуги", "ипотека", "квартира",
    ],
    "Быт": [
        "Быт", "бытовая химия", "хозтовары", "хозяйственные товары", "уборка",
        "стирка", "порошок", "моющие средства", "средства для уборки",
        "бытовые товары", "бытовые услуги", "мыло", "туалетная бумага",
        "посуда",
    ],
    "Еда дома": [
        "Еда дома", "продукты", "продукты домой", "продукты питания",
        "еда домой", "домашняя еда", "супермаркет", "продуктовый магазин",
        "бакалея", "овощи", "фрукты", "мясо", "молоко", "хлеб", "яйца",
        "сыр", "крупы", "чай", "сладости",
    ],
    "Еда вне дома": [
        "Еда вне дома", "готовая еда", "кафе", "ресторан", "доставка",
        "фастфуд", "фаст фуд", "кофейня", "кофе", "кофе с собой", "обед", "ужин",
        "завтрак", "шаурма", "пицца", "суши", "столовая", "бизнес ланч",
        "ланч", "бар",
    ],
    "Транспорт": [
        "Транспорт", "метро", "такси", "автобус", "трамвай", "троллейбус",
        "электричка", "поезд", "бензин", "топливо", "заправка", "парковка",
        "каршеринг", "проезд", "билет", "авиабилет", "самолет", "маршрутка",
        "велосипед",
    ],
    "Здоровье": [
        "Здоровье", "лекарства", "лекарство", "аптека", "таблетки",
        "витамины", "врач", "доктор", "клиника", "больница", "анализы",
        "медицина", "стоматолог", "лечение", "прием врача",
        "прием у врача",
    ],
    "Досуг": [
        "Досуг", "развлечения", "кино", "театр", "концерт", "караоке",
        "музей", "выставка", "игры", "спорт", "спортзал", "фитнес",
        "бассейн", "боулинг", "квест", "хобби", "отдых", "книги",
        "аттракционы", "зоопарк",
    ],
    "Люди и подарки": [
        "Люди и подарки", "подарки", "подарок", "презент", "цветы", "букет",
        "помощь", "друзьям", "родителям", "свидание", "угощение",
        "гостинец",
    ],
    "Покупки и техника": [
        "Покупки и техника", "покупки", "покупка", "техника",
        "электроника", "телефон", "ноутбук", "компьютер", "наушники",
        "телевизор", "одежда", "обувь", "вещи", "зарядка", "аксессуары",
        "мебель", "товары", "бытовая техника",
    ],
    "Финансовые обязательства": [
        "Финансовые обязательства", "долг", "долги", "кредит", "кредиты",
        "займ", "заем", "штраф", "штрафы", "налог", "налоги", "алименты",
        "страховка", "страхование", "пени", "пошлина", "проценты",
        "комиссия", "банковская комиссия", "платеж по кредиту",
        "погашение кредита", "погашение долга", "выплата кредита",
    ],
    "Подписки": [
        "Подписки", "подписка", "подписку", "стриминг", "стриминги",
        "онлайн сервис", "онлайн сервисы", "сервис", "сервисы",
        "платные сервисы",
    ],
    "Прочее": [
        "Прочее", "прочие", "разное", "другое", "прочие расходы",
        "непредвиденное",
    ],
}

_INCOME_ALIASES = {
    "Зарплата": [
        "Зарплата", "зп", "аванс", "премия", "оклад",
        "зарплата за месяц", "зп за месяц", "тринадцатая зарплата",
    ],
    "Реклама": [
        "Реклама", "от рекламы", "за рекламу", "рекламные доходы", "монетизация",
        "рекламная интеграция", "оплата за рекламу",
        "гонорар за рекламу", "реклама в блоге",
    ],
    "Услуги": [
        "Услуги", "за услуги", "гонорар", "фриланс", "подработка",
        "консультация", "консультации", "сделка", "заказ",
    ],
    "Подарки": [
        "Подарки", "подарок", "презент", "дар", "подарили",
        "получил в подарок",
    ],
    "Прочее": [
        "Прочее", "прочие", "разное", "другое", "прочие доходы",
        "прочие поступления",
    ],
}

_MERCHANTS = {
    "Еда дома": [
        "Пятёрочка", "Пятёрочка доставка", "Красный Яр", "Слата", "Магнит", "Перекрёсток",
        "Чижик", "Лента", "Дикси", "ВкусВилл", "Ашан", "О'Кей",
        "О’Кей", "O'Key", "Спар", "Spar", "Верный", "Монетка", "Ярче",
        "Ярче!", "Глобус", "Азбука вкуса", "Самокат", "Яндекс Лавка",
        "Озон Фреш", "Ozon Fresh", "Семишагофф",
        "Бристоль", "Красное и Белое", "Ермолино", "Магнолия", "Светофор",
        "Винлаб", "Мария-Ра", "Командор",
    ],
    "Еда вне дома": [
        "География вкуса", "Surf Coffee", "PRIME", "PRIME кафе", "Прайм кафе", "Вкусно и точка",
        "Вкусно точка", "Rostic's", "Rostic's/KFC", "Ростикс",
        "Ростикс KFC", "KFC", "КФС", "Додо Пицца", "Додо", "Бургер Кинг",
    ],
}


def _normalise(text: str) -> str:
    return text.casefold().replace("ё", "е").replace("’", "'")


def _token_parts(token: str) -> list[str]:
    return _normalise(token).replace("-", " ").split()


def _phrase_key(text: str) -> tuple[str, ...]:
    words: list[str] = []
    for token in _TOKEN_RE.findall(text):
        words.extend(_token_parts(token))
    return tuple(words)


def _build_phrases() -> dict[tuple[str, ...], list[tuple[str, str, bool]]]:
    phrases: dict[tuple[str, ...], list[tuple[str, str, bool]]] = {}
    for category, aliases in _EXPENSE_ALIASES.items():
        for alias in aliases:
            key = _phrase_key(alias)
            entry = ("expense", category, False)
            if entry not in phrases.setdefault(key, []):
                phrases[key].append(entry)
    for category, aliases in _INCOME_ALIASES.items():
        for alias in aliases:
            key = _phrase_key(alias)
            entry = ("income", category, category in _INCOME_REQUIRES_DIRECTION)
            if entry not in phrases.setdefault(key, []):
                phrases[key].append(entry)
    for category, merchants in _MERCHANTS.items():
        for merchant in merchants:
            key = _phrase_key(merchant)
            entry = ("merchant", category, False)
            if entry not in phrases.setdefault(key, []):
                phrases[key].append(entry)
    return phrases


_PHRASES = _build_phrases()
_MAX_PHRASE_LEN = max(len(key) for key in _PHRASES)


def _match_phrases(
    words: list[str],
) -> list[list[tuple[str, str, bool]]] | None:
    matched: list[list[tuple[str, str, bool]]] = []
    index = 0
    while index < len(words):
        found = None
        for length in range(min(_MAX_PHRASE_LEN, len(words) - index), 0, -1):
            key = tuple(words[index:index + length])
            options = _PHRASES.get(key)
            if options:
                found = (options, length)
                break
        if found is None:
            return None
        options, length = found
        matched.append(options)
        index += length
    return matched


def _resolve_segment(
    options: list[tuple[str, str, bool]],
    explicit_type: str | None,
) -> tuple[str, str] | None:
    if all(kind == "merchant" for kind, _, _ in options):
        categories = {category for _, category, _ in options}
        if len(categories) != 1:
            return None
        return "merchant", categories.pop()

    explicit = [option for option in options if option[0] != "merchant"]
    if explicit_type == "доход":
        income = {category for kind, category, _ in explicit if kind == "income"}
        return ("доход", income.pop()) if len(income) == 1 else None
    if explicit_type == "расход":
        expense = {
            category for kind, category, _ in explicit if kind == "expense"
        }
        return ("расход", expense.pop()) if len(expense) == 1 else None

    expense = {category for kind, category, _ in explicit if kind == "expense"}
    if expense:
        return ("расход", expense.pop()) if len(expense) == 1 else None
    income_options = [
        (category, needs_direction)
        for kind, category, needs_direction in explicit
        if kind == "income"
    ]
    if any(needs_direction for _, needs_direction in income_options):
        return None
    income = {category for category, _ in income_options}
    return ("доход", income.pop()) if len(income) == 1 else None


def parse_local_operation(text: str, today: date) -> dict | None:
    """Возвращает операцию в формате парсера LLM или None, если не уверен."""
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 500:
        return None

    explicit_date, rest = split_explicit_date_prefix(raw, today)
    date_matches = list(_REL_DATE_RE.finditer(rest))
    if explicit_date is not None and date_matches:
        return None
    if len(date_matches) > 1:
        return None
    if date_matches:
        word = date_matches[0].group(1).casefold()
        parsed_day = today - timedelta(
            days={"сегодня": 0, "вчера": 1, "позавчера": 2}[word]
        )
        rest = rest[:date_matches[0].start()] + " " + rest[date_matches[0].end():]
    else:
        parsed_day = explicit_date or today

    amount_matches = list(_AMOUNT_RE.finditer(rest))
    if len(amount_matches) != 1:
        return None
    amount_match = amount_matches[0]
    amount = parse_amount(amount_match.group("number"))
    if amount is None or amount <= 0:
        return None

    sign = amount_match.group("sign")
    content_text = rest[:amount_match.start()] + " " + rest[amount_match.end():]
    # Не теряем чужую валюту, лишний знак, вопрос или часть дроби.
    checked = re.sub(r"(?<=[A-Za-z])/(?=[A-Za-z])", " ", content_text)
    if _TOKEN_RE.sub("", checked).strip(" \t!:"):
        return None
    token_matches = list(_TOKEN_RE.finditer(content_text))
    direction_words: list[str] = []
    content_surfaces: list[str] = []
    for token_match in token_matches:
        token = token_match.group(0)
        normalised = _normalise(token)
        if normalised in _INCOME_WORDS:
            direction_words.append("доход")
        elif normalised in _EXPENSE_WORDS:
            direction_words.append("расход")
        else:
            content_surfaces.append(token)

    if len(direction_words) > 1:
        return None
    explicit_type = None
    if sign == "+":
        explicit_type = "доход"
    elif sign in {"-", "−"}:
        explicit_type = "расход"
    if direction_words:
        if explicit_type is not None and explicit_type != direction_words[0]:
            return None
        explicit_type = direction_words[0]

    comment_parts = []
    last = 0
    for token_match in token_matches:
        if _normalise(token_match.group(0)) in _INCOME_WORDS | _EXPENSE_WORDS:
            comment_parts.append(content_text[last:token_match.start()])
            last = token_match.end()
    comment_parts.append(content_text[last:])
    comment = re.sub(r"\s+", " ", "".join(comment_parts)).strip(
        " ,.;:?/"
    ) or None

    words: list[str] = []
    for token in content_surfaces:
        words.extend(_token_parts(token))

    category: str | None
    type_: str
    needs_review = bool(
        explicit_date and explicit_date.year < today.year
        and raw.split()[0].count(".") == 1
    )
    if words == ["реклама"] and explicit_type is None:
        return None
    if not words or (words == ["реклама"] and explicit_type == "расход"):
        category = "Прочее"
        type_ = explicit_type or "расход"
        needs_review = True
    else:
        segments = _match_phrases(words)
        if segments is None:
            return None
        resolved: set[tuple[str, str]] = set()
        merchants: set[str] = set()
        for options in segments:
            result = _resolve_segment(options, explicit_type)
            if result is None:
                return None
            if result[0] == "merchant":
                merchants.add(result[1])
            else:
                resolved.add(result)
        if resolved:
            if len(resolved) != 1:
                return None
            type_, category = resolved.pop()
        else:
            if len(merchants) != 1 or explicit_type == "доход":
                return None
            type_, category = "расход", merchants.pop()

    if type_ == "расход" and category not in EXPENSE_CATEGORIES:
        return None
    if type_ == "доход" and category not in INCOME_CATEGORIES:
        return None

    op_date, date_needs_review = validate_operation_date(parsed_day, today)
    needs_review = (
        needs_review
        or date_needs_review
        or amount > LARGE_AMOUNT_REVIEW_THRESHOLD
    )
    return {
        "intent": "operation",
        "date": op_date,
        "type": type_,
        "amount": amount,
        "category": category,
        "comment": comment,
        "account": None,
        "transfer_direction": None,
        "card_tag": None,
        "card_effect": None,
        "needs_review": needs_review,
    }
