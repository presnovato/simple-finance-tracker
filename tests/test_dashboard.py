from datetime import date
from decimal import Decimal

import pytest

from finance_bot.core.dashboard import (fmt_amount, render_bar,
                                        render_categories, render_comparison,
                                        render_balance,
                                        render_subscription_line)
from finance_bot.database import connection, queries
from finance_bot.handlers import dashboard as dashboard_handlers
from finance_bot.services import balance as balance_service


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "finance.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield
    finally:
        await connection.close_pool()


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
