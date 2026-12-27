from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from finance_bot.core.dates import format_day_month
from finance_bot.database import connection, queries
from finance_bot.handlers import capture, manual
from finance_bot.handlers.manual import parse_manual_brief, parse_manual_date


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "finance.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield tmp_path / "finance.db"
    finally:
        await connection.close_pool()


class FakeMessage:
    def __init__(self, text: str | None = None):
        self.text = text
        self.from_user = SimpleNamespace(id=1)
        self.answers: list[str] = []
        self.answer_markups: list = []
        self.edits: list[str] = []
        self.edit_markups: list = []

    async def answer(self, text, reply_markup=None, **_kwargs):
        self.answers.append(text)
        self.answer_markups.append(reply_markup)
        return SimpleNamespace(message_id=10)

    async def edit_text(self, text, reply_markup=None, **_kwargs):
        self.edits.append(text)
        self.edit_markups.append(reply_markup)


class FakeCallback:
    def __init__(self, data: str, message: FakeMessage | None):
        self.data = data
        self.message = message
        self.from_user = SimpleNamespace(id=1)
        self.answers: list[tuple] = []

    async def answer(self, text: str = "", **kwargs):
        self.answers.append((text, kwargs))


@pytest.fixture(autouse=True)
def _fake_callback_type(monkeypatch):
    # Хендлеры различают Message и CallbackQuery через isinstance; подменяем
    # тип, чтобы фейк попадал в ветку редактирования сообщения.
    monkeypatch.setattr(manual, "CallbackQuery", FakeCallback)


def _buttons(markup):
    if markup is None:
        return []
    return [button for row in markup.inline_keyboard for button in row]


async def _noop(*_args, **_kwargs):
    return None


def _draft(**overrides) -> dict:
    draft = {
        "type": "расход",
        "amount": "1250.50",
        "category": "Еда дома",
        "op_date": "2026-09-17",
    }
    draft.update(overrides)
    return draft


def test_manual_date_parser_is_deterministic():
    today = date(2026, 9, 17)
    assert parse_manual_date("сегодня", today) == today
    assert parse_manual_date("вчера", today) == date(2026, 9, 16)
    assert parse_manual_date("2026-09-01", today) == date(2026, 9, 1)
    assert parse_manual_date("01.09.2026", today) == date(2026, 9, 1)
    assert parse_manual_date("завтра", today) == date(2026, 9, 18)
    assert parse_manual_date("послезавтра", today) is None
    assert parse_manual_date("не дата", today) is None


def test_manual_date_parser_shows_tomorrow_as_readable_day():
    today = date(2026, 12, 13)
    tomorrow = parse_manual_date("завтра", today)

    assert tomorrow == date(2026, 12, 14)
    assert format_day_month(tomorrow) == "14 декабря"


def test_manual_confirmation_keeps_kopecks_and_readable_date():
    text = manual._confirmation_text(_draft())

    assert "1 250,50₽" in text
    assert "1 251" not in text
    assert "за 17 сентября" in text


def test_manual_confirmation_whole_rubles_have_no_kopecks():
    text = manual._confirmation_text(_draft(amount="1250"))

    assert "1 250₽" in text
    assert ",00" not in text


async def test_date_step_moves_to_comment(sqlite_database, monkeypatch):
    today = date(2026, 9, 17)
    monkeypatch.setattr(manual, "effective_today", lambda: today)
    await queries.save_manual_capture_session(1, manual.DATE_STEP, _draft())
    message = FakeMessage()

    await manual.on_date(FakeCallback("manual:date:today", message))

    assert "комментарий" in message.edits[-1]
    callbacks = [button.callback_data for button in _buttons(message.edit_markups[-1])]
    assert "manual:skip:comment" in callbacks
    assert "manual:back:date" in callbacks
    session = await queries.get_manual_capture_session(1)
    assert session["step"] == manual.COMMENT_STEP
    assert session["draft"]["op_date"] == today.isoformat()


async def test_typing_tomorrow_is_accepted(sqlite_database, monkeypatch):
    today = date(2026, 9, 17)
    monkeypatch.setattr(manual, "effective_today", lambda: today)
    await queries.save_manual_capture_session(
        1, manual.DATE_STEP, _draft(op_date=None)
    )
    message = FakeMessage("завтра")

    assert await manual.handle_text(message) is True

    session = await queries.get_manual_capture_session(1)
    assert session["step"] == manual.COMMENT_STEP
    assert session["draft"]["op_date"] == "2026-09-18"
    assert "комментарий" in message.answers[-1]
    assert "за 18 сентября" in manual._confirmation_text(session["draft"])


async def test_comment_skip_goes_to_confirmation(sqlite_database):
    await queries.save_manual_capture_session(1, manual.COMMENT_STEP, _draft())
    message = FakeMessage()

    await manual.on_skip(FakeCallback("manual:skip:comment", message))

    assert message.edits[-1].startswith("Проверь:")
    session = await queries.get_manual_capture_session(1)
    assert session["step"] == manual.CONFIRM_STEP


def test_manual_amount_step_has_back_button():
    _, markup = manual._step_prompt(manual.AMOUNT_STEP, _draft())

    callbacks = [button.callback_data for button in _buttons(markup)]
    assert "manual:back:type" in callbacks
    assert "manual:cancel" in callbacks


async def test_back_returns_to_previous_step(sqlite_database):
    await queries.save_manual_capture_session(
        1,
        manual.CATEGORY_STEP,
        {"type": "расход", "amount": "1250.50"},
    )
    message = FakeMessage()

    await manual.on_back(FakeCallback("manual:back:amount", message))

    assert "сумму" in message.edits[-1]
    session = await queries.get_manual_capture_session(1)
    assert session["step"] == manual.AMOUNT_STEP
    assert "amount" not in session["draft"]
    assert session["draft"]["type"] == "расход"


async def test_stale_session_asks_to_start_manual_again(sqlite_database):
    message = FakeMessage()
    callback = FakeCallback("manual:confirm", message)

    await manual.on_confirm(callback)

    text, kwargs = callback.answers[0]
    assert "Сценарий устарел" in text
    assert "/manual" in text
    assert kwargs.get("show_alert") is True


async def test_manual_confirm_shows_kopecks(sqlite_database, monkeypatch):
    async def create_operation(**_kwargs):
        return {
            "type": "расход",
            "amount": Decimal("1250.50"),
            "category": "Еда дома",
            "op_date": "2026-09-17",
        }, None

    monkeypatch.setattr(manual.operation_service, "create_operation", create_operation)
    monkeypatch.setattr(manual.budget_service, "notify_after_new_expense", _noop)
    await queries.save_manual_capture_session(1, manual.CONFIRM_STEP, _draft())
    message = FakeMessage()

    await manual.on_confirm(FakeCallback("manual:confirm", message))

    assert "1 250,50₽" in message.edits[-1]
    assert "1 251" not in message.edits[-1]


async def test_cancel_clears_list_mode(sqlite_database):
    capture._awaiting_many_shot = True

    await manual.cmd_cancel(FakeMessage("/cancel"))

    assert capture._awaiting_many_shot is False


async def test_cancel_button_clears_list_mode(sqlite_database):
    capture._awaiting_many_shot = True
    message = FakeMessage()

    await manual.on_cancel(FakeCallback("manual:cancel", message))

    assert capture._awaiting_many_shot is False


def test_manual_brief_extracts_known_fields_without_llm():
    draft = parse_manual_brief(
        "расход 850 Еда дома вчера карта, комментарий: ужин",
        date(2026, 9, 17),
    )

    assert draft == {
        "type": "расход",
        "amount": "850",
        "category": "Еда дома",
        "op_date": "2026-09-16",
        "account": "карта",
        "comment": "ужин",
    }


def test_manual_brief_keeps_transfer_without_category():
    draft = parse_manual_brief("перевод 5000 себе вчера", date(2026, 9, 17))

    assert draft["type"] == "перевод"
    assert draft["amount"] == "5000"
    assert draft["transfer_direction"] == "self"
    assert draft["category"] is None


def test_manual_brief_keeps_other_income_distinct_by_operation_type():
    draft = parse_manual_brief("доход 2000 Прочее продажа вещи", date(2026, 9, 17))

    assert draft["type"] == "доход"
    assert draft["amount"] == "2000"
    assert draft["category"] == "Прочее"


async def test_manual_capture_session_round_trip(sqlite_database):
    await queries.save_manual_capture_session(
        1,
        "amount",
        {"type": "расход", "category": "Еда дома"},
    )
    session = await queries.get_manual_capture_session(1)
    assert session is not None
    assert session["step"] == "amount"
    assert session["draft"] == {"type": "расход", "category": "Еда дома"}

    await queries.save_manual_capture_session(
        1,
        "date",
        {"amount": "1250.50"},
    )
    assert (await queries.get_manual_capture_session(1))["step"] == "date"
    await queries.delete_manual_capture_session(1)
    assert await queries.get_manual_capture_session(1) is None
