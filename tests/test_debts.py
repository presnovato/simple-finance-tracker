from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from finance_bot.api.schemas._common import ValidationError
from finance_bot.api.schemas.debts import debt_adjust
from finance_bot.core.debts import (
    debt_payoff_curve,
    debt_curve,
    forecast_closure_date,
    match_records,
    may_contain_debt_intent,
    parse_debt_intent_response,
    progress_percent,
    repaid_principal,
)
from finance_bot.handlers import debts as debts_handler
from finance_bot.services import budget as budget_service
from finance_bot.services import llm

TODAY = date(2026, 7, 21)


def test_classifier_gate_leaves_regular_capture_alone():
    assert may_contain_debt_intent("кофе 350") is False
    assert may_contain_debt_intent("платёж по кредиту Сбер 15000") is True
    assert may_contain_debt_intent("дал Васе 5000") is True
    assert may_contain_debt_intent("Вася вернул долг") is True


def test_parse_credit_payment_intent():
    parsed = parse_debt_intent_response(
        """```json
        {"intent":"debt_payment","amount":"15000,00","creditor":"Сбер",
         "date":"2026-07-20","comment":"Платёж по кредиту"}
        ```""",
        TODAY,
    )
    assert parsed["intent"] == "debt_payment"
    assert parsed["amount"] == Decimal("15000.00")
    assert parsed["creditor"] == "Сбер"
    assert parsed["date"] == date(2026, 7, 20)
    assert parsed["needs_review"] is False


def test_parse_personal_debt_and_invalid_response():
    parsed = parse_debt_intent_response(
        '{"intent":"personal_debt_new","amount":5000,"person":"Вася",'
        '"direction":"owed_to_me"}',
        TODAY,
    )
    assert parsed["person"] == "Вася"
    assert parsed["direction"] == "owed_to_me"
    assert parse_debt_intent_response("мусор", TODAY)["intent"] == "expense"


def test_name_matching_prefers_exact_then_substring():
    rows = [{"id": 1, "creditor": "Сбер"}, {"id": 2, "creditor": "Сбер Карта"}]
    assert [row["id"] for row in match_records("сбер", rows, "creditor")] == [1]
    assert [row["id"] for row in match_records("карта", rows, "creditor")] == [2]
    assert match_records("ВТБ", rows, "creditor") == []


def test_forecast_needs_two_payments_and_uses_decimal_average():
    assert forecast_closure_date(
        Decimal("30000"), [(date(2026, 6, 1), Decimal("10000"))], TODAY
    ) is None
    result = forecast_closure_date(
        Decimal("30000"),
        [
            (date(2026, 5, 1), Decimal("10000")),
            (date(2026, 6, 1), Decimal("10000")),
        ],
        TODAY,
    )
    assert result == date(2026, 10, 21)


def test_progress_and_monthly_curve():
    assert repaid_principal(Decimal("100000"), Decimal("75000")) == Decimal("25000")
    assert progress_percent(Decimal("100000"), Decimal("75000")) == Decimal("25.00")
    assert debt_curve(
        Decimal("100000"),
        [
            (date(2026, 5, 5), Decimal("10000")),
            (date(2026, 5, 25), Decimal("5000")),
            (date(2026, 6, 5), Decimal("10000")),
        ],
    ) == [
        {"month": "2026-05", "balance": Decimal("85000")},
        {"month": "2026-06", "balance": Decimal("75000")},
    ]


def test_payoff_curve_keeps_categories_separate_and_card_payoff_full():
    today = date(2026, 12, 26)
    history = [{
        "id": 1, "pay_date": date(2026, 12, 20), "kind": "payment",
        "principal_amount": Decimal("1000"), "amount": Decimal("1000"),
    }]
    points = debt_payoff_curve([
        {"id": 1, "kind": "loan", "status": "active", "principal": Decimal("71000"),
         "balance": Decimal("70000"), "opened_at": date(2026, 1, 1),
         "next_payment_date": date(2027, 1, 5), "next_payment_amount": Decimal("1000"),
         "rate": Decimal("5"), "history": history},
        {"id": 2, "kind": "credit_card", "status": "active", "principal": Decimal("20000"),
         "balance": Decimal("12345.67"), "opened_at": date(2026, 1, 1),
         "next_payment_date": date(2027, 1, 5), "history": []},
    ], today)
    by_date = {point["date"]: point for point in points}
    assert len(points) == 181
    assert points[0]["date"] == "2026-09-27"
    assert points[-1]["date"] == "2027-03-26"
    assert by_date["2026-12-26"]["loans_actual"] == Decimal("70000")
    assert by_date["2026-12-26"]["cards_actual"] == Decimal("12345.67")
    assert by_date["2026-12-19"]["loans_actual"] == Decimal("71000")
    assert by_date["2027-01-04"]["cards_forecast"] == Decimal("12345.67")
    assert by_date["2027-01-05"]["cards_forecast"] == Decimal("0")
    assert by_date["2027-01-05"]["loans_forecast"] == Decimal("69291.67")


@pytest.mark.parametrize(("rate", "expected"), [
    (Decimal("12"), Decimal("96000")),
    (Decimal("0"), Decimal("95000")),
    (None, None),
])
def test_loan_forecast_requires_known_rate(rate, expected):
    points = debt_payoff_curve([{
        "id": 1, "kind": "loan", "balance": Decimal("100000"),
        "next_payment_date": date(2027, 1, 2), "min_payment": Decimal("5000"),
        "rate": rate, "status": "active", "principal": Decimal("100000"),
    }], date(2027, 1, 1), days=1)
    assert points[1]["loans_actual"] == Decimal("100000")
    assert points[2]["loans_forecast"] == expected


def test_overdue_card_has_no_assumed_payoff():
    points = debt_payoff_curve([{
        "id": 1, "kind": "credit_card", "status": "active", "balance": Decimal("3000"),
        "principal": Decimal("3000"), "next_payment_date": date(2026, 12, 20),
    }], date(2026, 12, 28), days=1)
    assert points[1]["cards_actual"] == Decimal("3000")
    assert points[2]["cards_forecast"] is None


def test_loan_schedule_returns_to_day_31_after_february():
    points = debt_payoff_curve([{
        "id": 1, "kind": "loan", "status": "active", "balance": Decimal("3000"),
        "principal": Decimal("3000"), "next_payment_date": date(2027, 1, 31),
        "payment_day": 31, "min_payment": Decimal("500"), "rate": Decimal("0"),
    }], date(2027, 1, 10))
    by_day = {p["date"]: p["loans_forecast"] for p in points}
    assert by_day["2027-02-28"] == by_day["2027-03-30"] == Decimal("2000")
    assert by_day["2027-03-31"] == Decimal("1500")


def test_payoff_curve_leaves_unknown_history_and_forecasts_as_gaps():
    today = date(2026, 12, 26)
    points = debt_payoff_curve([{
        "id": 1, "kind": "loan", "status": "active", "principal": Decimal("100000"),
        "balance": Decimal("70000"), "opened_at": date(2026, 1, 1),
        "next_payment_date": None, "history": [{
            "id": 4, "pay_date": date(2026, 11, 1), "kind": "payment",
            "principal_amount": None,
        }],
    }], today)
    by_date = {point["date"]: point for point in points}
    assert by_date["2026-10-31"]["loans_actual"] is None
    assert by_date["2026-11-01"]["loans_actual"] is None
    assert by_date["2026-12-26"]["loans_actual"] == Decimal("70000")
    assert by_date["2026-12-27"]["loans_forecast"] is None


def test_card_adjustment_schema_allows_balance_above_principal():
    card = {
        "kind": "credit_card",
        "principal": Decimal("1000.00"),
        "balance": Decimal("1000.00"),
    }
    adjusted = debt_adjust(
        {"balance": "2500.50", "reason": "Сверил в банке"}, TODAY, card,
    )
    assert adjusted["balance"] == Decimal("2500.50")
    loan = {
        "kind": "loan",
        "principal": Decimal("1000.00"),
        "balance": Decimal("800.00"),
    }
    with pytest.raises(ValidationError):
        debt_adjust(
            {"balance": "2500", "reason": "Сверил в банке"}, TODAY, loan,
        )


def test_prompts_fix_credit_payment_as_expense():
    extract_prompt = llm.build_extract_prompt(TODAY)
    intent_prompt = llm.build_debt_intent_prompt(TODAY)
    assert "платёж по банковскому кредиту/рассрочке = расход" in extract_prompt
    assert "категория «Финансовые обязательства»" in extract_prompt
    assert "personal_debt_repay" in intent_prompt
    assert "direction owed_to_me" in intent_prompt


async def test_regular_expense_does_not_call_debt_classifier(monkeypatch):
    async def fail(*_args, **_kwargs):
        raise AssertionError("обычная трата не должна вызывать классификатор")

    monkeypatch.setattr(llm, "_call", fail)
    result = await llm.extract_debt_intent("кофе 350", TODAY)
    assert result["intent"] == "expense"


def test_match_records_ignores_empty_field_values():
    # Регрессия: "" in needle всегда True, и кредит без loan_name
    # совпадал с любым запросом — платёж привязывался автоматически.
    rows = [
        {"id": 1, "creditor": "Сбер", "loan_name": None},
        {"id": 2, "creditor": "Т-Банк", "loan_name": ""},
    ]
    assert match_records("ВТБ ипотека", rows, "loan_name") == []
    assert match_records("ВТБ ипотека", rows, "creditor") == []


def test_estimate_principal_subtracts_monthly_interest():
    from finance_bot.core.debts import estimate_principal

    # 120 000 × 12% / 12 = 1 200 процентов → в тело 8 800.
    assert estimate_principal(
        Decimal("10000"), Decimal("120000"), Decimal("12")
    ) == Decimal("8800.00")
    # Без ставки (рассрочка) весь платёж — тело.
    assert estimate_principal(Decimal("5000"), Decimal("20000"), None) == Decimal("5000")
    # Никогда не больше остатка и не меньше нуля.
    assert estimate_principal(Decimal("5000"), Decimal("3000"), None) == Decimal("3000")
    assert estimate_principal(
        Decimal("100"), Decimal("120000"), Decimal("12")
    ) == Decimal("0")


# --- сценарий «сначала вопрос, потом запись» -------------------------------


class FakeMessage:
    def __init__(self, text: str | None = None):
        self.text = text
        self.message_id = 501
        self.chat = SimpleNamespace(id=7)
        self.replies: list[str] = []
        self.reply_markups: list = []
        self.edits: list[str] = []

    async def reply(self, text, **kwargs):
        self.replies.append(text)
        self.reply_markups.append(kwargs.get("reply_markup"))
        return SimpleNamespace(message_id=900 + len(self.replies))

    async def edit_text(self, text, **kwargs):
        self.edits.append(text)


class FakeCallback:
    def __init__(self, data: str, message: FakeMessage):
        self.data = data
        self.message = message
        self.answers: list[tuple] = []

    async def answer(self, text: str = "", **kwargs):
        self.answers.append((text, kwargs))


def _buttons(markup):
    if markup is None:
        return []
    return [button for row in markup.inline_keyboard for button in row]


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


@pytest.fixture(autouse=True)
def _clear_pending_choices():
    debts_handler._pending_choices.clear()
    yield
    debts_handler._pending_choices.clear()


@pytest.fixture
def writes(monkeypatch):
    calls = {"insert": [], "budget": [], "record_credit": [], "record_personal": []}

    async def insert_operation(**kwargs):
        calls["insert"].append(kwargs)
        return 42

    async def notify_after_new_expense(_bot, op_date):
        calls["budget"].append(op_date)

    async def record_debt_payment(debt_id, operation_id, pay_date, amount, **kwargs):
        calls["record_credit"].append((debt_id, operation_id, pay_date, amount))
        return {
            "id": debt_id,
            "creditor": "Альфа Банк",
            "loan_name": None,
            "contract_ref": None,
            "balance": Decimal("98765.40"),
            "status": "active",
        }

    async def create_personal_debt_payment(
        debt_id, pay_date, amount, idempotency_key=None,
        cash_effect="movement", **kwargs,
    ):
        calls["record_personal"].append({
            "debt_id": debt_id,
            "pay_date": pay_date,
            "amount": amount,
            "cash_effect": cash_effect,
            **kwargs,
        })
        return {
            "debt": {
                "id": debt_id,
                "person": "Вася",
                "balance": Decimal("3749.50"),
                "status": "open",
            },
            "operation_id": 42,
            "operation_created": True,
        }

    async def noop(*_args, **_kwargs):
        return None

    async def confirm_operation(operation_id):
        return {"id": operation_id}

    monkeypatch.setattr(debts_handler.queries, "insert_operation", insert_operation)
    monkeypatch.setattr(
        debts_handler.queries, "record_debt_payment", record_debt_payment
    )
    monkeypatch.setattr(
        debts_handler.queries, "create_personal_debt_payment",
        create_personal_debt_payment,
    )
    monkeypatch.setattr(debts_handler.queries, "set_tg_message_id", noop)
    monkeypatch.setattr(debts_handler.queries, "confirm_operation", confirm_operation)
    monkeypatch.setattr(
        budget_service, "notify_after_new_expense", notify_after_new_expense
    )
    return calls


async def test_ambiguous_credit_waits_for_button(monkeypatch, writes):
    active = [
        {"id": 1, "creditor": "Альфа Банк", "loan_name": None},
        {"id": 2, "creditor": "Альфа-Кредит", "loan_name": None},
    ]

    async def list_debts(_status=None):
        return active

    async def extract_debt_intent(_text, _today):
        return _intent(creditor="Альфа")

    monkeypatch.setattr(debts_handler.queries, "list_debts", list_debts)
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("платёж по кредиту Альфа 1250.50")
    assert await debts_handler.try_handle_debt_message(message, TODAY) is True

    # Операция ещё не создана, бюджет не тронут — сначала вопрос.
    assert writes["insert"] == []
    assert writes["budget"] == []
    assert "пока ничего не записал" in message.replies[-1]
    buttons = _buttons(message.reply_markups[-1])
    assert buttons and buttons[0].callback_data.startswith("crd:p")

    callback = FakeCallback(buttons[0].callback_data, message)
    await debts_handler.choose_credit(callback)

    assert len(writes["insert"]) == 1
    assert writes["insert"][0]["type_"] == "расход"
    assert writes["insert"][0]["amount"] == Decimal("1250.50")
    assert len(writes["budget"]) == 1
    assert writes["record_credit"][0][0] == 1
    assert "1 250,50₽" in message.edits[-1]


async def test_credit_card_is_not_offered_as_loan_payment(monkeypatch, writes):
    active = [
        {"id": 1, "creditor": "Альфа Банк", "loan_name": None, "kind": "loan"},
        {"id": 3, "creditor": "Озон", "loan_name": None, "kind": "credit_card"},
    ]

    async def list_debts(_status=None):
        return active

    async def extract_debt_intent(_text, _today):
        return _intent(creditor="Озон")

    monkeypatch.setattr(debts_handler.queries, "list_debts", list_debts)
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("Кредитка Озон 5848р Техника")
    assert await debts_handler.try_handle_debt_message(message, TODAY) is True

    assert writes["insert"] == []
    assert "кредитная карта" in message.replies[-1]
    assert "#кредитка_тег" in message.replies[-1]
    assert not message.reply_markups or message.reply_markups[-1] is None


async def test_ambiguous_personal_repayment_waits_for_button(monkeypatch, writes):
    active = [
        {"id": 10, "person": "Вася", "direction": "owed_to_me"},
        {"id": 11, "person": "Валера", "direction": "owed_to_me"},
    ]

    async def list_personal_debts(_status=None):
        return active

    async def extract_debt_intent(_text, _today):
        return _intent(
            intent="personal_debt_repay", person="Ва", direction="owed_to_me",
        )

    monkeypatch.setattr(
        debts_handler.queries, "list_personal_debts", list_personal_debts
    )
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("Вася вернул долг 1250.50")
    assert await debts_handler.try_handle_debt_message(message, TODAY) is True

    # Никакого перевода-расхода до выбора человека.
    assert writes["insert"] == []
    assert writes["record_personal"] == []
    assert "пока ничего не записал" in message.replies[-1]
    buttons = _buttons(message.reply_markups[-1])
    assert buttons and buttons[0].callback_data.startswith("prd:p")

    callback = FakeCallback(buttons[0].callback_data, message)
    await debts_handler.choose_personal_debt(callback)

    assert writes["insert"] == []
    assert len(writes["record_personal"]) == 1
    assert writes["record_personal"][0]["debt_id"] == 10
    assert writes["record_personal"][0]["source"] == "бот-долг"
    assert writes["record_personal"][0]["cash_effect"] == "movement"
    assert "3 749,50₽" in message.edits[-1]


async def test_exact_credit_match_records_immediately(monkeypatch, writes):
    async def list_debts(_status=None):
        return [{"id": 5, "creditor": "Сбер", "loan_name": None}]

    async def extract_debt_intent(_text, _today):
        return _intent(creditor="Сбер")

    monkeypatch.setattr(debts_handler.queries, "list_debts", list_debts)
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("платёж по кредиту Сбер 1250.50")
    assert await debts_handler.try_handle_debt_message(message, TODAY) is True

    assert len(writes["insert"]) == 1
    assert len(writes["budget"]) == 1
    assert writes["record_credit"][0][0] == 5
    assert message.reply_markups[-1] is None
    assert debts_handler._pending_choices == {}


async def test_confirmation_keeps_kopecks(monkeypatch, writes):
    async def list_debts(_status=None):
        return [{"id": 5, "creditor": "Сбер", "loan_name": None}]

    async def extract_debt_intent(_text, _today):
        return _intent(creditor="Сбер", amount=Decimal("1250.50"))

    monkeypatch.setattr(debts_handler.queries, "list_debts", list_debts)
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("платёж по кредиту Сбер 1250.50")
    await debts_handler.try_handle_debt_message(message, TODAY)

    # 1250.50 не превращается в округлённые 1 251₽; остаток — тоже с копейками.
    assert "1 250,50₽" in message.replies[-1]
    assert "1 251₽" not in message.replies[-1]
    assert "98 765,40₽" in message.replies[-1]


async def test_never_chosen_nothing_written(monkeypatch, writes):
    async def list_personal_debts(_status=None):
        return [
            {"id": 10, "person": "Вася", "direction": "owed_to_me"},
            {"id": 11, "person": "Валера", "direction": "owed_to_me"},
        ]

    async def extract_debt_intent(_text, _today):
        return _intent(
            intent="personal_debt_repay", person="Ва", direction="owed_to_me",
        )

    monkeypatch.setattr(
        debts_handler.queries, "list_personal_debts", list_personal_debts
    )
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("Вася вернул долг 1250.50")
    await debts_handler.try_handle_debt_message(message, TODAY)

    assert writes["insert"] == []
    assert writes["record_personal"] == []


async def test_chosen_debt_sets_transfer_direction(monkeypatch, writes):
    active = [
        {"id": 10, "person": "Вася", "direction": "owed_to_me"},
        {"id": 11, "person": "Валера", "direction": "i_owe"},
    ]

    async def list_personal_debts(_status=None):
        return active

    async def extract_debt_intent(_text, _today):
        return _intent(intent="personal_debt_repay", person=None, direction=None)

    monkeypatch.setattr(
        debts_handler.queries, "list_personal_debts", list_personal_debts
    )
    monkeypatch.setattr(debts_handler.llm, "extract_debt_intent", extract_debt_intent)

    message = FakeMessage("вернули долг 1250.50")
    assert await debts_handler.try_handle_debt_message(message, TODAY) is True
    buttons = _buttons(message.reply_markups[-1])
    vasya = next(button for button in buttons if button.callback_data.endswith(":10"))

    await debts_handler.choose_personal_debt(FakeCallback(vasya.callback_data, message))

    assert writes["record_personal"][0]["debt_id"] == 10
    assert writes["insert"] == []


async def test_bot_personal_debt_messages_write_transfer_ledger(sqlite_database):
    from finance_bot.database import queries
    from finance_bot.services import balance as balance_service

    await balance_service.set_anchor(
        Decimal("20000"),
        date(2026, 7, 1),
        moment=datetime(2026, 7, 1, tzinfo=timezone.utc),
    )
    message = FakeMessage()
    for _ in range(2):
        await debts_handler._personal_new(
            message,
            _intent(
                intent="personal_debt_new",
                person="Вася",
                direction="owed_to_me",
                amount=Decimal("5000"),
                date=date(2026, 7, 20),
            ),
        )
    debts = await queries.list_personal_debts("open")
    assert len(debts) == 1
    debt = debts[0]
    assert debt["balance"] == Decimal("5000.00")
    assert (await balance_service.get_snapshot())["amount"] == Decimal("15000.00")
    history = await queries.personal_debt_history(debt["id"])
    assert [(item["kind"], item["direction"]) for item in history] == [
        ("advance", "out"),
    ]
    operation = await queries.get_operation(history[0]["operation_id"])
    assert operation["type"] == "перевод"
    assert operation["transfer_direction"] == "out"
    assert operation["comment"] == "Личный долг: Вася"

    message.message_id += 1
    for _ in range(2):
        await debts_handler._personal_repay(
            message,
            _intent(
                intent="personal_debt_repay",
                person="Вася",
                direction="owed_to_me",
                amount=Decimal("1500"),
                date=date(2026, 7, 21),
            ),
        )
    debt = await queries.get_personal_debt(debt["id"])
    assert debt["balance"] == Decimal("3500.00")
    assert (await balance_service.get_snapshot())["amount"] == Decimal("16500.00")
    history = await queries.personal_debt_history(debt["id"])
    assert [(item["kind"], item["direction"]) for item in history] == [
        ("payment", "in"),
        ("advance", "out"),
    ]
    payment_operation = await queries.get_operation(history[0]["operation_id"])
    assert payment_operation["transfer_direction"] == "in"
    assert payment_operation["comment"] == "Возврат долга: Вася"
    assert payment_operation["source"] == "бот-долг"
    assert "осталось 3 500,00₽" in message.replies[-1]

    from finance_bot.handlers.capture import on_undo

    await queries.soft_delete_operation(history[0]["operation_id"])
    await queries.soft_delete_operation(history[1]["operation_id"])
    callback = FakeCallback(f"undo:{history[0]['operation_id']}", message)
    await on_undo(callback)
    assert callback.answers[0][1]["show_alert"]
    assert await queries.personal_debt_history(debt["id"]) == []
