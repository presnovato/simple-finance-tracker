"""Кредитная карта: свои деньги, расход и долг считаются раздельно."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.database import connection, queries
from finance_bot.handlers import capture, credit_cards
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


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


class FakeMessage:
    def __init__(self, message_id: int, text: str):
        self.message_id = message_id
        self.text = text
        self.chat = SimpleNamespace(id=7)
        self.from_user = None
        self.bot = None
        self.replies: list[str] = []
        self.markups: list = []

    async def reply(self, text, **kwargs):
        self.replies.append(text)
        self.markups.append(kwargs.get("reply_markup"))
        return SimpleNamespace(message_id=message_id_reply(self))

    async def answer(self, text, **_kwargs):
        return await self.reply(text)


def message_id_reply(message: FakeMessage) -> int:
    return 800 + len(message.replies)


async def _cash() -> Decimal:
    snapshot = await balance_service.get_snapshot()
    assert snapshot is not None
    return snapshot["amount"]


async def test_card_purchase_and_repayment_split_cash_expense_and_debt(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(credit_cards, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа",
        principal=Decimal("0"),
        rate=None,
        min_payment=None,
        priority=None,
        due_date=None,
        kind="credit_card",
        card_tag="альфа",
    )
    assert await queries.list_operations() == []
    assert card["balance"] == Decimal("0.00")
    assert card["kind"] == "credit_card"

    purchase = FakeMessage(1, "Еда дома 5000 #кредитка_альфа")
    repayment = FakeMessage(2, "Погашение 2000 #кредитка_альфа")
    assert await capture.on_text(purchase) is None
    assert await capture.on_text(repayment) is None

    stored = await queries.get_debt(card["id"])
    assert stored is not None
    assert stored["balance"] == Decimal("3000.00")
    assert await _cash() == Decimal("8000.00")
    month = await queries.totals(date(2026, 11, 1), date(2026, 11, 30))
    assert month["expense"] == Decimal("2000.00")
    assert month["card_purchase"] == Decimal("5000.00")
    assert month["income"] == Decimal("0.00")
    rows = await queries.list_operations()
    history = await queries.operations_totals()
    assert history["total_count"] == 2
    assert history["expense"] == Decimal("2000.00")
    grocery = next(row for row in rows if row["category"] == "Еда дома")
    assert grocery["amount"] == Decimal("5000.00")
    assert grocery["type"] == "расход"
    assert all(row["type"] != "доход" for row in rows)
    assert sum(
        row["amount"] for row in rows if row["type"] == "расход"
    ) == Decimal("7000.00")
    spent = await queries.weekly_budget_spent(
        date(2026, 11, 9), date(2026, 11, 15),
        ["Еда дома", "Финансовые обязательства"],
    )
    assert spent == {
        "Финансовые обязательства": Decimal("2000.00"),
    }


async def test_two_cards_initial_debt_unknown_tag_and_ambiguous_text(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(credit_cards, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    alfa = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    tinkoff = await queries.insert_debt(
        creditor="Тинькофф", principal=Decimal("4000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="тинькофф",
    )
    assert await queries.list_operations() == []
    assert await _cash() == Decimal("10000.00")

    await capture.on_text(FakeMessage(3, "Досуг 500 #кредитка_альфа"))
    await capture.on_text(FakeMessage(4, "Транспорт 100 #кредитка_тинькофф"))
    unknown = FakeMessage(5, "Еда дома 50 #кредитка_втб")
    ambiguous = FakeMessage(6, "3000 #кредитка_альфа")
    await capture.on_text(unknown)
    await capture.on_text(ambiguous)

    assert (await queries.get_debt(alfa["id"]))["balance"] == Decimal("500.00")
    assert (await queries.get_debt(tinkoff["id"]))["balance"] == Decimal("4100.00")
    assert await _cash() == Decimal("10000.00")
    assert len(await queries.list_operations()) == 2
    assert any("втб" in reply for reply in unknown.replies)
    assert any("погашение" in reply.casefold() for reply in ambiguous.replies)


async def test_card_replay_edit_delete_and_restore_apply_once(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(credit_cards, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    message = FakeMessage(11, "Еда дома 3000 #кредитка_альфа")
    await capture.on_text(message)
    await capture.on_text(message)
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000.00")
    assert len(message.replies) == 1

    operation = (await queries.list_operations())[0]
    await queries.update_operation(operation["id"], {"amount": Decimal("2500")})
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2500.00")
    month = await queries.totals(date(2026, 11, 1), date(2026, 11, 30))
    assert month["expense"] == Decimal("0.00")

    await queries.soft_delete_operation(operation["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("0.00")
    assert await queries.list_operations() == []
    await capture.on_text(message)
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("0.00")

    await queries.restore_operation(operation["id"])
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2500.00")
    again = await queries.restore_operation(operation["id"])
    assert again is None
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("2500.00")


async def test_repayment_above_debt_is_rejected_without_a_partial_write(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(credit_cards, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    message = FakeMessage(21, "Погашение 1000.01 #кредитка_альфа")
    await capture.on_text(message)
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1000.00")
    assert await queries.list_operations() == []
    assert await _cash() == Decimal("10000.00")
    assert any("больше" in reply for reply in message.replies)


async def test_api_card_flow_keeps_loan_forecast_away_from_cards(sqlite_database, monkeypatch):
    from finance_bot.api.routes import debts as debt_routes
    from finance_bot.api.routes import operations as operation_routes

    monkeypatch.setattr(debt_routes, "effective_today", lambda: date(2026, 11, 13))
    monkeypatch.setattr(operation_routes, "effective_today", lambda: date(2026, 11, 13))
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        anchor = await client.patch(
            "/api/balance",
            json={"amount": "10000.00", "anchor_date": "2026-11-01"},
        )
        assert anchor.status == 200
        created = await client.post("/api/debts", json={
            "kind": "credit_card",
            "creditor": "Альфа",
            "card_tag": "Альфа",
            "principal": "0.00",
        })
        assert created.status == 201
        card = await created.json()
        assert card["kind"] == "credit_card"
        assert card["card_tag"] == "альфа"
        assert card["balance"] == "0.00"
        assert card["forecast_date"] is None
        assert await queries.list_operations() == []

        purchase = await client.post("/api/operations", json={
            "type": "расход",
            "amount": "3000.00",
            "category": "Еда дома",
            "op_date": "2026-11-10",
            "comment": "#кредитка_альфа",
        }, headers={"Idempotency-Key": "card-buy"})
        repeated = await client.post("/api/operations", json={
            "type": "расход",
            "amount": "3000.00",
            "category": "Еда дома",
            "op_date": "2026-11-10",
            "comment": "#кредитка_альфа",
        }, headers={"Idempotency-Key": "card-buy"})
        repayment = await client.post("/api/operations", json={
            "type": "расход",
            "amount": "2000.00",
            "category": "Прочее",
            "op_date": "2026-11-12",
            "comment": "Погашение #кредитка_альфа",
        })
        assert purchase.status == 201
        assert repeated.status == 201
        assert (await purchase.json())["id"] == (await repeated.json())["id"]
        assert (await purchase.json())["category"] == "Еда дома"
        assert (await purchase.json())["card_label"] == "Альфа"
        assert repayment.status == 201
        assert (await repayment.json())["type"] == "расход"
        assert (await repayment.json())["category"] == "Финансовые обязательства"
        assert (await repayment.json())["card_effect"] == "repayment"
        direction_change = await client.patch(
            f"/api/operations/{(await repayment.json())['id']}",
            json={"transfer_direction": "in"},
        )
        assert direction_change.status == 400

        cash = await client.get("/api/balance")
        summary = await client.get("/api/summary")
        debts = await client.get("/api/debts")
        history = await client.get("/api/operations", params={
            "date_from": "2026-11-01", "date_to": "2026-11-13",
        })
        exported = await queries.operations_for_export()
        assert (await cash.json())["amount"] == "8000.00"
        summary_payload = await summary.json()
        assert summary_payload["expense"] == "2000.00"
        assert summary_payload["income"] == "0.00"
        listed = (await debts.json())["items"][0]
        assert listed["balance"] == "1000.00"
        assert listed["forecast_date"] is None
        items = (await history.json())["items"]
        assert {item.get("card_effect") for item in items} == {"purchase", "repayment"}
        assert len(items) == 2
        assert {item["card_effect"] for item in exported} == {"purchase", "repayment"}

        loan = await client.post("/api/debts", json={
            "creditor": "Банк",
            "principal": "20000.00",
        })
        assert loan.status == 201
        assert (await loan.json())["kind"] == "loan"
        assert (await loan.json())["forecast_date"] is None
    finally:
        await client.close()


async def test_credit_card_minimum_is_dynamic_and_reused_by_upcoming(sqlite_database):
    card = await queries.insert_debt(
        creditor="Банк", principal=Decimal("12345.67"), rate=None,
        min_payment=Decimal("500.00"), next_payment_amount=Decimal("500.00"),
        next_payment_date=date(2026, 12, 30), minimum_payment_percent=Decimal("5"),
        priority=None, due_date=None, kind="credit_card", card_tag="bank",
    )
    assert card["next_payment_amount"] == Decimal("618.00")
    assert card["min_payment"] == Decimal("500.00")

    from finance_bot.services import upcoming as upcoming_service

    bundle = await upcoming_service.get_upcoming_bundle(date(2026, 12, 28))
    assert next(item["amount"] for item in bundle["items"] if item["kind"] == "debt") == Decimal("618.00")

    for archived in (True, False):
        result = await queries.set_debt_archived(card["id"], archived)
        assert result["next_payment_amount"] == Decimal("618.00")
    adjusted = await queries.adjust_debt_balance(
        card["id"], Decimal("1000.00"), date(2026, 12, 28), "exact amount"
    )
    assert adjusted["next_payment_amount"] == Decimal("50.00")
    await queries.adjust_debt_balance(
        card["id"], Decimal("4000.00"), date(2026, 12, 28), "test update"
    )
    updated = await queries.get_debt(card["id"])
    assert updated["next_payment_amount"] == Decimal("200.00")
    await queries.patch_debt(card["id"], {"minimum_payment_percent": None})
    assert (await queries.get_debt(card["id"]))["next_payment_amount"] == Decimal("500.00")
    await queries.adjust_debt_balance(
        card["id"], Decimal("0.00"), date(2026, 12, 28), "zero balance"
    )
    await queries.patch_debt(card["id"], {"minimum_payment_percent": Decimal("5")})
    assert (await queries.get_debt(card["id"]))["next_payment_amount"] == Decimal("0.00")
    assert await queries.list_operations() == []


async def test_linked_loan_payment_delete_and_restore_sync_balance(sqlite_database):
    debt = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
    )
    operation_id = await queries.insert_operation(
        op_date=date(2026, 11, 10), type_="расход", amount=Decimal("100"),
        category="Финансовые обязательства", comment="Платёж по кредиту",
        account=None, source="test", needs_review=False,
    )
    await queries.record_debt_payment(
        debt["id"], operation_id, date(2026, 11, 10), Decimal("100"),
        principal_amount=Decimal("75"),
    )
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")

    updated = await queries.patch_operation(operation_id, {
        "amount": Decimal("120"), "op_date": date(2026, 11, 11),
    })
    assert updated["amount"] == Decimal("120.00")
    payment = (await queries.debt_history(debt["id"]))[0]
    assert payment["amount"] == Decimal("120.00")
    assert payment["pay_date"] == date(2026, 11, 11)
    with pytest.raises(queries.DebtPaymentError):
        await queries.patch_operation(operation_id, {"amount": Decimal("50")})
    assert (await queries.get_operation(operation_id))["amount"] == Decimal("120.00")

    await queries.soft_delete_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("1000.00")
    assert await queries.debt_history(debt["id"]) == []

    await queries.restore_operation(operation_id)
    assert (await queries.get_debt(debt["id"]))["balance"] == Decimal("925.00")
    assert len(await queries.debt_history(debt["id"])) == 1


async def test_parsed_card_posts_on_its_date_and_replay_stays_silent(sqlite_database):
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    message = FakeMessage(31, "вчера продукты 12.50")
    parsed = {
        "card_effect": "purchase",
        "card_tag": "Альфа",
        "date": date(2026, 11, 9),
        "amount": Decimal("12.50"),
        "category": "Продукты",
        "comment": "хлеб",
        "type": "расход",
    }
    assert await credit_cards.try_post_parsed_card(
        message, parsed, source="бот-текст",
    ) == "posted"
    assert await credit_cards.try_post_parsed_card(
        message, parsed, source="бот-текст",
    ) == "handled"
    assert len(message.replies) == 1
    assert "12,50 ₽" in message.replies[0]
    assert "1 012,50 ₽" in message.replies[0]
    stored = await queries.list_operations()
    assert len(stored) == 1
    assert stored[0]["op_date"] == date(2026, 11, 9)
    assert stored[0]["type"] == "расход"
    assert stored[0]["category"] == "Продукты"
    assert stored[0]["amount"] == Decimal("12.50")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1012.50")
    assert await _cash() == Decimal("10000.00")

    skip = FakeMessage(32, "кофе 200")
    assert await credit_cards.try_post_parsed_card(
        skip, {"type": "расход", "amount": Decimal("200"), "card_effect": None},
        source="бот-текст",
    ) == "skip"
    assert skip.replies == []

    missing = FakeMessage(33, "втб 50")
    assert await credit_cards.try_post_parsed_card(
        missing,
        {
            "card_effect": "purchase",
            "card_tag": "втб",
            "date": date(2026, 11, 9),
            "amount": Decimal("50"),
            "category": "Прочее",
        },
        source="бот-текст",
    ) == "handled"
    assert any("Нет активной карты" in reply for reply in missing.replies)
    assert len(await queries.list_operations()) == 1


async def test_closed_credit_card_is_not_a_recognition_target(sqlite_database):
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    assert await queries.find_credit_card("альфа") is not None

    await queries.patch_debt(card["id"], {"status": "closed"})

    assert await queries.find_credit_card("альфа") is None


async def test_card_balance_adjustment_may_exceed_principal(sqlite_database):
    await balance_service.set_anchor(Decimal("5000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    loan = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None,
    )
    before = await queries.list_operations()
    adjusted = await queries.adjust_debt_balance(
        card["id"], Decimal("2500.50"), date(2026, 11, 10), "Сверил в банке",
    )
    assert adjusted is not None
    assert adjusted["balance"] == Decimal("2500.50")
    assert adjusted["principal"] == Decimal("1000.00")
    history = await queries.debt_history(card["id"])
    assert history[0]["kind"] == "adjustment"
    assert history[0]["reason"] == "Сверил в банке"
    assert history[0]["operation_id"] is None
    assert await queries.list_operations() == before
    assert await _cash() == Decimal("5000.00")

    with pytest.raises(queries.DebtPaymentError, match="первоначальной"):
        await queries.adjust_debt_balance(
            loan["id"], Decimal("2500"), date(2026, 11, 10), "Сверил в банке",
        )
    assert (await queries.get_debt(loan["id"]))["balance"] == Decimal("1000.00")


async def test_unknown_card_offers_a_way_back_to_the_cards(
    sqlite_database, monkeypatch
):
    from finance_bot import webapp

    monkeypatch.setattr(webapp, "TMA_URL", "https://tma.example/app")
    monkeypatch.setattr(credit_cards, "effective_today", lambda: date(2026, 11, 10))
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))

    unknown = FakeMessage(41, "Еда дома 50 #кредитка_втб")
    await capture.on_text(unknown)

    assert any("Нет активной карты" in reply for reply in unknown.replies)
    button = unknown.markups[0].inline_keyboard[0][0]
    assert button.text == f"⬅️ {credit_cards.MISSING_CARD_BUTTON_TEXT}"
    assert button.web_app and "tab=debts" in button.web_app.url
    assert await queries.list_operations() == []


async def test_parsed_card_without_tag_is_a_plain_expense(sqlite_database):
    message = FakeMessage(42, "2637р Аптека Купил атомоксетин")
    result = await credit_cards.try_post_parsed_card(
        message,
        {
            "card_effect": "purchase",
            "date": date(2026, 11, 9),
            "amount": Decimal("2637"),
            "category": "Аптека",
        },
        source="бот-текст",
    )

    assert result == "skip"
    assert message.replies == []
    assert await queries.list_operations() == []


@pytest.mark.parametrize("action", ["Еда дома", "погашение"])
async def test_debit_wording_blocks_offline_card_command(action):
    message = FakeMessage(43, f"дебетовой картой {action} 100 #кредитка_альфа")
    assert await credit_cards.try_handle_credit_card(message)
    assert "Уточни карту" in message.replies[0]


async def test_unknown_card_keeps_plain_text_without_tma(
    sqlite_database, monkeypatch
):
    from finance_bot import webapp

    monkeypatch.setattr(webapp, "TMA_URL", "")
    message = FakeMessage(43, "Еда дома 50 #кредитка_втб")

    assert await credit_cards.try_handle_credit_card(message) is True
    assert message.markups == [None]
    assert any("Нет активной карты" in reply for reply in message.replies)

async def test_manual_card_and_inconsistent_income(sqlite_database, monkeypatch):
    from finance_bot.services.operations import create_operation

    day = date(2026, 11, 10)
    await balance_service.set_anchor(Decimal("10000"), date(2026, 11, 1))
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="альфа",
    )
    fields = dict(op_date=day, amount=Decimal("3000"), account=None,
                  transfer_direction=None, source="бот-ручной")
    await create_operation(**fields, type_="расход", category="Еда дома",
                           comment="#кредитка_альфа")
    assert await _cash() == Decimal("10000")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("3000")
    with pytest.raises(queries.DebtPaymentError):
        await create_operation(**fields, type_="доход", category="Зарплата",
                               comment="погашение #кредитка_альфа")
    await queries.adjust_debt_balance(card["id"], Decimal("0"), day)
    assert (await queries.get_debt(card["id"]))["status"] == "active"

    from finance_bot.handlers import edit

    draft = dict(card_effect="purchase", card_tag="альфа")
    async def pending(*args):
        return dict(draft=draft, source="бот-фото")
    async def correct(*args):
        return dict(amount=Decimal("1000"), type="расход", category="Еда дома", date=day)
    monkeypatch.setattr(queries, "get_pending_capture", pending)
    monkeypatch.setattr(edit, "_correct", correct)
    message = FakeMessage(100, "1000")
    message.reply_to_message = SimpleNamespace(message_id=99, text="?", caption=None)
    await edit.on_correction(message)
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1000")
    assert await _cash() == Decimal("10000")


async def test_overpayment_rolls_back_entire_screenshot(sqlite_database):
    card = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="bank",
    )
    row = dict(date=date(2026, 11, 10), type="расход", category=None, card_tag="bank")
    items = [
        dict(row, amount=Decimal("50"), card_effect="purchase"),
        dict(row, amount=Decimal("1050.01"), card_effect="repayment"),
    ]
    message = FakeMessage(22, "список")
    assert not await capture.save_many_and_confirm(message, items, "бот-список")
    assert not await queries.list_operations()
    assert not await connection.get_pool().fetch("SELECT * FROM card_movements")
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1000")
    assert not any("✅" in text for text in message.replies)
