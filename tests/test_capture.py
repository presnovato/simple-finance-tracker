from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from finance_bot.core.dates import effective_today
from finance_bot.database import connection, queries
from finance_bot.handlers import capture
from finance_bot.handlers.capture import is_many_caption
from finance_bot.services import llm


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
    def __init__(self, text: str | None = None, caption: str | None = None):
        self.text = text
        self.caption = caption
        self.chat = SimpleNamespace(id=1)
        self.message_id = 1
        self.replies: list[str] = []
        self.reply_markups: list = []
        self.answers: list[str] = []
        self.edits: list[str] = []
        self.edit_markups: list = []

    async def reply(self, text, **kwargs):
        self.replies.append(text)
        self.reply_markups.append(kwargs.get("reply_markup"))
        return SimpleNamespace(message_id=777)

    async def answer(self, text, **_kwargs):
        self.answers.append(text)
        return SimpleNamespace(message_id=778)

    async def edit_text(self, text, **kwargs):
        self.edits.append(text)
        self.edit_markups.append(kwargs.get("reply_markup"))


class FakeCallback:
    def __init__(self, data: str, message: FakeMessage | None):
        self.data = data
        self.message = message
        self.answers: list[tuple] = []

    async def answer(self, text: str = "", **kwargs):
        self.answers.append((text, kwargs))


def _buttons(markup):
    if markup is None:
        return []
    return [button for row in markup.inline_keyboard for button in row]


async def _noop(*_args, **_kwargs):
    return None


def _operation(amount: str, **overrides) -> dict:
    parsed = {
        "intent": "operation",
        "date": effective_today(),
        "type": "расход",
        "amount": Decimal(amount),
        "category": "Еда дома",
        "comment": None,
        "account": None,
        "needs_review": False,
    }
    parsed.update(overrides)
    return parsed


class FakeBot:
    id = 0

    def __init__(self) -> None:
        self.downloads: list = []
        self.chat_actions: list = []

    async def download(self, file):
        self.downloads.append(file)
        return SimpleNamespace(read=lambda: b"data")

    async def send_chat_action(self, **kwargs):
        self.chat_actions.append(kwargs)
        return True


def test_many_mode_requires_explicit_caption_marker():
    assert is_many_caption("список") is True
    assert is_many_caption("Расходы за день") is True
    assert is_many_caption("обычный чек") is False
    assert is_many_caption(None) is False


def test_many_mode_command_is_one_shot():
    capture._awaiting_many_shot = True
    assert capture._consume_many_mode(None) is True
    assert capture._consume_many_mode(None) is False


def test_confirmation_keeps_kopecks():
    text = capture.confirmation_text(_operation("1250.50"))

    assert text == "✅ Записал: расход 1 250,50₽ · Еда дома"
    assert "1 251" not in text


def test_confirmation_whole_rubles_have_no_kopecks():
    text = capture.confirmation_text(_operation("1250"))

    assert "1 250₽" in text
    assert ",00" not in text


async def test_undo_line_keeps_kopecks(monkeypatch):
    async def restore(_op_id):
        return {
            "id": 1,
            "type": "расход",
            "amount": Decimal("1250.50"),
            "category": "Еда дома",
            "op_date": effective_today(),
            "comment": None,
        }

    monkeypatch.setattr(capture.queries, "restore_operation", restore)
    monkeypatch.setattr(capture.queries, "set_tg_message_id", _noop)
    message = FakeMessage()

    await capture.on_undo(FakeCallback("undo:1", message))

    assert message.edits[-1] == "✅ Вернул: расход 1 250,50₽ · Еда дома"
    assert "1 251" not in message.edits[-1]


async def test_unparsed_capture_asks_to_reply_with_amount_and_category(
    sqlite_database,
):
    message = FakeMessage(text="что-то непонятное")
    parsed = _operation("0")
    parsed["amount"] = None

    await capture.save_and_confirm(
        message,
        parsed,
        "бот-текст",
        check_duplicate=False,
    )

    text = message.replies[-1]
    assert "Ответь на это сообщение: сумма и категория" in text
    assert "допиши вручную" not in text.casefold()
    # Черновик лежит под id предупреждения, значит reply на него найдёт draft.
    pending = await queries.get_pending_capture(777)
    assert pending is not None
    assert pending["draft"]["amount"] is None


async def test_list_mode_is_cleared_by_text(sqlite_database, monkeypatch):
    async def handled(_message):
        return True

    monkeypatch.setattr(capture.manual, "handle_text", handled)
    capture._awaiting_many_shot = True

    await capture.on_text(FakeMessage("любой текст"))

    assert capture._awaiting_many_shot is False


async def test_list_mode_is_consumed_by_photo(monkeypatch):
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    capture._awaiting_many_shot = True
    message = FakeMessage(caption="чек")
    message.photo = [
        SimpleNamespace(
            file_size=capture.MAX_TELEGRAM_FILE_BYTES + 1,
            file_unique_id="f",
            file_id="id",
        )
    ]

    await capture.on_photo(message, FakeBot())

    assert capture._awaiting_many_shot is False


async def test_list_mode_is_cleared_by_other_message():
    capture._awaiting_many_shot = True

    await capture.on_other_message(FakeMessage())

    assert capture._awaiting_many_shot is False


async def test_unavailable_llm_stores_draft_and_replies(sqlite_database):
    message = FakeMessage(text="такси 450")
    error = llm.LLMUnavailable("таймаут")

    await capture.handle_llm_unavailable(message, error, source="бот-текст")

    assert message.replies
    assert "ИИ сейчас недоступен (таймаут)" in message.replies[0]
    draft = await queries.get_pending_capture(777)
    assert draft is not None
    assert draft["draft"]["amount"] is None


async def test_unavailable_llm_alerts_openrouter_once_per_window(sqlite_database):
    first = FakeMessage(text="x")
    error = llm.LLMUnavailable("ключ недействителен", status=401)

    await capture.handle_llm_unavailable(first, error, source="бот-текст")
    assert any("OpenRouter" in text for text in first.answers)

    second = FakeMessage(text="y")
    await capture.handle_llm_unavailable(second, error, source="бот-текст")
    assert second.answers == []


async def test_on_text_reports_llm_unavailable(sqlite_database, monkeypatch):
    message = FakeMessage(text="неизвестный запрос 450")

    async def handle_text(_message):
        return False

    async def no_debt(_message, _today):
        return False

    async def boom(_text, _today):
        raise llm.LLMUnavailable("таймаут")

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", no_debt)
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", boom)

    await capture.on_text(message)

    assert message.replies
    assert "ИИ сейчас недоступен" in message.replies[0]
    assert await queries.get_pending_capture(777) is not None


async def test_oversized_photo_is_not_downloaded(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    message = FakeMessage(caption="чек")
    message.photo = [
        SimpleNamespace(file_size=capture.MAX_TELEGRAM_FILE_BYTES + 1)
    ]
    bot = FakeBot()

    await capture.on_photo(message, bot)

    assert bot.downloads == []
    assert message.replies
    assert "20 МБ" in message.replies[0]


async def test_oversized_document_is_not_downloaded(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    message = FakeMessage()
    message.document = SimpleNamespace(
        mime_type="application/pdf",
        file_size=capture.MAX_TELEGRAM_FILE_BYTES + 1,
        file_name="receipt.pdf",
    )
    bot = FakeBot()

    await capture.on_document(message, bot)

    assert bot.downloads == []
    assert "20 МБ" in message.replies[0]


async def test_unsupported_document_explains_accepted_formats(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    message = FakeMessage()
    message.document = SimpleNamespace(
        mime_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
        file_size=1024,
        file_name="report.docx",
    )
    bot = FakeBot()

    await capture.on_document(message, bot)

    assert bot.downloads == []
    assert message.replies == [capture.UNSUPPORTED_FILE_TEXT]
    hint = message.replies[0]
    assert "PDF-чек" in hint
    assert "фото или скриншот" in hint
    assert "/manual" in hint


async def test_duplicate_keep_drops_warning_and_leaves_operation(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    today = effective_today()
    await queries.insert_operation(
        today, "расход", Decimal("100"), "Еда дома", "x", "Карта", "text", False,
    )
    message = FakeMessage(text="еда")
    message.message_id = 42

    await capture.save_and_confirm(message, _operation("100"), "бот-текст")

    buttons = _buttons(message.reply_markups[-1])
    keep = next(button for button in buttons if button.callback_data.startswith("keep:"))
    assert any(button.text == "Оставить" for button in buttons)
    before = len(await queries.list_operations(op_date=today))

    await capture.on_keep(FakeCallback(keep.callback_data, message))

    assert "дубль" not in message.edits[-1].casefold()
    assert message.edit_markups[-1].inline_keyboard == []
    assert len(await queries.list_operations(op_date=today)) == before


async def test_delete_names_balances_and_undo_restores(
    sqlite_database, monkeypatch
):
    today = date(2026, 9, 24)
    op_id = await queries.insert_operation(
        today, "расход", Decimal("100"), "Еда дома", None, None, "text", False,
    )

    async def links(_op_id):
        return ["операция кредитной карты", "возврат личного долга"]

    monkeypatch.setattr(capture.queries, "operation_links", links)
    message = FakeMessage()
    message.message_id = 55

    await capture.on_delete(FakeCallback(f"del:{op_id}", message))

    text = message.edits[-1]
    assert "Пересчитал остатки: операция кредитной карты, возврат личного долга." in text
    assert "«Удалённые»" in text
    undo = _buttons(message.edit_markups[-1])
    assert undo[0].text == "Вернуть"
    assert undo[0].callback_data == f"undo:{op_id}"
    assert await queries.get_operation(op_id) is None

    await capture.on_undo(FakeCallback(f"undo:{op_id}", message))

    restored = await queries.get_operation(op_id)
    assert restored is not None
    assert "Вернул" in message.edits[-1]
    assert message.edit_markups[-1].inline_keyboard == []
    assert await queries.get_by_tg_message_id(55) is not None


async def test_failed_delete_has_no_undo_button(sqlite_database, monkeypatch):
    today = date(2026, 9, 24)
    op_id = await queries.insert_operation(
        today, "расход", Decimal("40"), "Еда дома", None, None, "text", False,
    )

    async def refuse(_op_id):
        raise queries.DebtPaymentError("связан с долгом")

    monkeypatch.setattr(capture.queries, "soft_delete_operation", refuse)
    message = FakeMessage()

    await capture.on_delete(FakeCallback(f"del:{op_id}", message))

    assert message.edits[-1].startswith("⚠️")
    assert message.edit_markups[-1] is None
    assert await queries.get_operation(op_id) is not None


async def test_many_save_uses_per_item_duplicate_flag(sqlite_database, monkeypatch):
    items = [_operation("10"), _operation("20")]
    capture._pending_batches[5] = (items, [True, False], 1, 9)
    flags = []

    async def suspected(parsed):
        return parsed["amount"] == Decimal("10")

    async def save(*_args, **kwargs):
        flags.append(kwargs["suspected_duplicate"])
        return 3

    async def post(*_args, **_kwargs):
        return "skip"

    monkeypatch.setattr(capture, "_is_suspected", suspected)
    monkeypatch.setattr(capture, "save_and_confirm", save)
    monkeypatch.setattr(capture.credit_cards, "try_post_parsed_card", post, raising=False)
    message = FakeMessage()
    try:
        await capture.on_many_save(FakeCallback("many:save:5", message))
    finally:
        capture._pending_batches.pop(5, None)

    assert flags == [True, False]
    assert message.edits[-1] == "Сохранил 2 операции."
    assert message.edit_markups[-1].inline_keyboard == []
    assert 5 not in capture._pending_batches


async def test_many_save_and_cancel_do_not_claim_a_missing_batch_was_saved():
    message = FakeMessage(text="вопрос")

    await capture.on_many_save(FakeCallback("many:save:404", message))

    assert "скриншот" in message.edits[-1]
    assert "обработан" not in message.edits[-1].casefold()

    capture._pending_batches[8] = ([_operation("10")], [False], 1, 1)
    try:
        await capture.on_many_cancel(FakeCallback("many:cancel:8", message))
    finally:
        capture._pending_batches.pop(8, None)

    assert "ничего не записал" in message.edits[-1]
    await capture.on_many_cancel(FakeCallback("many:cancel:8", message))
    assert "скриншот" in message.edits[-1]
    assert "ничего не записал" not in message.edits[-1]
    assert "обработан" not in message.edits[-1].casefold()


async def test_save_many_posts_card_lines_before_ordinary_save(sqlite_database, monkeypatch):
    posted = []
    saved = []

    async def post(_message, parsed, source=None, **_kwargs):
        posted.append((parsed["amount"], source))
        return "posted" if parsed["amount"] == Decimal("10") else "skip"

    async def save(_message, parsed, _source, **_kwargs):
        saved.append(parsed["amount"])
        return 1

    async def suspected(_parsed):
        return False

    monkeypatch.setattr(capture.credit_cards, "try_post_parsed_card", post, raising=False)
    monkeypatch.setattr(capture, "save_and_confirm", save)
    monkeypatch.setattr(capture, "_is_suspected", suspected)

    await capture.save_many_and_confirm(
        FakeMessage(),
        [_operation("10"), _operation("20")],
        "бот-список",
    )

    assert posted == [(Decimal("10"), "бот-список"), (Decimal("20"), "бот-список")]
    assert saved == [Decimal("20")]


async def test_on_text_sends_card_command_to_llm_when_it_is_up(sqlite_database, monkeypatch):
    calls = []

    async def handle_text(_message):
        return False

    async def debt(_message, _today):
        calls.append("debt")
        return True

    async def offline(_message):
        calls.append("offline")
        return True

    async def extract(text, today):
        calls.append(("extract", text))
        return _operation("100", date=today, category="Продукты", card_effect="purchase")

    async def post(_message, parsed, source=None):
        calls.append(("post", source, parsed.get("card_effect")))
        return "posted"

    async def save(*_args, **_kwargs):
        calls.append("save")
        return 1

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", debt)
    monkeypatch.setattr(capture.credit_cards, "try_handle_credit_card", offline)
    monkeypatch.setattr(capture.credit_cards, "try_post_parsed_card", post, raising=False)
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    monkeypatch.setattr(capture, "save_and_confirm", save)

    await capture.on_text(FakeMessage("Продукты 100 #кредитка_альфа"))

    assert "debt" not in calls
    assert "offline" not in calls
    assert "save" not in calls
    assert calls[-1] == ("post", "бот-текст", "purchase")


async def test_on_text_saves_when_parsed_card_is_skipped(sqlite_database, monkeypatch):
    saved = []

    async def handle_text(_message):
        return False

    async def debt(_message, _today):
        return False

    async def extract(_text, today):
        return _operation("80", date=today)

    async def post(*_args, **_kwargs):
        return "skip"

    async def save(_message, _parsed, source, **_kwargs):
        saved.append(source)
        return 4

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", debt)
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    monkeypatch.setattr(capture.credit_cards, "try_post_parsed_card", post, raising=False)
    monkeypatch.setattr(capture, "save_and_confirm", save)

    await capture.on_text(FakeMessage("неизвестный запрос 80"))

    assert saved == ["бот-текст"]


async def test_on_text_keeps_explicit_card_tag_when_model_skips_it(sqlite_database, monkeypatch):
    calls = []

    async def handle_text(_message):
        return False

    async def debt(_message, _today):
        return False

    async def extract(_text, today):
        return _operation("100", date=today, category="Продукты")

    async def post(*_args, **_kwargs):
        return "skip"

    async def offline(message):
        calls.append(message.text)
        return True

    async def save(*_args, **_kwargs):
        calls.append("save")
        return 1

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", debt)
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    monkeypatch.setattr(capture.credit_cards, "try_post_parsed_card", post, raising=False)
    monkeypatch.setattr(capture.credit_cards, "try_handle_credit_card", offline)
    monkeypatch.setattr(capture, "save_and_confirm", save)

    await capture.on_text(FakeMessage("Продукты 100 #кредитка_альфа"))

    assert calls == ["Продукты 100 #кредитка_альфа"]


async def test_on_text_uses_card_command_when_llm_is_down(sqlite_database, monkeypatch):
    calls = []

    async def handle_text(_message):
        return False

    async def offline(message):
        calls.append(message.text)
        return True

    async def extract(*_args, **_kwargs):
        raise AssertionError("llm")

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.credit_cards, "try_handle_credit_card", offline)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    message = FakeMessage("Продукты 100 #кредитка_альфа")

    await capture.on_text(message)

    assert calls == ["Продукты 100 #кредитка_альфа"]
    assert message.replies == []


async def test_on_text_uses_card_command_when_extract_fails(sqlite_database, monkeypatch):
    calls = []

    async def handle_text(_message):
        return False

    async def debt(_message, _today):
        return False

    async def offline(message):
        calls.append(message.text)
        return True

    async def extract(*_args, **_kwargs):
        raise llm.LLMUnavailable("таймаут")

    monkeypatch.setattr(capture.manual, "handle_text", handle_text)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", debt)
    monkeypatch.setattr(capture.credit_cards, "try_handle_credit_card", offline)
    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    message = FakeMessage("Продукты 100 #кредитка_альфа")

    await capture.on_text(message)

    assert calls == ["Продукты 100 #кредитка_альфа"]
    assert await queries.get_pending_capture(777) is None


def _photo_message(caption: str | None = "чек") -> FakeMessage:
    message = FakeMessage(caption=caption)
    message.photo = [
        SimpleNamespace(file_size=1000, file_unique_id="photo-1", file_id="id-1")
    ]
    return message


@pytest.mark.parametrize("kind", [
    "message", "semicolon", "text/plain", "application/octet-stream", "application/pdf", "photo",
])
async def test_auto_batch_without_list_mode(sqlite_database, monkeypatch, kind):
    text = "600 Подписка на музыку\n450р магазин продукты\n1099р Отдал долг другу"
    if kind == "semicolon":
        text = text.replace("\n", "; ")
    calls = []

    async def respond(model, messages, plugins=None):
        calls.append(messages[-1]["content"])
        return """[
          {"type":"расход","amount":600,"category":"Подписки"},
          {"type":"расход","amount":450,"category":"Еда дома"},
          {"type":"перевод","amount":1099,"transfer_direction":"out"}
        ]"""

    monkeypatch.setattr(llm, "_call", respond)
    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    capture.clear_list_mode()
    bot = FakeBot()
    if kind in ("message", "semicolon"):
        message = FakeMessage(text)
        message.from_user = SimpleNamespace(id=1)
        await capture.on_text(message)
    elif kind == "photo":
        message = _photo_message(None)
        await capture.on_photo(message, bot)
    else:
        message = FakeMessage()
        pdf = kind == "application/pdf"
        data = b"%PDF-1.4\nstartxref\n9\n%%EOF" if pdf else text.encode("utf-8-sig")
        message.document = SimpleNamespace(
            mime_type=kind, file_name="list.pdf" if pdf else "list.TXT",
            file_size=len(data), file_unique_id="list", file_id="id",
        )

        async def download(doc):
            return SimpleNamespace(read=lambda: data)

        monkeypatch.setattr(bot, "download", download)
        await capture.on_document(message, bot)
        assert await queries.get_capture_file("list")
        await capture.on_document(message, bot)
        assert message.reply_markups[-1].inline_keyboard[0][0].callback_data == "file:save:1"
        await capture.on_file_skip(FakeCallback("file:skip:1", message))
    assert len(calls) == 1
    if kind not in ("application/pdf", "photo"):
        assert calls[0] == text
    rows = await queries.list_operations()
    assert [(row["amount"], row["type"]) for row in rows] == [
        (1099, "перевод"), (450, "расход"), (600, "расход")
    ]
    assert rows[0]["transfer_direction"] == "out"
    assert not await queries.list_subscriptions()
    assert "Сохранил 3 операции." in message.replies


async def test_invalid_txt_never_reaches_ai(sqlite_database, monkeypatch):
    monkeypatch.setattr(llm, "is_available", lambda: True)
    message = FakeMessage()
    bot = FakeBot()
    assert not await capture._process_file(
        message, bot, b"\x00\x00", "text/plain", "broken.txt", False, "бот-список"
    )
    assert message.replies == [capture.INVALID_TEXT_FILE_TEXT]
    assert not bot.chat_actions
    assert not await queries.list_operations()


async def test_empty_photo_explains_nothing_recognized(sqlite_database, monkeypatch):
    async def empty(_data, _mime, today):
        return [dict(llm.FALLBACK, date=today)]

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_image", empty)
    message = _photo_message()

    await capture.on_photo(message, FakeBot())

    text = message.replies[-1]
    assert "Ничего не распознал" in text
    assert "ни одной операции" in text
    assert "другой скриншот" in text
    assert "суммой и категорией" in text
    assert "Понял так" not in text
    assert "Записал" not in text
    # Черновик лежит под ответом бота: reply «450 еда» запишет операцию.
    pending = await queries.get_pending_capture(777)
    assert pending is not None
    assert pending["draft"]["amount"] is None
    # Пустой снимок не считаем обработанным — его можно прислать ещё раз.
    assert await queries.get_capture_file("photo-1") is None


async def test_empty_list_screenshot_asks_to_resend(sqlite_database, monkeypatch):
    async def empty(_data, _mime, _today):
        return []

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_image", empty)
    message = _photo_message("список")

    await capture.on_photo(message, FakeBot())

    text = message.replies[-1]
    assert "Ничего не распознал" in text
    assert "без обрезки списка" in text
    assert "Не смог разобрать список" not in text
    assert await queries.get_pending_capture(777) is None


async def test_repeated_subscription_message_is_saved_once(sqlite_database, monkeypatch):
    message = FakeMessage("подписка 899")
    message.from_user = SimpleNamespace(id=1)
    parsed = {"intent": "subscription", "title": "Сервис", "amount": Decimal("899")}
    await capture.save_subscription_and_confirm(message, parsed)
    await capture.save_subscription_and_confirm(message, parsed)
    monkeypatch.setattr(llm, "is_available", lambda: False)
    await capture.on_text(message)
    assert len(await queries.list_subscriptions()) == 1
    assert len(message.replies) == 1
    assert _buttons(message.reply_markups[0])[0].callback_data.startswith("subdel:")
    message.message_id += 1
    await capture.save_subscription_and_confirm(message, parsed)
    assert len(await queries.list_subscriptions()) == 2


@pytest.mark.parametrize("available", [True, False])
async def test_truncated_pdf_before_ocr(sqlite_database, monkeypatch, available):
    monkeypatch.setattr(llm, "is_available", lambda: available)
    message = FakeMessage()
    message.document = SimpleNamespace(
        mime_type="application/pdf", file_size=18, file_name="test.pdf",
        file_unique_id="fixture", file_id="fixture",
    )
    bot = FakeBot()

    async def download(doc):
        return SimpleNamespace(read=lambda: b"%PDF-1.4 truncated")

    monkeypatch.setattr(bot, "download", download)
    await capture.on_document(message, bot)
    assert message.replies == [capture.PDF_CORRUPT_TEXT]
    assert not bot.chat_actions
    assert await queries.get_capture_file("fixture") is None


async def test_empty_pdf_ocr_gets_same_answer(sqlite_database, monkeypatch):
    async def empty(_data, _filename, today):
        return []

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_pdf", empty)
    message = FakeMessage()

    await capture._process_file(
        message, FakeBot(), b"%PDF-1.4\nstartxref\n9\n%%EOF", "application/pdf", "receipt.pdf",
        False, "бот-чек",
    )

    assert "Ничего не распознал" in message.replies[-1]
    pending = await queries.get_pending_capture(777)
    assert pending is not None
    assert pending["draft"]["amount"] is None


async def test_non_empty_photo_still_saves_operation(sqlite_database, monkeypatch):
    async def parsed(_data, _mime, today):
        return [_operation("450", date=today)]

    async def notify(*_args, **_kwargs):
        return None

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_image", parsed)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", notify)
    message = _photo_message()

    await capture.on_photo(message, FakeBot())

    assert message.replies[-1] == "✅ Записал: расход 450₽ · Еда дома"
    assert len(await queries.list_operations(op_date=effective_today())) == 1
    assert await queries.get_capture_file("photo-1") is not None


@pytest.mark.parametrize("effect", ["purchase", "repayment"])
async def test_card_awaiting_review_cannot_post_even_with_active_tag(sqlite_database, monkeypatch, effect):
    await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )

    async def forbid_post(**kwargs):
        pytest.fail("unresolved card must not change debt")

    async def extract(text, today):
        parsed = _operation("100", card_tag="альфа", card_effect=effect, needs_review=True)
        assert await capture.credit_cards.try_post_parsed_card(
            message, parsed, source="бот-текст"
        ) == "skip"
        result = llm._validate_card_classification(parsed, [{"tag": "альфа"}], text)
        assert result["card_tag"] is None and result["card_effect"] is None
        return result

    monkeypatch.setattr(queries, "post_card_operation", forbid_post)
    monkeypatch.setattr(capture.manual, "handle_text", _noop)
    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", extract)
    message = FakeMessage("Продукты 100 #кредитка_альфа")
    await capture.on_text(message)
    saved, = await queries.list_operations()
    assert saved["needs_review"] and saved["amount"] == Decimal("100")


async def test_batch_rollback_and_callback_retry(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    message = FakeMessage()
    callback = FakeCallback("many:save:77", message)
    capture._pending_batches[77] = ([_operation("10"), _operation("20")], [True, False], 1, 77)
    insert = queries.insert_operation_once

    async def fail_second(**kwargs):
        if kwargs["source_item_index"] == 1:
            raise RuntimeError("write failed")
        return await insert(**kwargs)

    monkeypatch.setattr(queries, "insert_operation_once", fail_second)
    await capture.on_many_save(callback)
    assert not await queries.list_operations()
    assert not message.replies
    assert 77 in capture._pending_batches
    monkeypatch.setattr(queries, "insert_operation_once", insert)
    await capture.on_many_save(callback)
    assert 77 not in capture._pending_batches
    assert len(await queries.list_operations()) == 2
    assert message.edits[-1] == "Сохранил 2 операции."


@pytest.mark.parametrize("repeat", [False, True])
async def test_rejected_photo_repayment_is_not_saved(sqlite_database, monkeypatch, repeat):
    card = await queries.insert_debt(
        creditor="Банк", principal=Decimal("100"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="bank",
    )

    async def parsed(_data, _mime, today):
        return [_operation("100.01", date=today, card_tag="bank", card_effect="repayment")]

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_image", parsed)
    message = _photo_message()
    bot = FakeBot()
    if repeat:
        await queries.remember_capture_file("photo-1")
    await capture.on_photo(message, bot)
    if repeat:
        callback = FakeCallback(f"file:save:{message.message_id}", message)
        callback.bot = bot
        await capture.on_file_save(callback)
        assert callback.answers[-1][0] == "Не записал"
    else:
        assert await queries.get_capture_file("photo-1") is None
    assert "больше" in message.replies[-1]
    assert not await queries.list_operations()
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("100")


async def test_batch_preserves_same_day_identical_payments(sqlite_database, monkeypatch):
    today = effective_today()

    async def respond(_model, _messages, plugins=None):
        return (
            f'[{{"date":"{today.isoformat()}","type":"расход","amount":250,'
            '"category":"Еда вне дома","comment":"Кофе"},'
            f'{{"date":"{today.isoformat()}","type":"расход","amount":250,'
            '"category":"Еда вне дома","comment":"Кофе"}]'
        )

    monkeypatch.setattr(llm, "_call", respond)
    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    message = FakeMessage("кофе 250\nкофе 250")
    message.from_user = SimpleNamespace(id=1)

    await capture.on_text(message)

    rows = await queries.list_operations(op_date=today)
    assert len(rows) == 2
    assert [row["amount"] for row in rows] == [Decimal("250"), Decimal("250")]
    assert "Сохранил 2 операции." in message.replies
    assert not any("дубль" in reply.casefold() for reply in message.replies)


async def test_batch_skips_negative_and_invalid_items_and_uses_valid_count(
    sqlite_database, monkeypatch
):
    today = effective_today()
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    message = FakeMessage()
    message.message_id = 91
    items = [
        _operation("300", date=today),
        _operation("-250.90", date=today),
        _operation("100", date=None),
        {"intent": "operation", "date": today, "type": "расход", "amount": Decimal("NaN")},
    ]

    saved = await capture.save_many_and_confirm(message, items, "бот-список")

    assert saved is True
    rows = await queries.list_operations(op_date=today)
    assert [row["amount"] for row in rows] == [Decimal("300")]
    assert "Сохранил 1 операцию." in message.replies[-1]
    assert "Пропустил 3" in message.replies[-1]

    # PDF duplicate threshold must be computed against valid items only.
    pdf_message = FakeMessage()
    pdf_message.message_id = 92
    try:
        pdf_saved = await capture.save_many_and_confirm(
            pdf_message,
            [
                _operation("300", date=today),
                _operation("-50", date=today),
                _operation("0", date=today),
            ],
            "бот-список",
            pdf=True,
        )
        assert pdf_saved is False
        assert "1 из 1 операций похожи" in pdf_message.replies[-1]
        assert "Пропущу 2" in pdf_message.replies[-1]
    finally:
        capture._pending_batches.pop(92, None)


async def test_list_command_routes_single_line_text_as_batch(sqlite_database, monkeypatch):
    today = effective_today()
    calls = []

    async def extract_many(text, _today):
        calls.append(text)
        return [_operation("250", date=today), _operation("450", date=today)]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_text", extract_many)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    capture._awaiting_many_shot = True
    message = FakeMessage("кофе 250, такси 450")
    message.from_user = SimpleNamespace(id=1)

    await capture.on_text(message)

    assert capture._awaiting_many_shot is False
    assert calls == ["кофе 250, такси 450"]
    assert len(await queries.list_operations(op_date=today)) == 2


async def test_txt_with_only_negative_amount_uses_list_empty_message(
    sqlite_database, monkeypatch
):
    today = effective_today()

    async def extract_many(_text, _today):
        return [_operation("-250.90", date=today)]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_text", extract_many)
    message = FakeMessage()

    recognized = await capture._process_file(
        message, FakeBot(), "такси -250.90".encode("utf-8"),
        "text/plain", "list.txt", False, "бот-список",
    )

    assert recognized is False
    assert message.replies == [capture.EMPTY_SCREENSHOT_LIST_TEXT]
    assert not await queries.list_operations()


async def test_pdf_overflow_sentinel_rejected_even_with_invalid_item(
    sqlite_database, monkeypatch
):
    today = effective_today()
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    message = FakeMessage()
    message.message_id = 93
    items = [_operation(str(100 + i), date=today) for i in range(20)] + [
        _operation("-50", date=today),
    ]

    saved = await capture.save_many_and_confirm(
        message, items, "бот-список", pdf=True
    )

    assert saved is False
    assert "больше 20 операций" in message.replies[-1]
    assert not await queries.list_operations()


async def test_bot_text_capture_defaults_generic_card_to_debit_and_protects_credit(
    sqlite_database, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Альфа-Банк", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="альфа",
    )
    answers = iter([
        '{"type":"расход","amount":450,"category":"Еда дома","account":"карта",'
        '"comment":"Магазин","needs_review":false}',
        '{"type":"расход","amount":600,"category":"Прочее","account":"карта",'
        '"comment":"Оплата","needs_review":false}',
        '{"type":"расход","amount":300,"category":"Еда дома","account":"карта",'
        '"card_tag":"альфа","card_effect":"purchase","needs_review":false}',
    ])

    async def fake_call(*_args, **_kwargs):
        return next(answers)

    monkeypatch.setattr(capture.manual, "handle_text", _noop)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", _noop)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)

    debit_msg = FakeMessage("оплата картой продукты 450")
    debit_msg.message_id = 201
    await capture.on_text(debit_msg)
    assert "⚠️" not in debit_msg.replies[-1]

    credit_unknown_msg = FakeMessage("оплата кредитной картой 600")
    credit_unknown_msg.message_id = 202
    await capture.on_text(credit_unknown_msg)
    assert "⚠️" in credit_unknown_msg.replies[-1]

    credit_active_msg = FakeMessage("в альфе продукты 300")
    credit_active_msg.message_id = 203
    await capture.on_text(credit_active_msg)
    assert "Покупка 300" in credit_active_msg.replies[-1]

    ops = {row["amount"]: row for row in await queries.list_operations()}
    assert ops[Decimal("450")]["account"] == "карта"
    assert ops[Decimal("450")]["needs_review"] is False
    assert ops[Decimal("600")]["needs_review"] is True
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1300.00")
