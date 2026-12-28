from decimal import Decimal
from types import SimpleNamespace

from finance_bot.core.dates import effective_today
from finance_bot.handlers import edit
from finance_bot.services import llm


async def test_reply_to_uncertain_capture_uses_saved_pending_context(monkeypatch):
    calls = {}
    reply = SimpleNamespace(
        message_id=77,
        text="⚠️ Не разобрал уверенно — допиши вручную.",
        caption=None,
    )
    message = SimpleNamespace(
        from_user=None,
        reply_to_message=reply,
        text="1947р Расход Прочее",
        reply=lambda *_args, **_kwargs: None,
    )

    async def get_operation(_message_id):
        return None

    async def get_pending(_message_id):
        return {
            "source": "бот-текст",
            "context": "исходный текст",
            "draft": {"amount": None, "type": "расход",
                      "card_tag": "альфа", "card_effect": "purchase"},
        }

    async def correct_operation(*args, **kwargs):
        calls["correction"] = (args, kwargs)
        return {
            "amount": 1947,
            "type": "расход",
            "category": "Прочее",
            "comment": "Плати по миру",
            "card_tag": None, "card_effect": None,
        }

    async def save_and_confirm(*args, **kwargs):
        calls["save"] = (args, kwargs)

    async def delete_pending(_message_id):
        calls["deleted"] = True

    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.queries, "get_pending_capture", get_pending)
    monkeypatch.setattr(edit.queries, "delete_pending_capture", delete_pending)
    monkeypatch.setattr(edit.llm, "correct_operation", correct_operation)
    monkeypatch.setattr(edit.capture, "save_and_confirm", save_and_confirm)

    await edit.on_correction(message)

    assert calls["correction"][1]["context"] == "исходный текст"
    assert calls["save"][0][2] == "бот-текст"
    assert calls["save"][0][1]["card_effect"] is None
    assert calls["save"][0][1]["card_tag"] is None
    assert calls["deleted"] is True


def _reply_message(text: str, message_id: int = 77):
    replies = []

    async def reply(body, **kwargs):
        replies.append((body, kwargs))
        return SimpleNamespace(message_id=900)

    message = SimpleNamespace(
        from_user=None,
        reply_to_message=SimpleNamespace(
            message_id=message_id, text="подтверждение", caption=None
        ),
        text=text,
        reply=reply,
    )
    return message, replies


async def test_reply_without_operation_goes_to_capture(monkeypatch):
    seen = {}

    async def get_operation(_message_id):
        return None

    async def get_pending(_message_id):
        return None

    async def on_text(message):
        seen["text"] = message.text

    message, replies = _reply_message("такси 450")
    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.queries, "get_pending_capture", get_pending)
    monkeypatch.setattr(edit.capture, "on_text", on_text)

    await edit.on_correction(message)

    assert seen["text"] == "такси 450"
    assert replies == []


async def test_correction_llm_down_does_not_save_a_draft(monkeypatch):
    async def get_operation(_message_id):
        return {"id": 4, "type": "расход", "amount": Decimal("10")}

    async def boom(*_args, **_kwargs):
        raise llm.LLMUnavailable("таймаут")

    async def create_pending(**_kwargs):
        raise AssertionError("черновик")

    message, replies = _reply_message("это продукты")
    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.queries, "create_pending_capture", create_pending)
    monkeypatch.setattr(edit.llm, "correct_operation", boom)

    await edit.on_correction(message)

    text = replies[0][0]
    assert "не изменил" in text.casefold()
    assert "/manual" in text
    assert "подтверждение" in text
    assert "черновик" not in text.casefold()


async def test_delete_reply_adds_undo_button(monkeypatch):
    async def get_operation(_message_id):
        return {"id": 8, "type": "расход", "amount": Decimal("10")}

    async def delete(_op_id, _what=""):
        return "🗑 Удалил: расход 10₽.", True

    message, replies = _reply_message("удали")
    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.capture, "delete_operation_from_bot", delete)

    await edit.on_correction(message)

    buttons = [
        button
        for row in replies[0][1]["reply_markup"].inline_keyboard
        for button in row
    ]
    assert buttons[0].text == "Вернуть"
    assert buttons[0].callback_data == "undo:8"


async def test_failed_delete_reply_has_no_undo_button(monkeypatch):
    async def get_operation(_message_id):
        return {"id": 8, "type": "расход", "amount": Decimal("10")}

    async def delete(_op_id, _what=""):
        return "⚠️ Не удалил операцию: связан", False

    message, replies = _reply_message("удалить")
    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.capture, "delete_operation_from_bot", delete)

    await edit.on_correction(message)

    assert replies[0][1]["reply_markup"] is None


async def test_correction_confirmation_keeps_kopecks(monkeypatch):
    async def get_operation(_message_id):
        return {"id": 8, "type": "расход", "amount": Decimal("10")}

    async def correct(*_args, **_kwargs):
        return {
            "amount": Decimal("1250.50"),
            "type": "расход",
            "category": "Еда дома",
            "comment": None,
            "account": None,
            "date": effective_today(),
            "transfer_direction": None,
        }

    async def update(_op_id, _payload, *, expected):
        return None

    async def set_message(_op_id, _message_id):
        return None

    message, replies = _reply_message("это еда 1250,50")
    monkeypatch.setattr(edit.queries, "get_by_tg_message_id", get_operation)
    monkeypatch.setattr(edit.queries, "update_operation", update)
    monkeypatch.setattr(edit.queries, "set_tg_message_id", set_message)
    monkeypatch.setattr(edit.llm, "correct_operation", correct)

    await edit.on_correction(message)

    assert "1 250,50₽" in replies[0][0]
    assert "1 251" not in replies[0][0]
