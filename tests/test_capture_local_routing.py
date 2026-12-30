"""Маршрутизация текста: локальный парсер, ИИ и специальные сценарии."""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from finance_bot.core import local_batch
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.handlers import capture, edit
from finance_bot.services import capture_intake


class FakeMessage:
    def __init__(self, text: str | None = None, *, message_id: int = 1):
        self.text = text
        self.caption = None
        self.chat = SimpleNamespace(id=1)
        self.message_id = message_id
        self.replies: list[str] = []
        self.answers: list[str] = []
        self.edit_markups: list = []

    async def reply(self, text, **kwargs):
        self.replies.append(text)
        return SimpleNamespace(message_id=900 + len(self.replies))

    async def answer(self, text, **_kwargs):
        self.answers.append(text)
        return SimpleNamespace(message_id=950 + len(self.answers))

    async def edit_text(self, text, **_kwargs):
        return None


async def _noop(*_args, **_kwargs):
    return None


def _operation(amount: str, today: date, **overrides) -> dict:
    parsed = {
        "intent": "operation",
        "date": today,
        "type": "расход",
        "amount": Decimal(amount),
        "category": "Прочее",
        "comment": None,
        "account": None,
        "transfer_direction": None,
        "card_tag": None,
        "card_effect": None,
        "needs_review": False,
    }
    parsed.update(overrides)
    return parsed


def _patch_telegram_common(monkeypatch):
    async def no_manual(_message):
        return False

    monkeypatch.setattr(capture.manual, "handle_text", no_manual)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", _noop)


def test_local_batch_splits_only_semicolon_or_newline_and_requires_all(monkeypatch):
    today = date(2026, 12, 30)
    calls: list[str] = []

    def fake_parse(text: str, day: date):
        calls.append(text)
        if "плохо" in text:
            return None
        return _operation("1", day, comment=text)

    monkeypatch.setattr(local_batch, "parse_local_operation", fake_parse)

    items = local_batch.parse_local_batch("обед 100; такси 200\nметро 50", today)
    assert [item["comment"] for item in items] == ["обед 100", "такси 200", "метро 50"]
    assert calls == ["обед 100", "такси 200", "метро 50"]

    calls.clear()
    assert local_batch.parse_local_batch("обед 100, такси 200", today) == [
        _operation("1", today, comment="обед 100, такси 200")
    ]
    assert calls == ["обед 100, такси 200"]

    calls.clear()
    assert local_batch.parse_local_batch("обед 100; плохо 200", today) is None
    assert calls == ["обед 100", "плохо 200"]


def test_local_single_never_returns_subscription_intent(monkeypatch):
    today = date(2026, 12, 30)
    monkeypatch.setattr(
        local_batch,
        "parse_local_operation",
        lambda _text, _today: {
            "intent": "subscription",
            "amount": Decimal("899"),
            "title": "Сервис",
        },
    )
    assert local_batch.parse_local_single("Netflix 899", today) is None


def test_loan_never_becomes_a_local_expense():
    today = effective_today()
    for word in ("заем", "заём", "займ"):
        assert local_batch.parse_local_single(f"600 {word}", today) is None
        assert local_batch.parse_local_batch(f"обед 250; 600 {word}", today) is None


def test_subscription_guard_keeps_explicit_expense_label():
    for verb in ("купил", "купила", "потратил", "потратила"):
        parsed = local_batch.parse_local_single(f"{verb} 600 подписку", effective_today())
        assert parsed["category"] == "Подписки"
        assert parsed["type"] == "расход"
    assert local_batch.allows_local_parse("расход 600 подписки") is True
    assert local_batch.allows_local_parse("подписка 899") is False
    assert local_batch.allows_local_parse("Netflix 899 в месяц") is False


async def test_telegram_local_operation_bypasses_unavailable_ai(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("локальная операция не должна звать ИИ")

    monkeypatch.setattr(capture.llm, "extract_from_text", forbidden)
    message = FakeMessage("такси 450")

    await capture.on_text(message)

    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("450.00")
    assert rows[0]["type"] == "расход"
    assert rows[0]["source"] == "бот-текст"
    assert "Записал" in message.replies[-1]


async def test_telegram_explicit_subscription_category_is_local_expense(
    sqlite_database, monkeypatch
):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    message = FakeMessage("расход 600 подписки")

    await capture.on_text(message)

    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("600.00")
    assert rows[0]["type"] == "расход"
    assert rows[0]["category"] == "Подписки"
    assert not await queries.list_subscriptions()


async def test_telegram_local_operation_skips_available_ai(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    calls: list[str] = []

    async def extract(text, _today):
        calls.append(text)
        return _operation("999", effective_today())

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    message = FakeMessage("обед 250")

    await capture.on_text(message)

    assert calls == []
    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("250.00")
    assert rows[0]["source"] == "бот-текст"


async def test_telegram_all_local_batch_saves_without_ai(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("локальный список не должен звать ИИ")

    monkeypatch.setattr(capture.llm, "extract_many_from_text", forbidden)
    message = FakeMessage("обед 250; такси 450")

    await capture.on_text(message)

    rows = await queries.list_operations()
    assert sorted(row["amount"] for row in rows) == [Decimal("250.00"), Decimal("450.00")]
    assert {row["source"] for row in rows} == {"бот-список"}
    assert "Сохранил 2 операции." in message.replies[-1]


async def test_telegram_batch_with_unparsed_row_falls_back_to_whole_text_ai(
    sqlite_database, monkeypatch
):
    _patch_telegram_common(monkeypatch)
    today = effective_today()
    text = "кофе 250; подписка Netflix 899"
    calls: list[str] = []

    async def extract_many(original, _today):
        calls.append(original)
        return [
            _operation("250", today, category="Еда вне дома"),
            _operation("899", today, category="Подписки"),
        ]

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_many_from_text", extract_many)
    message = FakeMessage(text)

    await capture.on_text(message)

    assert calls == [text]
    rows = await queries.list_operations()
    assert len(rows) == 2
    assert "Сохранил 2 операции." in message.replies[-1]


async def test_telegram_batch_fallback_reports_unavailable_when_ai_off(
    sqlite_database, monkeypatch
):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    message = FakeMessage("кофе 250; подписка Netflix 899")

    await capture.on_text(message)

    assert "ИИ-захват не настроен" in message.replies[-1]
    assert not await queries.list_operations()


async def test_telegram_list_mode_uses_local_parse_for_single_row(
    sqlite_database, monkeypatch
):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    command = FakeMessage("/list")
    await capture.cmd_many_shot(command)
    assert "текстом" in command.answers[-1]
    message = FakeMessage("обед 250")

    try:
        await capture.on_text(message)
    finally:
        capture.clear_list_mode()

    assert capture._awaiting_many_shot is False
    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["source"] == "бот-список"
    assert "Сохранил 1 операцию." in message.replies[-1]


async def test_telegram_correction_stays_on_correction_path(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    calls: list[str] = []

    async def offer(message):
        calls.append(message.text)

    monkeypatch.setattr(edit, "offer_correction_targets", offer)
    message = FakeMessage("исправь сумму на 540")

    await capture.on_text(message)

    assert calls == ["исправь сумму на 540"]
    assert not await queries.list_operations()


async def test_telegram_debt_text_is_not_local_expense(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    calls: list[str] = []

    async def debt(message, _today):
        calls.append(message.text)
        return False

    monkeypatch.setattr(capture.debts, "try_handle_debt_message", debt)
    message = FakeMessage("дал Васе 5000")

    await capture.on_text(message)

    assert calls == ["дал Васе 5000"]
    assert "ИИ-захват не настроен" in message.replies[-1]
    assert not await queries.list_operations()


async def test_telegram_card_command_stays_on_card_path_without_ai(
    sqlite_database, monkeypatch
):
    _patch_telegram_common(monkeypatch)
    monkeypatch.setattr(capture.llm, "is_available", lambda: False)
    card = await queries.insert_debt(
        creditor="Синтетика", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="synthetic",
    )
    message = FakeMessage("Покупки и техника 300 #кредитка_synthetic")

    await capture.on_text(message)

    assert "Покупка 300" in message.replies[-1]
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1300.00")
    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("300.00")


async def test_telegram_subscription_stays_on_ai_path(sqlite_database, monkeypatch):
    _patch_telegram_common(monkeypatch)
    today = effective_today()
    calls: list[str] = []

    async def extract(text, _today):
        calls.append(text)
        return {
            "intent": "subscription",
            "title": "Синтетика",
            "amount": Decimal("899"),
            "period": "monthly",
            "next_charge": today + timedelta(days=5),
            "category": "Подписки",
            "comment": None,
            "needs_review": False,
            "subscription_defaults": False,
        }

    monkeypatch.setattr(capture.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture.llm, "extract_from_text", extract)
    message = FakeMessage("подписка 899")

    await capture.on_text(message)

    assert calls == ["подписка 899"]
    assert len(await queries.list_subscriptions()) == 1
    assert not await queries.list_operations()


async def test_tma_local_text_bypasses_ai_and_keeps_duplicate_semantics(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: False)

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("локальная операция не должна звать ИИ")

    monkeypatch.setattr(capture_intake.llm, "extract_from_text", forbidden)
    first = await capture_intake.capture_text("такси 450", key="local-1")
    second = await capture_intake.capture_text("такси 450", key="local-2")

    assert first["status"] == "saved" and first["saved"] is True
    assert first["duplicate"] is False
    assert second["status"] == "saved"
    assert second["duplicate"] is True
    assert "дубль" in second["message"]
    rows = await queries.list_operations()
    assert len(rows) == 2
    assert {row["amount"] for row in rows} == {Decimal("450.00")}
    assert {row["source"] for row in rows} == {capture_intake.TMA_SOURCE}


async def test_tma_local_text_does_not_call_available_ai(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    calls: list[str] = []

    async def extract(text, _today):
        calls.append(text)
        return _operation("999", effective_today())

    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture_intake.llm, "extract_from_text", extract)
    result = await capture_intake.capture_text("обед 250", key="local-ai-up")

    assert calls == []
    assert result["status"] == "saved"
    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("250.00")


async def test_tma_local_text_keeps_idempotency_key(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: False)
    actions = {"count": 0}

    async def action():
        actions["count"] += 1
        return 200, await capture_intake.capture_text(
            "обед 250", key="local-idem-1"
        )

    status1, payload1 = await capture_intake.run_idempotent(
        "capture:text", "local-idem-1", {"text": "обед 250"}, action
    )
    status2, payload2 = await capture_intake.run_idempotent(
        "capture:text", "local-idem-1", {"text": "обед 250"}, action
    )

    assert status1 == status2 == 200
    assert payload1 == payload2
    assert actions["count"] == 1
    assert len(await queries.list_operations()) == 1


async def test_tma_all_local_batch_saves_without_ai(sqlite_database, monkeypatch):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: False)

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("локальный список не должен звать ИИ")

    monkeypatch.setattr(capture_intake.llm, "extract_many_from_text", forbidden)
    result = await capture_intake.capture_text(
        "обед 250; такси 450", key="local-batch"
    )

    assert result["status"] == "saved"
    assert result["saved"] == 2
    rows = await queries.list_operations()
    assert sorted(row["amount"] for row in rows) == [Decimal("250.00"), Decimal("450.00")]
    assert {row["source"] for row in rows} == {capture_intake.TMA_LIST_SOURCE}
    assert "Сохранил 2 операции." in result["message"]


async def test_tma_batch_with_unparsed_row_falls_back_to_whole_text_ai(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    today = effective_today()
    text = "кофе 250; подписка Netflix 899"
    calls: list[str] = []

    async def extract_many(original, _today):
        calls.append(original)
        return [
            _operation("250", today, category="Еда вне дома"),
            _operation("899", today, category="Подписки"),
        ]

    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture_intake.llm, "extract_many_from_text", extract_many)
    result = await capture_intake.capture_text(text, key="local-batch-fallback")

    assert calls == [text]
    assert result["status"] == "saved"
    assert result["saved"] == 2
    assert len(await queries.list_operations()) == 2


async def test_tma_batch_fallback_reports_unavailable_when_ai_off(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: False)
    result = await capture_intake.capture_text(
        "кофе 250; подписка Netflix 899", key="local-batch-down"
    )

    assert result["status"] == "llm_unavailable"
    assert not await queries.list_operations()


async def test_tma_correction_debt_and_card_stay_special(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(capture_intake.budget_service, "notify_after_new_expense", _noop)
    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: False)

    correction = await capture_intake.capture_text(
        "исправь сумму на 540", key="local-corr"
    )
    assert correction["status"] == "correction"
    assert not await queries.list_operations()

    debt = await capture_intake.capture_text("дал Васе 5000", key="local-debt")
    assert debt["status"] == "llm_unavailable"
    assert not await queries.list_operations()

    card = await queries.insert_debt(
        creditor="Синтетика", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="synthetic",
    )
    card_result = await capture_intake.capture_text(
        "Покупки и техника 300 #кредитка_synthetic", key="local-card"
    )
    assert card_result["status"] == "saved"
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1300.00")
    assert len(await queries.list_operations()) == 1


async def test_tma_subscription_stays_on_ai_path(sqlite_database, monkeypatch):
    today = effective_today()
    calls: list[str] = []

    async def extract(text, _today):
        calls.append(text)
        return {
            "intent": "subscription",
            "title": "Синтетика",
            "amount": Decimal("899"),
            "period": "monthly",
            "next_charge": today + timedelta(days=5),
            "category": "Подписки",
            "comment": None,
            "needs_review": False,
            "subscription_defaults": False,
        }

    monkeypatch.setattr(capture_intake.llm, "is_available", lambda: True)
    monkeypatch.setattr(capture_intake.llm, "extract_from_text", extract)
    result = await capture_intake.capture_text("подписка 899", key="local-sub")

    assert calls == ["подписка 899"]
    assert result["status"] == "saved"
    assert len(await queries.list_subscriptions()) == 1
    assert not await queries.list_operations()
