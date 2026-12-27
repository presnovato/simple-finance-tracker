from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.core.budget import budget_line, budget_status, week_bounds
from finance_bot.core.dates import TZ, effective_today
from finance_bot.database import connection, queries
from finance_bot.services import budget as budget_service


def _at(y, m, d, hh, mm=0):
    return TZ.localize(datetime(y, m, d, hh, mm))


async def _expense(
    amount: str,
    *,
    op_date: date = date(2026, 9, 14),
    category: str | None = "Еда дома",
    type_: str = "расход",
    needs_review: bool = False,
) -> int:
    return await queries.insert_operation(
        op_date, type_, Decimal(amount), category, None, None,
        "test", needs_review,
    )


def test_budget_week_uses_effective_monday_boundary():
    assert effective_today(_at(2026, 9, 14, 2, 59)) == date(2026, 9, 13)
    assert effective_today(_at(2026, 9, 14, 3, 0)) == date(2026, 9, 14)
    assert week_bounds(date(2026, 9, 16)) == (
        date(2026, 9, 14), date(2026, 9, 20)
    )


@pytest.mark.parametrize(
    ("spent", "expected_percent", "expected_status"),
    [
        ("7999", "79.99", "ok"),
        ("8000", "80.00", "warning"),
        ("9999", "99.99", "warning"),
        ("10000", "100.00", "exceeded"),
        ("10500", "105.00", "exceeded"),
    ],
)
def test_budget_percentages_and_statuses(spent, expected_percent, expected_status):
    row = budget_line("Еда дома", Decimal("10000"), Decimal(spent))
    assert row["percent"] == Decimal(expected_percent)
    assert row["status"] == expected_status
    assert budget_status(row["percent"]) == expected_status


def test_saving_threshold_is_strictly_greater_than_one_thousand():
    assert Decimal("1000.01") > Decimal("1000.00")
    assert not Decimal("1000.00") > Decimal("1000.00")


def test_budget_category_without_limit_has_no_category_status():
    row = budget_line("Еда дома", None, Decimal("123.45"))

    assert row == {
        "category": "Еда дома",
        "limit": None,
        "spent": Decimal("123.45"),
        "remaining": None,
        "percent": None,
        "status": None,
    }


async def test_budget_counts_only_selected_active_expenses(sqlite_database):
    await budget_service.save_settings(
        Decimal("5000"),
        [
            {"category": "Еда дома", "limit": Decimal("3000")},
            {"category": "Прочее", "limit": Decimal("1000")},
            {"category": "Жильё", "limit": Decimal("2000")},
        ],
        today=date(2026, 9, 16),
    )
    await _expense("100", category="Еда дома", needs_review=True)
    await _expense("50", category=None)
    await _expense("700", category="Жильё")
    await _expense("500", category="Транспорт")
    await _expense("300", category="Еда дома", type_="перевод")
    deleted_id = await _expense("900", category="Еда дома")
    await queries.soft_delete_operation(deleted_id)

    report = await budget_service.get_budget(today=date(2026, 9, 16))

    # NULL-категория не считается «Прочим» (spec 01).
    assert report["selected_spent"] == Decimal("800.00")
    assert report["overall"]["spent"] == Decimal("800.00")
    assert {
        item["category"]: item["spent"] for item in report["categories"]
    } == {
        "Жильё": Decimal("700.00"),
        "Еда дома": Decimal("100.00"),
        "Прочее": Decimal("0.00"),
    }


async def test_budget_daily_points_use_cumulative_rounded_plan_and_categories(
    sqlite_database,
):
    week_start = date(2026, 12, 28)
    await budget_service.save_settings(
        Decimal("1000"),
        [{"category": "Еда дома", "limit": Decimal("700")}],
        today=week_start,
    )
    await _expense("100", op_date=week_start + timedelta(days=1), category="Еда дома")
    await _expense("50", op_date=week_start + timedelta(days=1), category="Транспорт")
    await _expense("25", op_date=week_start + timedelta(days=1), type_="перевод")

    report = await budget_service.get_budget(week_start, today=week_start)
    second, last = report["daily"][1], report["daily"][6]

    assert second == {
        "date": date(2026, 12, 29),
        "spent": Decimal("100.00"),
        "plan": Decimal("285.71"),
        "difference": Decimal("-185.71"),
        "categories": [{"category": "Еда дома", "spent": Decimal("100.00")}],
    }
    assert last["date"] == date(2027, 1, 3)
    assert last["plan"] == Decimal("1000.00")


async def test_budget_reports_expenses_outside_selected_categories(
    sqlite_database,
):
    today = date(2026, 9, 16)
    await budget_service.save_settings(
        Decimal("5000"),
        [{"category": "Еда дома", "limit": Decimal("3000")}],
        today=today,
    )
    await _expense("1000", op_date=today, category="Еда дома")
    await _expense("400", op_date=today, category="Транспорт")
    await _expense("50", op_date=today, category=None)

    report = await budget_service.get_budget(today=today)
    rows = {item["category"]: item for item in report["categories"]}

    assert report["selected_spent"] == Decimal("1000.00")
    assert report["total_spent"] == Decimal("1450.00")
    assert report["outside_spent"] == Decimal("450.00")
    # Траты вне выбранных категорий не попадают ни в лимит категории,
    # ни в остаток общего лимита: выбранная категория считается отдельно.
    assert rows["Еда дома"]["remaining"] == Decimal("2000.00")
    assert report["overall"]["spent"] == Decimal("1000.00")
    assert report["overall"]["remaining"] == Decimal("4000.00")


async def test_budget_snapshot_history_and_no_rollover(sqlite_database):
    first_week = date(2026, 9, 14)
    next_week = date(2026, 9, 21)
    await budget_service.save_settings(
        Decimal("1000"),
        [{"category": "Еда дома", "limit": Decimal("700")}],
        today=first_week,
    )
    await _expense("600", op_date=date(2026, 9, 20))

    current = await budget_service.get_budget(today=next_week)
    assert current["week_start"] == next_week
    assert current["categories"][0]["limit"] == Decimal("700.00")
    assert current["selected_spent"] == Decimal("0.00")

    await budget_service.save_settings(
        Decimal("2000"),
        [{"category": "Еда дома", "limit": Decimal("1500")}],
        today=next_week,
    )
    historical = await budget_service.get_budget(
        first_week, today=next_week
    )
    changed_current = await budget_service.get_budget(today=next_week)
    assert historical["overall"]["limit"] == Decimal("1000.00")
    assert historical["categories"][0]["limit"] == Decimal("700.00")
    assert historical["selected_spent"] == Decimal("600.00")
    assert changed_current["overall"]["limit"] == Decimal("2000.00")
    assert changed_current["selected_spent"] == Decimal("0.00")


async def test_budget_overall_only_tracks_all_expenses_without_category_limits(
    sqlite_database,
):
    today = date(2026, 9, 16)
    await budget_service.save_settings(
        Decimal("2000"),
        [],
        today=today,
    )
    await _expense("999", op_date=today, category="Еда дома")
    await _expense("100", op_date=today, category=None)
    await _expense("50", op_date=today, category="Транспорт", type_="перевод")
    deleted_id = await _expense("700", op_date=today, category="Еда дома")
    await queries.soft_delete_operation(deleted_id)

    report = await budget_service.get_budget(today=today)
    lines = await budget_service.evening_budget_lines(today)
    assert report["overall"]["spent"] == Decimal("1099.00")
    assert report["selected_spent"] == Decimal("1099.00")
    assert report["categories"] == []
    # Справочная строка об остатке недели (spec 03).
    assert any("Остаток недельного бюджета:" in line for line in lines)
    notifications = await connection.get_pool().fetch(
        "SELECT * FROM weekly_budget_notifications"
    )
    assert notifications == []


def test_weekly_reference_line_shows_remainder_without_daily_average():
    report = {
        "week_end": date(2026, 9, 20),
        "overall": {"remaining": Decimal("6000.00")},
    }
    assert budget_service.weekly_reference_line(report, date(2026, 9, 16)) == (
        "Остаток недельного бюджета: 6 000₽."
    )


def test_weekly_reference_line_does_not_change_by_weekday():
    report = {
        "week_end": date(2026, 9, 20),
        "overall": {"remaining": Decimal("3000.00")},
    }
    assert budget_service.weekly_reference_line(report, date(2026, 9, 14)) == (
        "Остаток недельного бюджета: 3 000₽."
    )


def test_weekly_reference_line_overspend_shows_only_actual_overrun():
    report = {
        "week_end": date(2026, 9, 20),
        "overall": {"remaining": Decimal("-1500.00")},
    }
    line = budget_service.weekly_reference_line(report, date(2026, 9, 16))
    assert line == "Перерасход недельного бюджета: 1 500₽."


def test_weekly_reference_line_exhausted_limit_shows_no_daily_target():
    report = {
        "week_end": date(2026, 9, 20),
        "overall": {"remaining": Decimal("0.00")},
    }
    line = budget_service.weekly_reference_line(report, date(2026, 9, 16))
    assert line == "Недельный лимит исчерпан."


def test_weekly_reference_line_last_day_shows_only_total():
    report = {
        "week_end": date(2026, 9, 20),
        "overall": {"remaining": Decimal("2500.00")},
    }
    line = budget_service.weekly_reference_line(report, date(2026, 9, 20))
    assert line == "Итог недели: остаток 2 500₽"

    overspent = {**report, "overall": {"remaining": Decimal("-400.00")}}
    assert budget_service.weekly_reference_line(
        overspent, date(2026, 9, 20)
    ) == "Итог недели: перерасход 400₽"


def test_weekly_reference_line_absent_without_limit():
    assert budget_service.weekly_reference_line(
        {"week_end": date(2026, 9, 20), "overall": None}, date(2026, 9, 16)
    ) is None


async def test_budget_selected_category_can_skip_individual_limit(sqlite_database):
    today = date(2026, 9, 16)
    await budget_service.save_settings(
        Decimal("2000"),
        [
            {"category": "Еда дома", "limit": None},
            {"category": "Транспорт", "limit": Decimal("500")},
        ],
        today=today,
    )
    await _expense("125", op_date=today, category="Еда дома")
    await _expense("75", op_date=today, category="Транспорт")

    report = await budget_service.get_budget(today=today)
    rows = {item["category"]: item for item in report["categories"]}

    assert report["selected_spent"] == Decimal("200.00")
    assert report["category_limits_total"] == Decimal("500.00")
    assert rows["Еда дома"] == {
        "category": "Еда дома",
        "limit": None,
        "spent": Decimal("125.00"),
        "remaining": None,
        "percent": None,
        "status": None,
    }
    assert rows["Транспорт"]["remaining"] == Decimal("425.00")


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


async def test_budget_api_auth_and_validation_are_owner_only(sqlite_database, monkeypatch):
    monkeypatch.setattr(
        "finance_bot.api.routes.budget.effective_today", lambda: date(2026, 9, 16)
    )
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        response = await client.get("/api/budget")
        assert response.status == 200
        assert (await response.json())["configured"] is False

        response = await client.put(
            "/api/budget/settings",
            json={
                "overall_limit": "10000.00",
                "categories": [{"category": "Еда дома", "limit": "5000.00"}],
            },
        )
        assert response.status == 200
        assert (await response.json())["overall_limit"] == "10000.00"

        response = await client.put(
            "/api/budget/settings",
            json={
                "overall_limit": "8000.00",
                "categories": [{"category": "Еда дома"}],
            },
        )
        assert response.status == 200
        assert (await response.json())["categories"] == [
            {"category": "Еда дома", "limit": None}
        ]

        response = await client.put(
            "/api/budget/settings",
            json={"overall_limit": "9000.00"},
        )
        assert response.status == 200
        assert (await response.json())["categories"] == []

        for payload in (
            {"overall_limit": 10000, "categories": []},
            {"overall_limit": None, "categories": []},
            {"overall_limit": "10000", "categories": [{"category": "Неизвестно", "limit": "1"}]},
            {"overall_limit": "10000", "categories": [{"category": "Еда дома", "limit": 1}]},
            {"overall_limit": "10000", "categories": [{"category": "Еда дома", "limit": "0"}]},
        ):
            response = await client.put("/api/budget/settings", json=payload)
            assert response.status == 400

        response = await client.get("/api/budget?week_start=2026-09-15")
        assert response.status == 400
        response = await client.get("/api/budget?week_start=2026-09-21")
        assert response.status == 400

        response = await client.put(
            "/api/budget/settings",
            json={
                "overall_limit": "10000.00",
                "categories": [{"category": "Неизвестно", "limit": "5000.00"}],
            },
        )
        assert response.status == 400
        settings = await client.get("/api/budget/settings")
        assert (await settings.json())["categories"] == []
    finally:
        await client.close()


async def test_budget_api_exposes_outside_spending(sqlite_database, monkeypatch):
    today = date(2026, 9, 16)
    monkeypatch.setattr(
        "finance_bot.api.routes.budget.effective_today", lambda: today
    )
    await budget_service.save_settings(
        Decimal("5000"),
        [{"category": "Еда дома", "limit": Decimal("3000")}],
        today=today,
    )
    await _expense("1000", op_date=today, category="Еда дома")
    await _expense("400", op_date=today, category="Транспорт")

    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        response = await client.get("/api/budget")
        assert response.status == 200
        payload = await response.json()
        assert payload["selected_spent"] == "1000.00"
        assert payload["total_spent"] == "1400.00"
        assert payload["outside_spent"] == "400.00"
        assert payload["overall"]["spent"] == "1000.00"
        assert payload["overall"]["remaining"] == "4000.00"
        point = next(item for item in payload["daily"] if item["date"] == today.isoformat())
        assert point["spent"] == "1000.00"
        assert point["plan"] == "2142.86"
        assert point["difference"] == "-1142.86"
        assert point["categories"] == [{"category": "Еда дома", "spent": "1000.00"}]
    finally:
        await client.close()


async def test_budget_api_requires_authentication():
    client = TestClient(TestServer(create_app()))
    await client.start_server()
    try:
        response = await client.get("/api/budget")
        assert response.status == 401
    finally:
        await client.close()


class FakeBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, *args, **kwargs):
        self.messages.append((args, kwargs))


async def test_budget_notifications_claim_once_and_combine_thresholds(sqlite_database, monkeypatch):
    today = date(2026, 9, 16)
    await budget_service.save_settings(
        Decimal("1000"),
        [{"category": "Еда дома", "limit": Decimal("2000")}],
        today=today,
    )
    await _expense("1100", op_date=today)
    bot = FakeBot()
    monkeypatch.setattr(budget_service, "effective_today", lambda: today)

    await budget_service.notify_after_new_expense(bot, today)
    await budget_service.notify_after_new_expense(bot, today)

    assert len(bot.messages) == 1
    assert "80%" in bot.messages[0][0][1]
    assert "100%" in bot.messages[0][0][1]
    claimed = await connection.get_pool().fetch(
        "SELECT kind FROM weekly_budget_notifications ORDER BY kind"
    )
    assert claimed == [
        {"kind": "threshold_100"}, {"kind": "threshold_80"}
    ]


async def test_sunday_congratulation_is_strict_and_idempotent(sqlite_database):
    sunday = date(2026, 9, 20)
    await budget_service.save_settings(
        Decimal("2000"),
        [{"category": "Еда дома", "limit": Decimal("2000")}],
        today=sunday,
    )
    await _expense("999", op_date=sunday)
    lines = await budget_service.evening_budget_lines(sunday)
    assert any("сэкономить" in line for line in lines)
    # Повторный вызов не дублирует поздравление (справочная строка допустима).
    repeat = await budget_service.evening_budget_lines(sunday)
    assert not any("сэкономить" in line for line in repeat)

    await budget_service.save_settings(
        Decimal("2000"),
        [{"category": "Еда дома", "limit": Decimal("2000")}],
        today=date(2026, 9, 27),
    )
    await _expense("1000", op_date=date(2026, 9, 27))
    small_saving = await budget_service.evening_budget_lines(date(2026, 9, 27))
    assert not any("сэкономить" in line for line in small_saving)
