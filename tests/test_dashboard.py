from datetime import date
from decimal import Decimal

from finance_bot.core.dashboard import (fmt_amount, render_bar,
                                        render_categories, render_comparison,
                                        render_balance,
                                        render_subscription_line)
from finance_bot.database import queries
from finance_bot.handlers import dashboard as dashboard_handlers
from finance_bot.services import balance as balance_service


def test_fmt_amount():
    assert fmt_amount(Decimal("1234567.50")) == "1 234 568₽"
    assert fmt_amount(Decimal("450")) == "450₽"
    assert fmt_amount(0) == "0₽"


def test_render_bar():
    assert render_bar(Decimal(100), Decimal(100)) == "▓▓▓▓▓▓▓▓"
    assert render_bar(Decimal(0), Decimal(100)) == "░░░░░░░░"
    # маленькое, но ненулевое значение видно минимум одним сегментом
    assert render_bar(Decimal(1), Decimal(1000)).startswith("▓")
    assert render_bar(Decimal(50), Decimal(0)) == "░░░░░░░░"


def test_render_categories_sorted_input():
    rows = [
        {"category": "Еда дома", "total": Decimal(10000)},
        {"category": "Еда вне дома", "total": Decimal(2500)},
    ]
    out = render_categories(rows)
    lines = out.splitlines()
    assert lines[0].startswith("Еда дома")
    assert "10 000₽" in lines[0]
    assert "2 500₽" in lines[1]


def test_render_categories_empty():
    assert render_categories([]) == "Расходов нет."


def test_render_comparison():
    assert "+11%" in render_comparison(Decimal(42300), Decimal(38100))
    assert render_comparison(Decimal(100), Decimal(0)) == ""


def test_render_subscription_line():
    assert render_subscription_line(Decimal("2398")) == "Подписки: 2 398 ₽/мес"


def test_render_balance_labels_delta_as_period():
    rendered = render_balance(Decimal("100"), Decimal("30"))
    assert "Дельта за период" in rendered
    assert "Дельта за месяц" not in rendered


def test_render_balance_excludes_card_purchases_from_period_delta():
    rendered = render_balance(
        Decimal("1000"),
        Decimal("400"),
        card_purchase=Decimal("300"),
    )
    assert "Дельта за период: ＋900₽" in rendered
    assert "600₽" not in rendered


async def test_period_dashboard_keeps_card_purchase_in_expenses_not_delta(
    sqlite_database, monkeypatch,
):
    monkeypatch.setattr(dashboard_handlers, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    await queries.post_card_operation(
        debt_id=card["id"], effect="purchase", amount=Decimal("300"),
        op_date=date(2026, 11, 10), category="Продукты", comment="хлеб",
        source="test",
    )
    await queries.insert_operation(
        op_date=date(2026, 11, 10), type_="расход", amount=Decimal("100"),
        category="Транспорт", comment="метро", account=None, source="test",
        needs_review=False,
    )
    snapshot = await balance_service.get_snapshot()
    text = await dashboard_handlers.render_period(snapshot)
    assert "Расходы: 400₽" in text
    assert "Продукты" in text
    assert "Дельта за период: －100₽" in text
    assert "－400₽" not in text


async def _insert_money(decimal_amount, op_date, type_, category, direction=None):
    return await queries.insert_operation(
        op_date=op_date, type_=type_, amount=decimal_amount, category=category,
        comment=None, account=None, source="test", needs_review=False,
        transfer_direction=direction,
    )


async def test_today_dashboard_shows_income_and_transfers(sqlite_database):
    day = date(2026, 11, 10)
    await _insert_money(Decimal("100"), day, "расход", "Транспорт")
    await _insert_money(Decimal("500"), day, "доход", "Зарплата")
    await _insert_money(Decimal("700"), day, "перевод", None, "in")
    await _insert_money(Decimal("200"), day, "перевод", None, "out")

    text = await dashboard_handlers.render_range(day, day, "📊 Сегодня")

    assert "Расходы: 100₽" in text
    assert "Доходы: 500₽" in text
    assert "Переводы: ＋700₽ / －200₽" in text
    # дельта считает доходы и переводы, покупок по карте здесь нет
    assert "Дельта за период: ＋900₽" in text


async def test_week_dashboard_shows_income_and_transfers(sqlite_database):
    start, end = date(2026, 11, 4), date(2026, 11, 10)
    await _insert_money(Decimal("2500"), start, "расход", "Еда дома")
    await _insert_money(Decimal("3000"), end, "доход", "Фриланс")
    await _insert_money(Decimal("400"), end, "перевод", None, "in")

    text = await dashboard_handlers.render_range(start, end, "📊 Последние 7 дней")

    assert text.startswith("📊 Последние 7 дней")
    assert "Расходы: 2 500₽" in text
    assert "Доходы: 3 000₽" in text
    assert "Переводы: ＋400₽" in text
    assert "Дельта за период: ＋900₽" in text


async def test_day_dashboard_without_transfers_says_none(sqlite_database):
    day = date(2026, 11, 10)
    await _insert_money(Decimal("100"), day, "расход", "Транспорт")

    text = await dashboard_handlers.render_range(day, day, "📊 Сегодня")

    assert "Переводы: нет" in text
    assert "Доходы: 0₽" in text


class _FakeCallbackMessage:
    def __init__(self, text: str = ""):
        self.text = text
        self.edits: list[tuple[str, object]] = []

    async def edit_text(self, text, reply_markup=None):
        self.text = text
        self.edits.append((text, reply_markup))


class _FakeCallback:
    def __init__(self, data: str, text: str = ""):
        self.data = data
        self.message = _FakeCallbackMessage(text)
        self.answered = False

    async def answer(self):
        self.answered = True


def test_period_keyboard_has_month_button():
    markup = dashboard_handlers._keyboard(None)
    buttons = [button for row in markup.inline_keyboard for button in row]
    month = [button for button in buttons if button.text == "Месяц"]
    assert month, "на клавиатуре периода нет кнопки «Месяц»"
    assert month[0].callback_data == "dash:m:0"
    labels = [button.text for button in buttons]
    assert labels.index("Период") < labels.index("Месяц") < labels.index("Неделя")


async def test_month_button_opens_current_month(sqlite_database, monkeypatch):
    monkeypatch.setattr(dashboard_handlers, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    await _insert_money(Decimal("250"), date(2026, 11, 5), "расход", "Еда дома")
    await _insert_money(Decimal("900"), date(2026, 11, 6), "доход", "Фриланс")

    markup = dashboard_handlers._keyboard(None)
    button = next(
        b for row in markup.inline_keyboard for b in row if b.text == "Месяц"
    )
    callback = _FakeCallback(button.callback_data, text="📊 Период: 1 ноября — 10 ноября")

    await dashboard_handlers.on_dash_nav(callback)

    text, month_markup = callback.message.edits[-1]
    assert text.startswith("📊 Ноябрь 2026")
    assert "Расходы: 250₽" in text
    assert "Доходы: 900₽" in text
    assert any(b.text == "Неделя" for row in month_markup.inline_keyboard for b in row)
    assert callback.answered



def test_dashboard_month_navigation_labels(monkeypatch):
    monkeypatch.setattr(dashboard_handlers, "effective_today", lambda: date(2026, 1, 10))
    rows = dashboard_handlers._keyboard(-1).inline_keyboard
    assert [(button.text, button.callback_data) for button in rows[0]] == [
        ("◀ Ноябрь", "dash:m:-2"), ("Январь ▶", "dash:m:0"),
    ]
    assert [button.callback_data for button in rows[1]] == ["dash:w", "dash:d"]
