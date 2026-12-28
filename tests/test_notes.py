from types import SimpleNamespace

from finance_bot.handlers import edit, notes


def _fake_operation(monkeypatch, op: dict) -> dict:
    """Операция с изменяемым tg_message_id — как строка в БД."""

    async def get_by_tg_message_id(message_id):
        return op if op["tg_message_id"] == message_id else None

    async def set_tg_message_id(op_id, message_id):
        assert op_id == op["id"]
        op["tg_message_id"] = message_id

    monkeypatch.setattr(
        notes.queries, "get_by_tg_message_id", get_by_tg_message_id
    )
    monkeypatch.setattr(notes.queries, "set_tg_message_id", set_tg_message_id)
    return op


def _note_message(note: str, reply_message_id: int):
    replied = SimpleNamespace(
        message_id=reply_message_id,
        from_user=SimpleNamespace(is_bot=True),
        text="подтверждение",
        caption=None,
    )

    async def reply(_body, **_kwargs):
        return SimpleNamespace(message_id=900)

    message = SimpleNamespace(
        reply_to_message=replied,
        text=f"/note {note}",
        reply=reply,
    )
    return message, SimpleNamespace(args=note)


async def test_note_does_not_move_operation_reply_target(monkeypatch):
    op = {
        "id": 7,
        "tg_message_id": 500,
        "type": "расход",
        "amount": 450,
        "note": None,
    }
    _fake_operation(monkeypatch, op)
    patched = {}

    async def patch_operation(op_id, fields):
        patched["op_id"] = op_id
        patched["fields"] = fields

    monkeypatch.setattr(notes.queries, "patch_operation", patch_operation)

    message, command = _note_message("вернуть сдачу", 500)
    await notes.cmd_note(message, command)

    assert patched == {"op_id": 7, "fields": {"note": "вернуть сдачу"}}
    # Цель reply-правок осталась на исходном подтверждении операции.
    assert op["tg_message_id"] == 500


async def test_reply_after_note_corrects_the_same_operation(monkeypatch):
    op = {
        "id": 7,
        "tg_message_id": 500,
        "type": "расход",
        "amount": 450,
        "note": None,
    }
    _fake_operation(monkeypatch, op)

    async def patch_operation(op_id, fields):
        op["note"] = fields["note"]

    monkeypatch.setattr(notes.queries, "patch_operation", patch_operation)

    message, command = _note_message("вернуть сдачу", 500)
    await notes.cmd_note(message, command)

    seen = {}

    async def correct_operation(record, text, today, context=None):
        seen["record"] = record
        seen["text"] = text
        return {
            "amount": 540,
            "type": "расход",
            "category": "Продукты",
            "comment": None,
            "account": None,
            "date": today,
            "transfer_direction": None,
        }

    async def update(_op_id, _payload, *, expected):
        return None

    async def on_text(_message):
        raise AssertionError("reply после /note ушёл в новую запись")

    async def reply(_body, **_kwargs):
        return SimpleNamespace(message_id=901)

    monkeypatch.setattr(edit.llm, "correct_operation", correct_operation)
    monkeypatch.setattr(edit.queries, "update_operation", update)
    monkeypatch.setattr(edit.capture, "on_text", on_text)

    correction = SimpleNamespace(
        from_user=None,
        reply_to_message=SimpleNamespace(
            message_id=500, text="подтверждение", caption=None
        ),
        text="это продукты 540",
        reply=reply,
    )
    await edit.on_correction(correction)

    assert seen["record"]["id"] == 7
    assert seen["text"] == "это продукты 540"
