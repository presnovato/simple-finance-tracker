"""S24: reply-правка операции, выбор цели и защита связанных данных."""

import asyncio
import itertools
import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.handlers import capture, edit
from finance_bot.services import llm

_REPLY_IDS = itertools.count(10000)


class FakeMessage:
    def __init__(
        self,
        text: str | None = None,
        message_id: int = 1,
        reply_to_message: SimpleNamespace | None = None,
    ):
        self.text = text
        self.caption = None
        self.message_id = message_id
        self.chat = SimpleNamespace(id=1)
        self.from_user = SimpleNamespace(id=1)
        self.reply_to_message = reply_to_message
        self.bot = None
        self.replies: list[str] = []
        self.reply_markups: list = []
        self.reply_results: list[SimpleNamespace] = []
        self.edits: list[str] = []
        self.edit_markups: list = []
        self.answered: list[tuple] = []

    async def reply(self, text, **kwargs):
        sent = SimpleNamespace(message_id=next(_REPLY_IDS))
        self.replies.append(text)
        self.reply_markups.append(kwargs.get("reply_markup"))
        self.reply_results.append(sent)
        return sent

    async def answer(self, text, **kwargs):
        self.answered.append((text, kwargs))
        return SimpleNamespace(message_id=next(_REPLY_IDS))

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


def _reply_target(message_id: int = 500):
    return SimpleNamespace(
        message_id=message_id,
        text="Подтверждение операции",
        caption=None,
    )


def _load_fixture(name: str) -> list[dict]:
    path = Path("evals/S24") / name
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.fixture(autouse=True)
def _clear_pending_targets():
    edit._pending_targets.clear()
    yield
    edit._pending_targets.clear()


async def _create_operation(record: dict, *, tg_message_id: int = 500) -> int:
    raw_date = record["op_date"]
    op_date = (
        raw_date if isinstance(raw_date, date) else date.fromisoformat(raw_date)
    )
    op_id = await queries.insert_operation(
        op_date=op_date,
        type_=record["type"],
        amount=Decimal(str(record["amount"])),
        category=record.get("category"),
        comment=record.get("comment"),
        account=record.get("account"),
        source="бот-текст",
        needs_review=bool(record.get("needs_review", False)),
        transfer_direction=record.get("transfer_direction"),
    )
    if record.get("note") is not None:
        await queries.patch_operation(op_id, {"note": record["note"]})
    await queries.set_tg_message_id(op_id, tg_message_id)
    return op_id


def _install_model_output(monkeypatch, model_output) -> None:
    async def fake_cards():
        return []

    async def fake_call(*_args, **_kwargs):
        if isinstance(model_output, str):
            return model_output
        return json.dumps(model_output, ensure_ascii=False)

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)


def _assert_expected_changes(op: dict, expected: dict) -> None:
    for field, value in expected.items():
        actual = op[field]
        if field == "amount":
            assert actual == Decimal(str(value))
        elif field == "op_date":
            assert actual == date.fromisoformat(value)
        else:
            assert actual == value, field


def test_s24_model_eval_fixture_has_required_groups_and_version():
    cases = _load_fixture("cases.jsonl")
    assert len(cases) == 10
    assert Counter(case["group"] for case in cases) == {
        "amount": 2,
        "category": 2,
        "comment": 2,
        "ambiguous_target": 2,
        "invalid_request": 2,
    }
    assert len({case["id"] for case in cases}) == 10
    operation_fields = {
        "op_date", "type", "amount", "category", "comment",
        "account", "transfer_direction", "note",
    }
    editable_fields = operation_fields - {"note"}
    for case in cases:
        assert operation_fields <= set(case["operation"]), case["id"]
        assert edit.is_explicit_correction(case["instruction"]), case["id"]
        if case["expected_action"] == "edit":
            assert case["expected_changes"], case["id"]
            assert set(case["expected_changes"]) <= editable_fields, case["id"]
            assert "note" in case["preserve"], case["id"]
        else:
            assert case["expected_action"] in {"ask_target", "reject"}
            assert case["expected_changes"] == {}, case["id"]
    readme = Path("evals/S24/README.md").read_text(encoding="utf-8")
    assert "2026-12-28-v1" in readme


@pytest.mark.parametrize("text", [
    "исправь сумму на 540",
    "Исправь категорию на Транспорт",
    "поменяй комментарий",
    "не то, исправить сумму 540",
    "измени дату на вчера",
    "замени категорию на Здоровье",
])
def test_s24_detects_explicit_correction_requests(text):
    assert edit.is_explicit_correction(text) is True


@pytest.mark.parametrize("text", [
    "такси 540",
    "продукты 540",
    "кофе 200",
    "купил исправитель 500",
    "заменитель фильтра 300",
    "заменить масло 3500",
    "заменить масло на 3500",
    "поменять шины 8000",
    "я исправил ошибку 100",
])
def test_s24_ordinary_purchase_is_not_explicit_correction(text):
    assert edit.is_explicit_correction(text) is False


@pytest.mark.parametrize(
    "case",
    _load_fixture("reply-corrections.jsonl"),
    ids=lambda case: case["id"],
)
async def test_s24_deterministic_reply_corrections_keep_id_and_preserve_fields(
    sqlite_database, monkeypatch, case
):
    op_id = await _create_operation(case["operation"], tg_message_id=500)
    before = await queries.get_operation(op_id)
    _install_model_output(monkeypatch, case["model_output"])
    message = FakeMessage(
        case["instruction"],
        message_id=70,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    after = await queries.get_operation(op_id)
    rows = await queries.list_operations(limit=100)
    assert [row["id"] for row in rows] == [op_id]
    assert after["id"] == op_id
    assert after["tg_message_id"] == message.reply_results[0].message_id
    assert after["needs_review"] is False
    assert after["note"] == before["note"]
    _assert_expected_changes(after, case["expected_changes"])
    for field in (
        "op_date", "type", "amount", "category", "comment",
        "account", "transfer_direction",
    ):
        if field not in case["expected_changes"]:
            assert after[field] == before[field], (case["id"], field)
    assert "Исправил" in message.replies[0]


@pytest.mark.parametrize(
    "case",
    _load_fixture("partial-edits.jsonl"),
    ids=lambda case: case["id"],
)
async def test_s24_deterministic_partial_edits_preserve_untouched_fields_and_note(
    sqlite_database, monkeypatch, case
):
    op_id = await _create_operation(case["operation"], tg_message_id=500)
    before = await queries.get_operation(op_id)
    _install_model_output(monkeypatch, case["model_output"])
    message = FakeMessage(
        case["instruction"],
        message_id=71,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    after = await queries.get_operation(op_id)
    assert [row["id"] for row in await queries.list_operations(limit=100)] == [op_id]
    assert after["id"] == op_id
    assert after["note"] == before["note"] == case["operation"]["note"]
    _assert_expected_changes(after, case["expected_changes"])
    for field in (
        "op_date", "type", "amount", "category", "comment",
        "account", "transfer_direction", "note", "needs_review",
    ):
        if field not in case["expected_changes"]:
            assert after[field] == before[field], (case["id"], field)


async def test_s24_confirmation_shows_amount_type_category_comment_and_relinks(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": False,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    _install_model_output(monkeypatch, {
        "amount": 650, "category": "Здоровье", "comment": "аптека на Ленина",
    })
    message = FakeMessage(
        "исправь сумму на 650, категорию на Здоровье и комментарий",
        message_id=72,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    text = message.replies[0]
    assert "расход" in text
    assert "650₽" in text
    assert "Здоровье" in text
    assert "аптека на Ленина" in text
    new_id = message.reply_results[0].message_id
    assert await queries.get_by_tg_message_id(500) is None
    assert (await queries.get_by_tg_message_id(new_id))["id"] == op_id


async def test_s24_explicit_correction_without_target_offers_last_five_and_no_write(
    sqlite_database, monkeypatch
):
    created = []
    for index in range(6):
        record = {
            "op_date": "2026-07-20", "type": "расход", "amount": 100 * (index + 1),
            "category": "Еда дома", "comment": f"покупка {index + 1}",
            "account": "нал", "transfer_direction": None, "note": "заметка",
            "needs_review": False,
        }
        created.append(await _create_operation(record, tg_message_id=500 + index))
    before = [
        await queries.get_operation(op_id) for op_id in created
    ]

    async def fail_correct(*_args, **_kwargs):
        raise AssertionError("ИИ нельзя звать до выбора цели")

    monkeypatch.setattr(edit.llm, "correct_operation", fail_correct)
    message = FakeMessage("исправь сумму на 540", message_id=77)

    await capture.on_text(message)

    rows = await queries.list_operations(limit=100)
    assert len(rows) == 6
    after = [await queries.get_operation(op_id) for op_id in created]
    assert after == before
    assert len(message.replies) == 1
    reply_text = message.replies[0]
    assert "ничего не записал" in reply_text.casefold()
    assert "подтверждение" in reply_text.casefold()
    buttons = _buttons(message.reply_markups[0])
    assert len(buttons) == 5
    assert all(button.callback_data.startswith("edit:pick:") for button in buttons)
    button_ids = [int(button.callback_data.split(":")[-1]) for button in buttons]
    newest = await queries.list_operations(limit=5)
    assert button_ids == [row["id"] for row in newest]
    assert created[0] not in button_ids
    assert len(edit._pending_targets) == 1


async def test_s24_explicit_correction_without_operations_writes_nothing(
    sqlite_database,
):
    message = FakeMessage("исправь сумму на 540", message_id=78)

    await capture.on_text(message)

    assert await queries.list_operations() == []
    assert message.replies == [edit.NO_OPERATIONS_TEXT]
    assert edit._pending_targets == {}


async def test_s24_choosing_target_applies_instruction_and_relinks_confirmation(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": False,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    request = FakeMessage("исправь сумму на 540", message_id=79)
    await capture.on_text(request)
    button = _buttons(request.reply_markups[0])[0]
    picker_message = FakeMessage(message_id=request.reply_results[0].message_id)

    _install_model_output(monkeypatch, {"amount": 540})
    callback = FakeCallback(button.callback_data, picker_message)
    await edit.on_pick_correction_target(callback)

    after = await queries.get_operation(op_id)
    assert after["id"] == op_id
    assert after["amount"] == Decimal("540")
    assert after["comment"] == "булочная"
    assert after["note"] == "вернуть сдачу"
    assert len(await queries.list_operations(limit=100)) == 1
    assert after["tg_message_id"] == picker_message.message_id
    assert "Исправил" in picker_message.edits[-1]
    assert callback.answers[0][0] == "Исправил"
    assert edit._pending_targets == {}

    stale = FakeCallback(button.callback_data, picker_message)
    await edit.on_pick_correction_target(stale)
    assert stale.answers[0][0] == edit.STALE_TARGET_TEXT
    assert stale.answers[0][1]["show_alert"] is True
    assert (await queries.get_operation(op_id))["amount"] == Decimal("540")
    assert len(await queries.list_operations(limit=100)) == 1


async def test_s24_stale_target_and_missing_operation_answer_without_writing(
    sqlite_database,
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": False,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    request = FakeMessage("исправь сумму на 540", message_id=80)
    await capture.on_text(request)
    button = _buttons(request.reply_markups[0])[0]
    callback_message = FakeMessage(message_id=request.reply_results[0].message_id)

    stale = FakeCallback("edit:pick:bad-token:999", callback_message)
    await edit.on_pick_correction_target(stale)
    assert stale.answers[0][0] == edit.STALE_TARGET_TEXT
    assert stale.answers[0][1]["show_alert"] is True

    other = FakeCallback(button.callback_data, FakeMessage(message_id=999))
    await edit.on_pick_correction_target(other)
    assert other.answers[0][0] == edit.STALE_TARGET_TEXT
    assert len(edit._pending_targets) == 1

    await queries.soft_delete_operation(op_id)
    missing = FakeCallback(button.callback_data, callback_message)
    await edit.on_pick_correction_target(missing)
    assert missing.answers[0][0] == edit.MISSING_TARGET_TEXT
    assert missing.answers[0][1]["show_alert"] is True
    assert await queries.get_operation(op_id) is None
    assert edit._pending_targets == {}


@pytest.mark.parametrize("case", [
    case for case in _load_fixture("cases.jsonl")
    if case["group"] == "ambiguous_target"
], ids=lambda case: case["id"])
async def test_s24_ambiguous_target_examples_offer_choice_without_writing(
    sqlite_database, case
):
    op_id = await _create_operation(case["operation"], tg_message_id=500)
    before = await queries.get_operation(op_id)
    message = FakeMessage(case["instruction"], message_id=81)

    await capture.on_text(message)

    assert await queries.get_operation(op_id) == before
    assert len(await queries.list_operations(limit=100)) == 1
    buttons = _buttons(message.reply_markups[0])
    assert len(buttons) == 1
    assert buttons[0].callback_data.endswith(f":{op_id}")
    assert "ничего не записал" in message.replies[0].casefold()


async def test_s24_capture_entrypoint_routes_explicit_correction_to_choice(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": False,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    before = await queries.get_operation(op_id)

    async def fail_extract(*_args, **_kwargs):
        raise AssertionError("явная правка не должна идти в новый capture")

    monkeypatch.setattr(llm, "extract_from_text", fail_extract)
    message = FakeMessage("исправь сумму на 540", message_id=86)

    await capture.on_text(message)

    assert await queries.get_operation(op_id) == before
    assert len(await queries.list_operations(limit=100)) == 1
    assert "ничего не записал" in message.replies[0].casefold()
    assert len(_buttons(message.reply_markups[0])) == 1


async def test_s24_ordinary_purchase_remains_new_capture(
    sqlite_database, monkeypatch
):
    async def fake_extract(text, today):
        return {
            "intent": "operation",
            "date": today,
            "type": "расход",
            "amount": Decimal("540"),
            "category": "Транспорт",
            "comment": "такси",
            "account": None,
            "transfer_direction": None,
            "needs_review": False,
        }

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", fake_extract)
    message = FakeMessage("неизвестный запрос 540", message_id=82)

    await capture.on_text(message)

    assert edit.is_explicit_correction(message.text) is False
    rows = await queries.list_operations(limit=100)
    assert len(rows) == 1
    assert rows[0]["id"] != 0
    assert rows[0]["amount"] == Decimal("540")
    assert rows[0]["category"] == "Транспорт"
    assert rows[0]["type"] == "расход"
    assert "Записал" in message.replies[0]


@pytest.mark.parametrize("raw_output", [
    "сломанный JSON",
    '{"amount": null, "type": "расход"}',
    '{"amount": "", "type": "расход"}',
    '{"amount": 0, "type": "расход"}',
    '{"amount": 540, "type": "трата"}',
    '{"amount": 540, "type": "расход", "date": "2099-01-01"}',
    '{"amount": 540, "type": "расход", "date": "не-дата"}',
    '{"amount": 540, "date": "2026-07-20oops"}',
], ids=[
    "broken-json", "empty-amount", "blank-amount", "zero-amount",
    "unknown-type", "future-date", "malformed-date", "trailing-date-junk",
])
async def test_s24_invalid_correction_keeps_record_and_original_target(
    sqlite_database, monkeypatch, raw_output
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": True,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    before = await queries.get_operation(op_id)
    _install_model_output(monkeypatch, raw_output)
    message = FakeMessage(
        "исправь сумму на 540",
        message_id=83,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    assert await queries.get_operation(op_id) == before
    assert [row["id"] for row in await queries.list_operations(limit=100)] == [op_id]
    assert message.replies == [edit.INVALID_CORRECTION_TEXT]
    assert (await queries.get_by_tg_message_id(500))["id"] == op_id


@pytest.mark.parametrize("case", [
    case for case in _load_fixture("cases.jsonl")
    if case["group"] == "invalid_request"
], ids=lambda case: case["id"])
async def test_s24_invalid_request_fixture_examples_keep_record_unchanged(
    sqlite_database, monkeypatch, case
):
    op_id = await _create_operation(case["operation"], tg_message_id=500)
    before = await queries.get_operation(op_id)
    _install_model_output(monkeypatch, case["simulated_model_output"])
    message = FakeMessage(
        case["instruction"],
        message_id=84,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    assert await queries.get_operation(op_id) == before
    assert len(await queries.list_operations(limit=100)) == 1
    assert message.replies == [edit.INVALID_CORRECTION_TEXT]
    assert (await queries.get_by_tg_message_id(500))["id"] == op_id


async def test_s24_handler_rejects_future_date_returned_by_service(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": True,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    before = await queries.get_operation(op_id)

    async def fake_correct(*_args, **_kwargs):
        return {
            "amount": Decimal("540"),
            "type": "расход",
            "category": "Еда дома",
            "comment": "булочная",
            "account": "нал",
            "date": date(2099, 1, 1),
            "transfer_direction": None,
        }

    monkeypatch.setattr(edit.llm, "correct_operation", fake_correct)
    message = FakeMessage(
        "исправь дату на 2099-01-01",
        message_id=85,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    assert await queries.get_operation(op_id) == before
    assert len(await queries.list_operations(limit=100)) == 1
    assert message.replies == [edit.INVALID_CORRECTION_TEXT]


async def test_s24_llm_unavailable_keeps_record_and_original_target(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": True,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    before = await queries.get_operation(op_id)

    async def unavailable(*_args, **_kwargs):
        raise llm.LLMUnavailable("таймаут")

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", unavailable)
    message = FakeMessage(
        "исправь сумму на 540",
        message_id=86,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    assert await queries.get_operation(op_id) == before
    assert len(await queries.list_operations(limit=100)) == 1
    assert message.replies == [edit.LLM_CORRECTION_UNAVAILABLE_TEXT]
    assert "подтверждение" in message.replies[0]
    assert "/manual" in message.replies[0]
    assert (await queries.get_by_tg_message_id(500))["id"] == op_id


async def test_s24_retry_after_error_and_after_success_uses_new_confirmation_target(
    sqlite_database, monkeypatch
):
    record = {
        "op_date": "2026-07-20", "type": "расход", "amount": 450,
        "category": "Еда дома", "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
        "needs_review": True,
    }
    op_id = await _create_operation(record, tg_message_id=500)
    state = {"raw": "не JSON"}

    async def fake_cards():
        return []

    async def fake_call(*_args, **_kwargs):
        return state["raw"]

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)

    failed = FakeMessage(
        "исправь сумму на 540",
        message_id=87,
        reply_to_message=_reply_target(500),
    )
    await edit.on_correction(failed)
    assert failed.replies == [edit.INVALID_CORRECTION_TEXT]
    assert (await queries.get_operation(op_id))["amount"] == Decimal("450")

    state["raw"] = '{"amount": 540}'
    first = FakeMessage(
        "исправь сумму на 540",
        message_id=88,
        reply_to_message=_reply_target(500),
    )
    await edit.on_correction(first)
    first_target = first.reply_results[0].message_id
    after_first = await queries.get_operation(op_id)
    assert after_first["amount"] == Decimal("540")
    assert after_first["tg_message_id"] == first_target
    assert await queries.get_by_tg_message_id(500) is None
    assert (await queries.get_by_tg_message_id(first_target))["id"] == op_id

    state["raw"] = '{"comment": "обед"}'
    second = FakeMessage(
        "исправь комментарий на обед",
        message_id=89,
        reply_to_message=_reply_target(first_target),
    )
    await edit.on_correction(second)
    second_target = second.reply_results[0].message_id
    after_second = await queries.get_operation(op_id)
    assert after_second["id"] == op_id
    assert after_second["amount"] == Decimal("540")
    assert after_second["comment"] == "обед"
    assert after_second["note"] == "вернуть сдачу"
    assert after_second["tg_message_id"] == second_target
    assert [row["id"] for row in await queries.list_operations(limit=100)] == [op_id]


async def test_s24_cannot_change_type_of_linked_card_operation(
    sqlite_database, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="альфа",
    )
    operation, _ = await queries.post_card_operation(
        debt_id=card["id"], effect="purchase", amount=Decimal("1000"),
        op_date=date(2026, 7, 20), category="Еда дома", comment="продукты",
        source="бот-текст",
    )
    await queries.set_tg_message_id(operation["id"], 500)
    before_op = await queries.get_operation(operation["id"])
    before_debt = await queries.get_debt(card["id"])
    before_movement = await get_pool().fetchrow(
        "SELECT effect, amount, voided FROM card_movements WHERE operation_id = ?",
        operation["id"],
    )
    _install_model_output(monkeypatch, {"type": "доход", "category": "Зарплата"})
    message = FakeMessage(
        "это доход",
        message_id=90,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    after_op = await queries.get_operation(operation["id"])
    after_debt = await queries.get_debt(card["id"])
    after_movement = await get_pool().fetchrow(
        "SELECT effect, amount, voided FROM card_movements WHERE operation_id = ?",
        operation["id"],
    )
    assert after_op == before_op
    assert after_debt["balance"] == before_debt["balance"]
    assert dict(after_movement) == dict(before_movement)
    assert await queries.operation_links(operation["id"]) == [
        "операция кредитной карты"
    ]
    assert len(await queries.list_operations(limit=100)) == 1
    assert (await queries.get_by_tg_message_id(500))["id"] == operation["id"]
    assert "Не изменил операцию" in message.replies[0]
    assert "нельзя сменить тип операции кредитной карты" in message.replies[0]


async def test_s24_cannot_change_type_of_linked_credit_payment(
    sqlite_database, monkeypatch
):
    debt = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
    )
    op_id = await queries.insert_operation(
        op_date=date(2026, 7, 20), type_="расход", amount=Decimal("100"),
        category="Финансовые обязательства", comment="Платёж по кредиту",
        account=None, source="бот-долг", needs_review=False,
    )
    await queries.set_tg_message_id(op_id, 500)
    await queries.record_debt_payment(
        debt["id"], op_id, date(2026, 7, 20), Decimal("100"),
        principal_amount=Decimal("75"),
    )
    before_op = await queries.get_operation(op_id)
    before_debt = await queries.get_debt(debt["id"])
    before_payment = await get_pool().fetchrow(
        "SELECT amount, principal_amount, pay_date FROM debt_payments "
        "WHERE operation_id = ?",
        op_id,
    )
    _install_model_output(monkeypatch, {"type": "доход", "category": "Зарплата"})
    message = FakeMessage(
        "это доход",
        message_id=91,
        reply_to_message=_reply_target(500),
    )

    await edit.on_correction(message)

    after_op = await queries.get_operation(op_id)
    after_debt = await queries.get_debt(debt["id"])
    after_payment = await get_pool().fetchrow(
        "SELECT amount, principal_amount, pay_date FROM debt_payments "
        "WHERE operation_id = ?",
        op_id,
    )
    assert after_op == before_op
    assert after_debt["balance"] == before_debt["balance"]
    assert dict(after_payment) == dict(before_payment)
    assert await queries.operation_links(op_id) == ["платёж по кредиту"]
    assert len(await queries.list_operations(limit=100)) == 1
    assert (await queries.get_by_tg_message_id(500))["id"] == op_id
    assert "Не изменил операцию" in message.replies[0]
    assert "нельзя сменить тип операции платежа по кредиту" in message.replies[0]


async def test_s24_correction_prompt_requires_only_requested_fields(monkeypatch):
    captured = {}

    async def fake_call(_model, messages, plugins=None):
        captured["messages"] = messages
        return '{"amount": 540}'

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)
    record = {
        "id": 7, "op_date": date(2026, 7, 20), "type": "расход",
        "amount": Decimal("450"), "category": "Еда дома",
        "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
    }

    corrected = await llm.correct_operation(
        record, "исправь сумму на 540", date(2026, 7, 21)
    )

    system_msg, user_msg = captured["messages"]
    assert system_msg["role"] == "system"
    assert "вернуть сдачу" not in system_msg["content"]
    assert "булочная" not in system_msg["content"]
    assert "исправь сумму на 540" not in system_msg["content"]
    assert user_msg["role"] == "user"
    prompt = user_msg["content"]
    assert "Меняй ТОЛЬКО те поля" in prompt
    assert "Заметка этой операции (только контекст, не изменять)" in prompt
    assert "вернуть сдачу" in prompt
    assert "булочная" in prompt
    assert "Еда дома" in prompt
    assert "исправь сумму на 540" in prompt
    assert corrected["amount"] == Decimal("540")
    assert corrected["category"] == "Еда дома"
    assert corrected["comment"] == "булочная"
    assert corrected["note"] == "вернуть сдачу"


async def test_s24_llm_rejects_future_date_correction(monkeypatch):
    async def fake_call(*_args, **_kwargs):
        return '{"amount": 540, "type": "расход", "date": "2099-01-01"}'

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)
    record = {
        "op_date": date(2026, 7, 20), "type": "расход",
        "amount": Decimal("450"), "category": "Еда дома",
        "comment": "булочная", "account": "нал",
        "transfer_direction": None, "note": "вернуть сдачу",
    }

    corrected = await llm.correct_operation(
        record, "исправь дату на 2099-01-01", date(2026, 7, 21)
    )

    assert corrected["amount"] is None
    assert corrected["date"] == date(2026, 7, 21)


async def test_picker_claims_request_before_first_database_read(sqlite_database, monkeypatch):
    for index in range(2):
        await _create_operation(
            {"op_date": "2026-07-20", "type": "расход", "amount": 450},
            tg_message_id=500 + index,
        )
    request = FakeMessage("исправь сумму на 540")
    await edit.offer_correction_targets(request)
    picker = FakeMessage(message_id=request.reply_results[0].message_id)
    buttons = _buttons(request.reply_markups[0])
    _install_model_output(monkeypatch, {"amount": 540})
    await asyncio.gather(*(
        edit.on_pick_correction_target(FakeCallback(button.callback_data, picker))
        for button in buttons
    ))
    assert sorted(row["amount"] for row in await queries.list_operations()) == [450, 540]


@pytest.mark.parametrize("deleted", [False, True])
async def test_pending_correction_does_not_overwrite_concurrent_changes(
    sqlite_database, monkeypatch, deleted
):
    op_id = await _create_operation({"op_date": "2026-07-20", "type": "расход", "amount": 450})

    async def delayed(record, *args, **kwargs):
        if deleted:
            await queries.soft_delete_operation(op_id)
        else:
            await queries.patch_operation(op_id, {"comment": "Новый текст"})
        return dict(record, amount=Decimal("540"), date=record["op_date"])

    monkeypatch.setattr(llm, "correct_operation", delayed)
    message = FakeMessage("исправь сумму на 540", reply_to_message=_reply_target())
    await edit.on_correction(message)
    row = await queries.get_operation(op_id, include_deleted=True)
    assert row["amount"] == 450
    assert row["tg_message_id"] == 500
    assert "Исправил" not in message.replies[0]
    if not deleted:
        assert row["comment"] == "Новый текст"


async def test_manual_input_takes_priority_over_picker(sqlite_database, monkeypatch):
    async def manual_step(message):
        await message.answer("manual")
        return True

    monkeypatch.setattr(capture.manual, "handle_text", manual_step)
    message = FakeMessage("исправь сумму на 540")
    await capture.on_text(message)
    assert message.answered == [("manual", {})]
    assert not message.replies


@pytest.mark.parametrize("prefix", [
    "✅ Записал: расход 450₽", "✏️ Исправил: расход 450₽",
    "✅ Вернул: расход 450₽", "⚠️ Расход записан, но кредит не удалось обновить.",
    "⚠️ Перевод записан, но личный долг не удалось обновить.",
])
async def test_stale_confirmation_never_reaches_new_capture(sqlite_database, monkeypatch, prefix):
    op_id = await _create_operation(
        {"op_date": "2026-07-20", "type": "расход", "amount": 450},
        tg_message_id=501,
    )
    old = _reply_target(500)
    old.text = prefix
    message = FakeMessage("450", reply_to_message=old)

    async def forbid_capture(message):
        pytest.fail("stale reply reached new capture")

    monkeypatch.setattr(capture, "on_text", forbid_capture)
    await edit.on_correction(message)
    assert len(_buttons(message.reply_markups[0])) == 1
    assert (await queries.get_operation(op_id))["tg_message_id"] == 501
    assert len(await queries.list_operations()) == 1


@pytest.mark.parametrize("target", [500, 499])
async def test_manual_reply_precedes_current_and_stale_confirmations(
    sqlite_database, monkeypatch, target
):
    from aiogram.types import Message
    from finance_bot.handlers import manual

    op_id = await _create_operation({"op_date": "2026-07-20", "type": "расход", "amount": 450})
    await queries.save_manual_capture_session(1, manual.AMOUNT_STEP, {})
    base = {"chat": {"id": 1, "type": "private"}, "date": 1750000000}
    message = Message.model_validate({
        **base, "message_id": 600, "text": "540",
        "from": {"id": 1, "is_bot": False, "first_name": "Test"},
        "reply_to_message": {
            **base, "message_id": target, "text": "✅ Записал: расход 450₽",
            "from": {"id": 2, "is_bot": True, "first_name": "Bot"},
        },
    })

    async def answer(*args, **kwargs):
        return SimpleNamespace(message_id=601)

    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(Message, "reply", answer)
    _install_model_output(monkeypatch, {"amount": 540})
    await edit.router.propagate_event("message", message)
    session = await queries.get_manual_capture_session(1)
    assert Decimal(session["draft"]["amount"]) == 540
    assert (await queries.get_operation(op_id))["amount"] == 450
    assert not edit._pending_targets
