"""Локальный разбор простых операций и строгая быстрая сумма."""

from datetime import date
from decimal import Decimal

import pytest

from finance_bot.core.local_capture import (
    _EXPENSE_ALIASES,
    _INCOME_ALIASES,
    parse_local_operation,
)
from finance_bot.core.parsing import parse_quick_amount

TODAY = date(2026, 7, 5)


def _expense(text: str, category: str, amount: str = "600", **extra):
    op = parse_local_operation(text, TODAY)
    assert op is not None, text
    assert op["type"] == "расход"
    assert op["category"] == category
    assert op["amount"] == Decimal(amount)
    for key, value in extra.items():
        assert op[key] == value
    return op


def _income(text: str, category: str, amount: str = "600", **extra):
    op = parse_local_operation(text, TODAY)
    assert op is not None, text
    assert op["type"] == "доход"
    assert op["category"] == category
    assert op["amount"] == Decimal(amount)
    for key, value in extra.items():
        assert op[key] == value
    return op


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("500", "500"),
        ("500 ₽", "500"),
        ("500руб", "500"),
        ("500 руб.", "500"),
        ("500 рублей", "500"),
        ("500 рубль", "500"),
        ("500 рубля", "500"),
        ("500 р.", "500"),
        ("1 200,50 ₽", "1200.50"),
        ("1\u00a0200\u202f000", "1200000"),
        ("1947р", "1947"),
    ],
)
def test_quick_amount_accepts_currency_words_and_valid_grouping(text, expected):
    assert parse_quick_amount(text) == Decimal(expected)


@pytest.mark.parametrize(
    "text",
    [
        "1 23",
        "12 34",
        "1 2345",
        "1  000",
        "1 23 456",
        "500,000",
        "500 копеек",
        "500 долларов",
        "1947 Покупка",
        "0",
        "0 рублей",
        "1e20",
        "99999999999",
    ],
)
def test_quick_amount_rejects_bad_currency_or_grouping(text):
    assert parse_quick_amount(text) is None


def test_bare_amount_keeps_old_quick_contract():
    assert parse_quick_amount("+600") is None
    assert parse_local_operation("+600", TODAY)["type"] == "доход"
    op = parse_local_operation("500", TODAY)
    assert op["type"] == "расход"
    assert op["category"] == "Прочее"
    assert op["amount"] == Decimal("500")
    assert op["date"] == TODAY
    assert op["comment"] is None
    assert op["needs_review"] is True


def test_signs_and_kopecks():
    _expense("-600р продукты", "Еда дома", "600")
    _income("+600р реклама", "Реклама", "600")
    op = _expense("1 250,50 ₽ Яндекс Лавка", "Еда дома", "1250.50")
    assert op["comment"] == "Яндекс Лавка"
    _expense("− 600 р такси", "Транспорт")


def test_common_patterns_and_comment_preserves_details():
    op = _expense("Вчера 600р ВкусВилл продукты", "Еда дома")
    assert op["date"] == date(2026, 7, 4)
    assert op["comment"] == "ВкусВилл продукты"
    assert op["needs_review"] is False

    assert _expense("600р готовая еда", "Еда вне дома")["comment"] == "готовая еда"
    assert _expense("метро транспорт 600", "Транспорт")["comment"] == (
        "метро транспорт"
    )
    assert _income("+600р зарплата", "Зарплата")["comment"] == "зарплата"
    assert _expense("600р лекарства", "Здоровье")["comment"] == "лекарства"
    assert _expense("600р плата за аренду", "Жильё")["comment"] == (
        "плата за аренду"
    )


def test_explicit_category_wins_over_merchant():
    op = _expense("Surf Coffee 300р досуг", "Досуг", "300")
    assert op["comment"] == "Surf Coffee досуг"
    _expense("ВкусВилл 600р транспорт", "Транспорт")


def test_inferred_previous_year_requires_review():
    today = date(2026, 12, 30)
    inferred = parse_local_operation("31.12 600 продукты", today)
    assert inferred["date"] == date(2025, 12, 31)
    assert inferred["needs_review"] is True
    assert not parse_local_operation("31.12.2025 600 продукты", today)["needs_review"]


def test_dates_prefix_relative_and_conflicts():
    assert parse_local_operation("сегодня 600 продукты", TODAY)["date"] == TODAY
    assert parse_local_operation("2026-07-04 600 продукты", TODAY)["date"] == (
        date(2026, 7, 4)
    )
    assert parse_local_operation("04.07 600 продукты", TODAY)["date"] == (
        date(2026, 7, 4)
    )
    assert parse_local_operation("04.07.2025 600 продукты", TODAY)["date"] == (
        date(2025, 7, 4)
    )
    future = parse_local_operation("2027-01-01 600 продукты", TODAY)
    assert future["date"] == TODAY
    assert future["needs_review"] is True
    old = parse_local_operation("01.01.2020 600 продукты", TODAY)
    assert old["needs_review"] is True
    for text in (
        "вчера сегодня 600 продукты",
        "2026-07-04 вчера 600 продукты",
        "завтра 600 продукты",
    ):
        assert parse_local_operation(text, TODAY) is None


def test_all_12_expense_categories_have_aliases_and_parse():
    assert len(_EXPENSE_ALIASES) == 12
    for category, aliases in _EXPENSE_ALIASES.items():
        assert len(aliases) >= 5, category
        assert any(
            parse_local_operation(f"600 {alias}", TODAY) is not None
            for alias in aliases[:2]
        ), category
    for category in _EXPENSE_ALIASES:
        _expense(f"600 {category}", category)


def test_all_5_income_categories_have_aliases_and_parse():
    assert len(_INCOME_ALIASES) == 5
    for category, aliases in _INCOME_ALIASES.items():
        assert len(aliases) >= 5, category
        _income(f"+600 {category}", category)


def test_ambiguous_incomes_need_explicit_direction():
    _expense("600 подарки", "Люди и подарки")
    _income("+600 подарки", "Подарки")
    _expense("600 прочее", "Прочее")
    _income("+600 прочее", "Прочее")
    _income("+600 услуги", "Услуги")
    _income("600 зарплата", "Зарплата")
    assert parse_local_operation("600 реклама", TODAY) is None
    for text in ("расход 600 реклама", "600 реклама расход", "-600 реклама"):
        _expense(text, "Прочее", needs_review=True)
    _income("доход 600 реклама", "Реклама")
    for text in (
        "600 услуги",
        "-600 услуги",
    ):
        assert parse_local_operation(text, TODAY) is None


def test_direction_words():
    _income("доход 600 зарплата", "Зарплата", comment="зарплата")
    _expense("расход 600 продукты", "Еда дома", comment="продукты")
    assert parse_local_operation("доход расход 600 продукты", TODAY) is None
    assert parse_local_operation("+600р расход продукты", TODAY) is None


@pytest.mark.parametrize(
    ("merchant", "category"),
    [
        ("Пятёрочка", "Еда дома"),
        ("Магнит", "Еда дома"),
        ("Перекрёсток", "Еда дома"),
        ("Чижик", "Еда дома"),
        ("Лента", "Еда дома"),
        ("Дикси", "Еда дома"),
        ("ВкусВилл", "Еда дома"),
        ("Ашан", "Еда дома"),
        ("О’Кей", "Еда дома"),
        ("Спар", "Еда дома"),
        ("Верный", "Еда дома"),
        ("Монетка", "Еда дома"),
        ("Ярче!", "Еда дома"),
        ("Глобус", "Еда дома"),
        ("Азбука вкуса", "Еда дома"),
        ("Самокат", "Еда дома"),
        ("Яндекс Лавка", "Еда дома"),
        ("Озон Фреш", "Еда дома"),
        ("Ozon Fresh", "Еда дома"),
        ("География вкуса", "Еда вне дома"),
        ("Пятёрочка доставка", "Еда дома"),
        ("кофе", "Еда вне дома"),
        ("Семишагофф", "Еда дома"),
        ("Бристоль", "Еда дома"),
        ("Красное и Белое", "Еда дома"),
        ("Ермолино", "Еда дома"),
        ("Магнолия", "Еда дома"),
        ("Светофор", "Еда дома"),
        ("Винлаб", "Еда дома"),
        ("Мария-Ра", "Еда дома"),
        ("Командор", "Еда дома"),
        ("Surf Coffee", "Еда вне дома"),
        ("PRIME кафе", "Еда вне дома"),
        ("Вкусно и точка", "Еда вне дома"),
        ("Rostic's/KFC", "Еда вне дома"),
        ("Rostic's", "Еда вне дома"),
        ("KFC", "Еда вне дома"),
        ("Додо Пицца", "Еда вне дома"),
        ("Бургер Кинг", "Еда вне дома"),
    ],
)
def test_known_merchants(merchant, category):
    op = _expense(f"600р {merchant}", category)
    assert op["comment"] == merchant


def test_brands_in_any_order_and_conflicting_merchants_rejected():
    _expense("ВкусВилл 600", "Еда дома")
    assert parse_local_operation("окей 600", TODAY) is None
    assert parse_local_operation("Окей 600", TODAY) is None
    assert parse_local_operation("600 ВкусВилл Магнит", TODAY)["category"] == (
        "Еда дома"
    )
    assert parse_local_operation("600 ВкусВилл Додо Пицца", TODAY) is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "продукты",
        "0р продукты",
        "1 23 продукты",
        "12 34 продукты",
        "1 0000 продукты",
        "600 продукты 2 кг",
        "600 продукты 700 такси",
        "600 продукты завтра",
        "600 не продукты",
        "такси 600?",
        "$600 такси",
        "600€",
        "++600",
        ".50 такси",
        "исправь 600 продукты",
        "это не 600 продукты",
        "600 продукты и транспорт",
        "600 продукты такси",
        "+600 продукты",
        "-600 зарплата",
        "600 перевод",
        "переведи 600",
        "600 на карту",
        "600 с карты",
        "добавь карту 600",
        "занял 600",
        "дал в долг 600",
        "взял кредит 600",
        "оформи подписку 600",
        "создай подписку 600",
        "подписка 600 в месяц",
        "подписка 600 на месяц",
        "ежемесячная подписка 600",
        "600 подписка на сервис",
        "600 неизвестный магазин",
        "600р продукты; 700р такси",
        "окей 600",
        "Окей 600",
    ],
)
def test_rejects_ambiguous_extra_words_corrections_and_creations(text):
    assert parse_local_operation(text, TODAY) is None


def test_expense_category_aliases_include_expected_meanings():
    assert _expense("600р кредит", "Финансовые обязательства")["comment"] == "кредит"
    assert _expense("600р подписка", "Подписки")["comment"] == "подписка"
    assert _expense("600р погашение долга", "Финансовые обязательства")
    assert _expense("600р бытовая техника", "Покупки и техника")
    assert _expense("600р бытовая химия", "Быт")


def test_large_amount_marks_review_and_limits_reject():
    op = parse_local_operation("600000 продукты", TODAY)
    assert op["amount"] == Decimal("600000")
    assert op["needs_review"] is True
    assert parse_local_operation("99999999999 продукты", TODAY) is None
