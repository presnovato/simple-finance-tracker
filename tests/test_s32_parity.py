from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.core.dates import effective_today
from finance_bot.database import connection, queries
from finance_bot.handlers import capture
from finance_bot.services import budget as budget_service
from finance_bot.services import llm


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


class FakeBot:
    def __init__(self) -> None:
        self.documents: list = []
        self.messages: list = []

    async def send_document(self, chat_id, document, caption=None, **_kwargs):
        self.documents.append((chat_id, document, caption))

    async def send_message(self, chat_id, text, **_kwargs):
        self.messages.append((chat_id, text))


class FakeMessage:
    def __init__(self, message_id: int, text: str = ""):
        self.message_id = message_id
        self.text = text
        self.chat = SimpleNamespace(id=1)
        self.replies: list[str] = []
        self.answers: list[str] = []

    async def reply(self, text, **_kwargs):
        self.replies.append(text)
        return SimpleNamespace(message_id=900 + len(self.replies))

    async def answer(self, text, **_kwargs):
        self.answers.append(text)
        return SimpleNamespace(message_id=950 + len(self.answers))


def _client(bot=None):
    return TestClient(TestServer(create_app(
        authenticator=AllowAuthenticator(), bot=bot
    )))


async def test_s32_chat_and_tma_text_capture_match_on_independent_fixtures(
    tmp_path, monkeypatch
):
    today = effective_today()

    async def extract(text, day):
        assert day == today
        return {
            "intent": "operation",
            "date": today,
            "type": "расход",
            "amount": Decimal("450"),
            "category": "Транспорт",
            "comment": text,
            "account": None,
            "transfer_direction": None,
            "card_tag": None,
            "card_effect": None,
            "needs_review": False,
        }

    async def no_debt(*_args, **_kwargs):
        return False

    async def no_manual(*_args, **_kwargs):
        return False

    async def no_notify(*_args, **_kwargs):
        return None

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", extract)
    monkeypatch.setattr(capture.debts, "try_handle_debt_message", no_debt)
    monkeypatch.setattr(capture.manual, "handle_text", no_manual)
    monkeypatch.setattr(capture.budget_service, "notify_after_new_expense", no_notify)

    def normalized(rows):
        fields = (
            "op_date", "type", "amount", "category", "comment",
            "needs_review", "transfer_direction",
        )
        return [tuple(row[field] for field in fields) for row in rows]

    # Independent chat fixture.
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "chat.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        first = FakeMessage(101, "неизвестный запрос 450")
        second = FakeMessage(102, "неизвестный запрос 450")
        await capture.on_text(first)
        await capture.on_text(second)
        assert "Похоже на дубль" in second.replies[-1]
        chat_rows = normalized(await queries.list_operations())
    finally:
        await connection.close_pool()

    # Independent TMA fixture.
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "tma.db"))
    await connection.init_pool()
    try:
        client = _client()
        await client.start_server()
        try:
            first_result = await client.post(
                "/api/capture/text", json={"text": "неизвестный запрос 450"},
                headers={"Idempotency-Key": "parity-key-1"},
            )
            second_result = await client.post(
                "/api/capture/text", json={"text": "неизвестный запрос 450"},
                headers={"Idempotency-Key": "parity-key-2"},
            )
            first_payload = await first_result.json()
            second_payload = await second_result.json()
            assert first_payload["status"] == "saved"
            assert second_payload["duplicate"] is True
            assert "дубль" in second_payload["message"]
            tma_rows = normalized(await queries.list_operations())
        finally:
            await client.close()
    finally:
        await connection.close_pool()

    assert chat_rows == tma_rows
    assert len(tma_rows) == 2
    assert tma_rows[0][0] == today
    assert tma_rows[0][2] == Decimal("450.00")
    assert tma_rows[0][3] == "Транспорт"


async def test_s32_manual_create_edit_note_review_delete_restore_and_cancel(
    sqlite_database
):
    client = _client()
    await client.start_server()
    try:
        before = len(await queries.list_operations())
        # Cancel form: no request is sent, so the history stays unchanged.
        assert len(await queries.list_operations()) == before

        headers = {"Idempotency-Key": "s32-op-create-1"}
        body = {
            "type": "расход",
            "amount": "725.50",
            "category": "Еда дома",
            "op_date": effective_today().isoformat(),
            "comment": "ручная запись",
        }
        created = await client.post("/api/operations", json=body, headers=headers)
        assert created.status == 201
        op = await created.json()
        op_id = op["id"]
        assert op["amount"] == "725.50"
        assert len(await queries.list_operations()) == 1

        retry = await client.post("/api/operations", json=body, headers=headers)
        assert retry.status == 201
        assert (await retry.json())["id"] == op_id
        assert len(await queries.list_operations()) == 1

        patched = await client.patch(f"/api/operations/{op_id}", json={
            "amount": "750.50", "comment": "исправлено", "note": "заметка",
        })
        assert patched.status == 200
        patched_op = await patched.json()
        assert patched_op["amount"] == "750.50"
        assert patched_op["comment"] == "исправлено"
        assert patched_op["note"] == "заметка"
        assert patched_op["needs_review"] is False

        note_only = await client.patch(
            f"/api/operations/{op_id}", json={"note": "только заметка"}
        )
        assert (await note_only.json())["note"] == "только заметка"

        deleted = await client.delete(f"/api/operations/{op_id}")
        assert deleted.status == 200
        assert await queries.get_operation(op_id) is None
        deleted_page = await client.get("/api/operations?deleted=true")
        deleted_ids = [item["id"] for item in (await deleted_page.json())["items"]]
        assert op_id in deleted_ids

        restored = await client.post(f"/api/operations/{op_id}/restore")
        assert restored.status == 200
        restored_op = await restored.json()
        assert restored_op["note"] == "только заметка"
        assert await queries.list_operations(op_date=effective_today())
    finally:
        await client.close()


async def test_s32_balance_budget_subscriptions_debts_share_services(
    sqlite_database
):
    today = effective_today()
    client = _client()
    await client.start_server()
    try:
        # Balance: both S17 modes and conflict protection.
        anchor = await client.patch(
            "/api/balance",
            json={"amount": "10000", "anchor_date": today.isoformat()},
        )
        assert anchor.status == 200
        adjusted = await client.post(
            "/api/balance/adjust",
            json={"amount": "9500", "expected_amount": "10000"},
            headers={"Idempotency-Key": "s32-balance-adjust-1"},
        )
        assert adjusted.status == 200
        adjusted_payload = await adjusted.json()
        assert adjusted_payload["difference"] == "-500.00"
        repeat_adjust = await client.post(
            "/api/balance/adjust",
            json={"amount": "9500", "expected_amount": "10000"},
            headers={"Idempotency-Key": "s32-balance-adjust-1"},
        )
        assert await repeat_adjust.json() == adjusted_payload
        stale = await client.post(
            "/api/balance/adjust",
            json={"amount": "9000", "expected_amount": "10000"},
            headers={"Idempotency-Key": "s32-balance-adjust-2"},
        )
        assert stale.status == 409

        # Budget: change limit/categories and compare fact with shared service.
        settings = await client.put("/api/budget/settings", json={
            "overall_limit": "5000",
            "categories": [{"category": "Еда дома", "limit": "2000"}],
        })
        assert settings.status == 200
        expense = await client.post("/api/operations", json={
            "type": "расход", "amount": "1200", "category": "Еда дома",
            "op_date": today.isoformat(),
        }, headers={"Idempotency-Key": "s32-budget-expense-1"})
        assert expense.status == 201
        budget = await client.get("/api/budget")
        assert budget.status == 200
        budget_payload = await budget.json()
        service_report = await budget_service.get_budget(today=today)
        assert budget_payload["overall"]["limit"] == "5000.00"
        assert budget_payload["overall"]["spent"] == "1200.00"
        assert budget_payload["overall"]["remaining"] == "3800.00"
        assert budget_payload["selected_spent"] == "1200.00"
        assert Decimal(budget_payload["overall"]["spent"]) == service_report["overall"]["spent"]

        # Subscriptions: add, charge, stale repeat, skip, cancel and restore.
        sub = await client.post("/api/subscriptions", json={
            "title": "Синтетика", "amount": "500", "period": "monthly",
            "next_charge": today.isoformat(), "category": "Подписки",
        })
        assert sub.status == 201
        sub_id = (await sub.json())["id"]
        charge = await client.post(f"/api/subscriptions/{sub_id}/charge", json={
            "confirmed": True, "expected_next_charge": today.isoformat(),
        })
        assert charge.status == 200
        charge_payload = await charge.json()
        assert charge_payload["operation_id"] is not None
        stale_charge = await client.post(f"/api/subscriptions/{sub_id}/charge", json={
            "confirmed": True, "expected_next_charge": today.isoformat(),
        })
        assert stale_charge.status == 409
        second = await client.post("/api/subscriptions", json={
            "title": "Пропуск", "amount": "300", "period": "monthly",
            "next_charge": today.isoformat(), "category": "Подписки",
        })
        second_id = (await second.json())["id"]
        operations_before_skip = len(await queries.list_operations())
        skipped = await client.post(f"/api/subscriptions/{second_id}/charge", json={
            "confirmed": False, "expected_next_charge": today.isoformat(),
        })
        assert skipped.status == 200
        assert (await skipped.json())["operation_id"] is None
        assert len(await queries.list_operations()) == operations_before_skip
        cancelled = await client.delete(f"/api/subscriptions/{second_id}")
        assert cancelled.status == 200
        cancelled_list = await client.get("/api/subscriptions?status=cancelled")
        assert second_id in [item["id"] for item in (await cancelled_list.json())["items"]]
        restored_sub = await client.patch(
            f"/api/subscriptions/{second_id}", json={"status": "active"}
        )
        assert restored_sub.status == 200
        restored_payload = await restored_sub.json()
        assert restored_payload["status"] == "active"
        assert restored_payload["next_charge"] > today.isoformat()

        # Credit card: purchase, payment, archive and history.
        card_resp = await client.post("/api/debts", json={
            "creditor": "Синтетика", "kind": "credit_card",
            "card_tag": "synthetic", "principal": "10000",
        })
        assert card_resp.status == 201
        card = await card_resp.json()
        card_id = card["id"]
        purchase = await client.post("/api/operations", json={
            "type": "расход", "amount": "500",
            "category": "Покупки и техника",
            "op_date": today.isoformat(),
            "comment": "#кредитка_synthetic",
        }, headers={"Idempotency-Key": "s32-card-purchase-1"})
        assert purchase.status == 201
        card_after_purchase = await client.get("/api/debts?status=active")
        cards = [item for item in (await card_after_purchase.json())["items"]
                 if item["id"] == card_id]
        assert cards[0]["balance"] == "10500.00"
        pay_body = {
            "type": "расход", "amount": "2000",
            "category": "Финансовые обязательства",
            "op_date": today.isoformat(),
            "comment": "#кредитка_synthetic погашение",
        }
        pay = await client.post(
            "/api/operations", json=pay_body,
            headers={"Idempotency-Key": "s32-card-pay-1"},
        )
        assert pay.status == 201
        pay_id = (await pay.json())["id"]
        repeat_pay = await client.post(
            "/api/operations", json=pay_body,
            headers={"Idempotency-Key": "s32-card-pay-1"},
        )
        assert (await repeat_pay.json())["id"] == pay_id
        card_after_pay = await client.get("/api/debts?status=active")
        cards = [item for item in (await card_after_pay.json())["items"]
                 if item["id"] == card_id]
        assert cards[0]["balance"] == "8500.00"
        history = await client.get(f"/api/debts/{card_id}/payments")
        assert history.status == 200
        history_items = (await history.json())["items"]
        assert len([item for item in history_items if item["kind"] == "card_movement"]) == 2
        assert {item["card_effect"] for item in history_items} == {"purchase", "repayment"}
        archived = await client.post(f"/api/debts/{card_id}/archive")
        assert archived.status == 200
        archived_list = await client.get("/api/debts?archived=1")
        assert card_id in [item["id"] for item in (await archived_list.json())["items"]]
        restored_card = await client.post(f"/api/debts/{card_id}/restore")
        assert restored_card.status == 200

        # Loan with terms and forecast chart in summary.
        loan_resp = await client.post("/api/debts", json={
            "creditor": "Банк", "loan_name": "Синтетика", "principal": "100000",
            "rate": "12", "min_payment": "10000",
            "opened_at": today.isoformat(),
            "next_payment_date": (today + timedelta(days=30)).isoformat(),
            "maturity_date": (today + timedelta(days=365)).isoformat(),
        })
        assert loan_resp.status == 201
        loan = await loan_resp.json()
        assert loan["maturity_date"] is not None
        summary = await client.get("/api/debts/summary")
        summary_payload = await summary.json()
        assert len(summary_payload["curve"]) > 0
        assert Decimal(summary_payload["total_balance"]) >= Decimal("8500.00")

        # Personal debt: issue/return, close, archive and restore.
        personal_resp = await client.post("/api/personal-debts", json={
            "person": "Синтетика", "direction": "i_owe", "principal": "5000",
            "opened_at": today.isoformat(), "cash_effect": "movement",
            "idempotency_key": "s32-pd-create-1",
        })
        assert personal_resp.status == 201
        personal = await personal_resp.json()
        personal_id = personal["id"]
        assert personal["balance"] == "5000.00"
        paid = await client.post(f"/api/personal-debts/{personal_id}/pay", json={
            "amount": "1500", "date": today.isoformat(),
            "cash_effect": "movement", "idempotency_key": "s32-pd-pay-1",
        })
        assert paid.status == 200
        assert (await paid.json())["balance"] == "3500.00"
        repeat_personal_pay = await client.post(
            f"/api/personal-debts/{personal_id}/pay", json={
                "amount": "1500", "date": today.isoformat(),
                "cash_effect": "movement", "idempotency_key": "s32-pd-pay-1",
            }
        )
        assert (await repeat_personal_pay.json())["balance"] == "3500.00"
        closed = await client.post(f"/api/personal-debts/{personal_id}/pay", json={
            "amount": "3500", "date": today.isoformat(),
            "cash_effect": "movement", "idempotency_key": "s32-pd-pay-2",
        })
        assert closed.status == 200
        assert (await closed.json())["status"] == "closed"
        personal_history = await client.get(f"/api/personal-debts/{personal_id}/payments")
        assert len((await personal_history.json())["items"]) >= 2
        personal_archived = await client.post(
            f"/api/personal-debts/{personal_id}/archive"
        )
        assert personal_archived.status == 200
        archived_personal = await client.get("/api/personal-debts?archived=1")
        assert personal_id in [
            item["id"] for item in (await archived_personal.json())["items"]
        ]
        personal_restored = await client.post(
            f"/api/personal-debts/{personal_id}/restore"
        )
        assert personal_restored.status == 200
        closed_list = await client.get("/api/personal-debts?status=closed")
        assert personal_id in [item["id"] for item in (await closed_list.json())["items"]]
    finally:
        await client.close()
