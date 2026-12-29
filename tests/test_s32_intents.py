"""S32: долговые намерения и правки в текстовом захвате TMA."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_bot.database import queries
from finance_bot.handlers import edit
from finance_bot.services import budget as budget_service
from finance_bot.services import capture_intents, llm
from finance_bot.services.capture_intents import dispatch_text_intent

TODAY = date(2026, 12, 29)


class FakeBot:
    """Ловит случайную отправку в Telegram: сервис должен вернуть текст."""

    def __init__(self) -> None:
        self.sent: list[tuple] = []

    async def send_message(self, *args, **kwargs):
        self.sent.append((args, kwargs))
        raise AssertionError("сервис не должен отправлять сообщения напрямую")


def _intent(**overrides) -> dict:
    intent = {
        "intent": "debt_payment",
        "amount": Decimal("1250.50"),
        "creditor": None,
        "person": None,
        "direction": None,
        "date": TODAY,
        "due_date": None,
        "comment": None,
        "needs_review": False,
    }
    intent.update(overrides)
    return intent


def _extract_returning(intent: dict):
    async def fake_extract(_text, _today):
        return dict(intent)

    return fake_extract


@pytest.fixture
def budget_calls(monkeypatch):
    calls: list = []

    async def notify(bot, op_date):
        calls.append((bot, op_date))

    monkeypatch.setattr(budget_service, "notify_after_new_expense", notify)
    return calls


def test_explicit_correction_is_shared_with_bot_handler():
    assert edit.is_explicit_correction("исправь сумму на 540") is True
    assert capture_intents.is_explicit_correction("исправь сумму на 540") is True
    assert edit.is_explicit_correction("такси 540") is False


async def test_ordinary_text_and_card_tag_skip_debt_classifier(
    sqlite_database, monkeypatch
):
    async def fail_extract(*_args, **_kwargs):
        raise AssertionError("классификатор долгов не должен вызываться")

    monkeypatch.setattr(llm, "extract_debt_intent", fail_extract)
    assert await dispatch_text_intent(
        "кофе 350", key="ordinary-1", bot=FakeBot(), today=TODAY
    ) is None
    # «Погашение» похоже на долг, но тег кредитки имеет приоритет.
    assert await dispatch_text_intent(
        "Погашение 2000 #кредитка_альфа",
        key="card-1",
        bot=FakeBot(),
        today=TODAY,
    ) is None
    assert await queries.list_operations() == []


async def test_explicit_correction_returns_guidance_without_writing(
    sqlite_database, monkeypatch
):
    async def fail_extract(*_args, **_kwargs):
        raise AssertionError("правка не должна уходить в долговой классификатор")

    monkeypatch.setattr(llm, "extract_debt_intent", fail_extract)
    bot = FakeBot()
    result = await dispatch_text_intent(
        "исправь сумму долга на 540",
        key="fix-1",
        bot=bot,
        today=TODAY,
    )
    assert result is not None
    assert result["status"] == "correction"
    assert result["saved"] is False
    assert "История" in result["message"]
    assert "выбери" in result["message"].casefold()
    assert "не записал" in result["message"]
    assert await queries.list_operations() == []
    assert await queries.list_personal_debts() == []
    assert bot.sent == []


async def test_credit_payment_exact_saves_estimates_and_replays(
    sqlite_database, monkeypatch, budget_calls
):
    debt = await queries.insert_debt(
        creditor="Сбер",
        principal=Decimal("120000"),
        rate=Decimal("12"),
        min_payment=Decimal("10000"),
        priority=1,
        due_date=None,
    )
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            creditor="Сбер", amount=Decimal("10000"),
        )),
    )
    bot = FakeBot()
    result = await dispatch_text_intent(
        "вчера платёж по кредиту Сбер 10000",
        key="credit-exact-1",
        bot=bot,
        today=TODAY,
    )
    assert result["status"] == "saved"
    assert result["saved"] is True
    assert "Записал: расход 10 000,00₽" in result["message"]
    assert "111 200,00₽" in result["message"]
    assert bot.sent == []
    assert budget_calls == [(bot, TODAY - timedelta(days=1))]

    operations = await queries.list_operations()
    assert len(operations) == 1
    operation = operations[0]
    assert operation["op_date"] == TODAY - timedelta(days=1)
    assert operation["type"] == "расход"
    assert operation["amount"] == Decimal("10000.00")
    assert operation["category"] == "Финансовые обязательства"
    assert operation["comment"] == "Платёж по кредиту Сбер"
    assert operation["needs_review"] is True
    assert operation["source"] == capture_intents.DEBT_SOURCE

    history = await queries.debt_payment_history(debt["id"])
    assert len(history) == 1
    assert history[0]["principal_amount"] == Decimal("8800.00")
    updated = await queries.get_debt(debt["id"])
    assert updated["balance"] == Decimal("111200.00")

    retry = await dispatch_text_intent(
        "вчера платёж по кредиту Сбер 10000",
        key="credit-exact-1",
        bot=bot,
        today=TODAY,
    )
    assert retry["status"] == "saved"
    assert retry["saved"] is False
    assert "уже записана" in retry["message"]
    assert len(await queries.list_operations()) == 1
    assert len(await queries.debt_payment_history(debt["id"])) == 1
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("111200.00")
    assert budget_calls == [(bot, TODAY - timedelta(days=1))]


async def test_credit_payment_card_and_invalid_amount_do_not_write(
    sqlite_database, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Озон",
        principal=Decimal("5000"),
        rate=None,
        min_payment=None,
        priority=1,
        due_date=None,
        kind="credit_card",
        card_tag="ozon",
    )
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(creditor="Озон")),
    )
    result = await dispatch_text_intent(
        "платёж по кредиту Озон 1250.50",
        key="credit-card-1",
        bot=FakeBot(),
        today=TODAY,
    )
    assert result["status"] == "error"
    assert result["saved"] is False
    assert "кредитная карта" in result["message"]
    assert "#кредитка_тег" in result["message"]
    assert await queries.list_operations() == []
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("5000.00")

    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(creditor="Сбер", amount=None)),
    )
    missing = await dispatch_text_intent(
        "платёж по кредиту 1250.50",
        key="credit-card-2",
        bot=FakeBot(),
        today=TODAY,
    )
    assert missing["status"] == "error"
    assert missing["saved"] is False
    assert "Не нашёл сумму" in missing["message"]
    assert await queries.list_operations() == []


async def test_ambiguous_credit_and_personal_repay_go_to_debts_without_writes(
    sqlite_database, monkeypatch
):
    await queries.insert_debt(
        creditor="Альфа Банк",
        principal=Decimal("100000"),
        rate=None,
        min_payment=None,
        priority=1,
        due_date=None,
    )
    await queries.insert_debt(
        creditor="Альфа-Кредит",
        principal=Decimal("50000"),
        rate=None,
        min_payment=None,
        priority=2,
        due_date=None,
    )
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(creditor="Альфа")),
    )
    credit = await dispatch_text_intent(
        "платёж по кредиту Альфа 1250.50",
        key="ambiguous-credit",
        bot=FakeBot(),
        today=TODAY,
    )
    assert credit["status"] == "error"
    assert credit["saved"] is False
    assert "Долги" in credit["message"]
    assert "ничего не записал" in credit["message"]
    assert await queries.list_operations() == []
    debts = await queries.list_debts("active")
    assert {row["balance"] for row in debts} == {
        Decimal("100000.00"), Decimal("50000.00"),
    }

    for index, (person, direction) in enumerate((
        ("Вася", "owed_to_me"),
        ("Валера", "owed_to_me"),
    )):
        await queries.insert_personal_debt(
            person=person,
            direction=direction,
            principal=Decimal("5000"),
            opened_at=TODAY,
            due_date=None,
            comment=f"Личный долг: {person}",
            operation_id=None,
            cash_effect="movement",
            source="бот-долг",
            idempotency_key=f"seed-personal-{index}",
        )
    operations_before = await queries.list_operations()
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_repay",
            person="Ва",
            direction="owed_to_me",
            amount=Decimal("1250.50"),
        )),
    )
    personal = await dispatch_text_intent(
        "Вася вернул долг 1250.50",
        key="ambiguous-personal",
        bot=FakeBot(),
        today=TODAY,
    )
    assert personal["status"] == "error"
    assert personal["saved"] is False
    assert "Долги" in personal["message"]
    assert "ничего не записал" in personal["message"]
    assert await queries.list_operations() == operations_before
    assert {
        row["balance"] for row in await queries.list_personal_debts("open")
    } == {Decimal("5000.00")}


async def test_credit_payment_without_active_credit_reports_error(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(creditor="Сбер")),
    )
    result = await dispatch_text_intent(
        "платёж по кредиту Сбер 1250.50",
        key="no-credit",
        bot=FakeBot(),
        today=TODAY,
    )
    assert result["status"] == "error"
    assert result["saved"] is False
    assert "Не нашёл активный кредит" in result["message"]
    assert await queries.list_operations() == []


async def test_personal_new_and_repay_match_bot_flow_and_idempotency(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_new",
            amount=Decimal("5000"),
            person="Вася",
            direction="owed_to_me",
        )),
    )
    created = await dispatch_text_intent(
        "дал Васе 5000",
        key="personal-new-1",
        bot=FakeBot(),
        today=TODAY,
    )
    assert created["status"] == "saved"
    assert created["saved"] is True
    assert created["message"] == (
        "✅ Записал личный долг: Вася · мне должны · 5 000,00₽"
    )
    debts = await queries.list_personal_debts("open")
    assert len(debts) == 1
    debt = debts[0]
    assert debt["balance"] == Decimal("5000.00")
    history = await queries.personal_debt_history(debt["id"])
    assert len(history) == 1
    advance = await queries.get_operation(history[0]["operation_id"])
    assert advance["type"] == "перевод"
    assert advance["transfer_direction"] == "out"
    assert advance["comment"] == "Личный долг: Вася"
    assert advance["source"] == capture_intents.DEBT_SOURCE

    repeated = await dispatch_text_intent(
        "дал Васе 5000",
        key="personal-new-1",
        bot=FakeBot(),
        today=TODAY,
    )
    assert repeated["status"] == "saved"
    assert len(await queries.list_personal_debts("open")) == 1
    assert len(await queries.list_operations()) == 1
    assert len(await queries.personal_debt_history(debt["id"])) == 1

    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_repay",
            amount=Decimal("1500"),
            person="Вася",
            direction="owed_to_me",
        )),
    )
    repaid = await dispatch_text_intent(
        "Вася вернул 1500",
        key="personal-repay-1",
        bot=FakeBot(),
        today=TODAY,
    )
    assert repaid["status"] == "saved"
    assert repaid["saved"] is True
    assert repaid["message"] == (
        "✅ Записал возврат: 1 500,00₽\n"
        "Вася: осталось 3 500,00₽"
    )
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "3500.00"
    )
    history = await queries.personal_debt_history(debt["id"])
    assert len(history) == 2
    payment = next(item for item in history if item["kind"] == "payment")
    payment_op = await queries.get_operation(payment["operation_id"])
    assert payment_op["type"] == "перевод"
    assert payment_op["transfer_direction"] == "in"
    assert payment_op["comment"] == "Возврат долга: Вася"
    assert len(await queries.list_operations()) == 2

    retry = await dispatch_text_intent(
        "Вася вернул 1500",
        key="personal-repay-1",
        bot=FakeBot(),
        today=TODAY,
    )
    assert retry["status"] == "saved"
    assert retry["saved"] is False
    assert "уже записана" in retry["message"]
    assert len(await queries.list_operations()) == 2
    assert len(await queries.personal_debt_history(debt["id"])) == 2
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "3500.00"
    )


async def test_personal_new_invalid_and_repay_errors_write_nothing(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_new",
            amount=Decimal("500"),
            person=None,
            direction="owed_to_me",
        )),
    )
    invalid = await dispatch_text_intent(
        "дал в долг 500",
        key="personal-invalid",
        bot=FakeBot(),
        today=TODAY,
    )
    assert invalid["status"] == "error"
    assert invalid["saved"] is False
    assert "Не разобрал личный долг" in invalid["message"]
    assert await queries.list_operations() == []
    assert await queries.list_personal_debts() == []

    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_repay",
            amount=Decimal("500"),
            person="Вася",
            direction="owed_to_me",
        )),
    )
    missing = await dispatch_text_intent(
        "Вася вернул 500",
        key="personal-missing",
        bot=FakeBot(),
        today=TODAY,
    )
    assert missing["status"] == "error"
    assert "Не нашёл открытый личный долг" in missing["message"]
    assert await queries.list_operations() == []

    debt = await queries.insert_personal_debt(
        person="Вася",
        direction="owed_to_me",
        principal=Decimal("1000"),
        opened_at=TODAY,
        due_date=None,
        comment="Личный долг: Вася",
        operation_id=None,
        cash_effect="movement",
        source="бот-долг",
        idempotency_key="seed-small",
    )
    operations_before = await queries.list_operations()
    monkeypatch.setattr(
        llm,
        "extract_debt_intent",
        _extract_returning(_intent(
            intent="personal_debt_repay",
            amount=Decimal("5000"),
            person="Вася",
            direction="owed_to_me",
        )),
    )
    too_much = await dispatch_text_intent(
        "Вася вернул 5000",
        key="personal-too-much",
        bot=FakeBot(),
        today=TODAY,
    )
    assert too_much["status"] == "error"
    assert too_much["saved"] is False
    assert "Возврат 5 000,00₽ не записан" in too_much["message"]
    assert await queries.list_operations() == operations_before
    assert (await queries.get_personal_debt(debt["id"]))["balance"] == Decimal(
        "1000.00"
    )
    assert len(await queries.personal_debt_history(debt["id"])) == 1
