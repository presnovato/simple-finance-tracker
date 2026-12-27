import itertools
from datetime import date, datetime
from decimal import Decimal

import pytest
import pytz
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.config import TIMEZONE
from finance_bot.core import dates as date_utils
from finance_bot.database import connection, queries
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations

TODAY = date(2026, 9, 21)
_key_counter = itertools.count(1)


def _key() -> str:
    return f"test-key-{next(_key_counter)}"


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


class FakeBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, *args, **kwargs):
        self.messages.append((args, kwargs))


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    return TODAY


def _expense(**overrides):
    payload = {
        "type": "расход",
        "amount": "100.00",
        "category": "Еда дома",
        "op_date": "2026-09-21",
    }
    payload.update(overrides)
    return payload


async def _insert(
    op_date: date = TODAY,
    type_: str = "расход",
    amount: str = "100",
    *,
    category: str | None = "Еда дома",
    comment: str | None = None,
    account: str | None = None,
    needs_review: bool = False,
    transfer_direction: str | None = None,
) -> int:
    return await queries.insert_operation(
        op_date, type_, Decimal(amount), category, comment, account,
        "mcp-test", needs_review, transfer_direction,
    )


async def _loan_payment(
    *, op_date: date = TODAY, amount: str = "100", principal: str = "75"
) -> tuple[dict, int]:
    debt = await queries.insert_debt(
        creditor="Банк", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None,
    )
    operation_id = await _insert(
        op_date, amount=amount, category="Финансовые обязательства",
        comment="Платёж по кредиту",
    )
    await queries.record_debt_payment(
        debt["id"], operation_id, op_date, Decimal(amount),
        principal_amount=Decimal(principal),
    )
    return debt, operation_id


async def _card(tag: str = "альфа") -> dict:
    return await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag=tag,
    )


async def _table_rows(*tables: str) -> dict:
    pool = connection.get_pool()
    result = {}
    for table in tables:
        result[table] = await pool.fetch(f"SELECT * FROM {table} ORDER BY 1")
    return result


async def test_create_matches_tma_route_except_source(
    sqlite_database, monkeypatch, today
):
    monkeypatch.setattr(
        "finance_bot.api.routes.operations.effective_today", lambda: TODAY
    )
    payload = _expense(comment="рынок")
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        response = await client.post("/api/operations", json=payload)
        route_payload = await response.json()
    finally:
        await client.close()
    assert response.status == 201

    result = await mcp_operations.create(payload, allow_duplicate=True, idempotency_key=_key())
    assert result["created"] is True
    operation = result["operation"]
    assert operation["source"] == "mcp"
    assert route_payload["source"] == "tma-ручной"
    for value in (operation, route_payload):
        value.pop("id")
        value.pop("created_at")
        value.pop("source")
    assert operation == route_payload


@pytest.mark.parametrize(
    "amount", ["0", "-1", 10000000000, 10.5, True, "abc", "NaN"]
)
async def test_create_rejects_invalid_amount(sqlite_database, today, amount):
    result = await mcp_operations.create(_expense(amount=amount), idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert "detail" in result
    assert await queries.list_operations() == []


async def test_create_rounds_amount_to_kopecks(sqlite_database, today):
    result = await mcp_operations.create(_expense(amount="10.005"), idempotency_key=_key())
    assert result["created"] is True
    assert result["operation"]["amount"] == "10.01"
    stored = await queries.get_operation(result["operation"]["id"])
    assert stored["amount"] == Decimal("10.01")


@pytest.mark.parametrize(
    "op_date", ["2026-02-30", "2026-2-3", "", "2026-09-22"]
)
async def test_create_rejects_bad_and_future_dates(
    sqlite_database, today, op_date
):
    result = await mcp_operations.create(_expense(op_date=op_date), idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert await queries.list_operations() == []


async def test_create_defaults_to_effective_today(sqlite_database, today):
    payload = _expense()
    payload.pop("op_date")
    result = await mcp_operations.create(payload, idempotency_key=_key())
    assert result["created"] is True
    assert result["operation"]["op_date"] == TODAY.isoformat()


async def test_day_boundary_uses_effective_today(sqlite_database, monkeypatch):
    tz = pytz.timezone(TIMEZONE)
    before_boundary = tz.localize(datetime(2026, 9, 18, 2, 59))
    monkeypatch.setattr(date_utils, "now_local", lambda: before_boundary)
    yesterday_ok = await mcp_operations.create(
        _expense(op_date="2026-09-17"),
        idempotency_key=_key(),
    )
    today_rejected = await mcp_operations.create(
        _expense(op_date="2026-09-18"),
        idempotency_key=_key(),
    )
    assert yesterday_ok["created"] is True
    assert today_rejected["error"] == "invalid_tool_request"

    after_boundary = tz.localize(datetime(2026, 9, 18, 3, 0))
    monkeypatch.setattr(date_utils, "now_local", lambda: after_boundary)
    today_ok = await mcp_operations.create(
        _expense(op_date="2026-09-18", amount="101"),
        idempotency_key=_key(),
    )
    assert today_ok["created"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "Зарплата"},
        {"category": "Продукты"},
        {"type": "перевод", "category": "Еда дома", "transfer_direction": "out"},
        {"type": "перевод"},
        {"transfer_direction": "out"},
        {"type": "доход", "category": "Еда дома"},
        {"type": "доход", "category": "Неизвестно"},
    ],
)
async def test_create_rejects_bad_categories_and_directions(
    sqlite_database, today, overrides
):
    result = await mcp_operations.create(_expense(**overrides), idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert await queries.list_operations() == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"comment": "x" * 501},
        {"account": "x" * 101},
        {"comment": 123},
        {"category": "x" * 101},
    ],
)
async def test_create_rejects_limit_violations(
    sqlite_database, today, overrides
):
    result = await mcp_operations.create(_expense(**overrides), idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert await queries.list_operations() == []


async def test_create_accepts_limit_boundaries(sqlite_database, today):
    result = await mcp_operations.create(
        _expense(comment="x" * 500, account="a" * 100),
        idempotency_key=_key(),
    )
    assert result["created"] is True
    assert result["operation"]["comment"] == "x" * 500
    assert result["operation"]["account"] == "a" * 100


async def test_duplicate_returns_candidate_and_allow_duplicate_creates(
    sqlite_database, today
):
    first = await mcp_operations.create(_expense(comment="первый"), idempotency_key=_key())
    assert first["created"] is True
    second = await mcp_operations.create(_expense(comment="второй"), idempotency_key=_key())
    assert second["error"] == "possible_duplicate"
    assert second["duplicate_id"] == first["operation"]["id"]
    assert second["duplicate"]["id"] == first["operation"]["id"]
    assert second["duplicate"]["amount"] == "100.00"
    assert len(await queries.list_operations()) == 1

    third = await mcp_operations.create(
        _expense(comment="третий"), allow_duplicate=True,
        idempotency_key=_key(),
    )
    assert third["created"] is True
    assert len(await queries.list_operations()) == 2


async def test_dry_run_checks_duplicates_without_writing(
    sqlite_database, today
):
    first = await mcp_operations.create(_expense(comment="первый"), idempotency_key=_key())
    duplicate_dry = await mcp_operations.create(
        _expense(comment="второй"), dry_run=True,
        idempotency_key=_key(),
    )
    assert duplicate_dry["error"] == "possible_duplicate"
    assert duplicate_dry["duplicate_id"] == first["operation"]["id"]
    allowed_dry = await mcp_operations.create(
        _expense(comment="второй"), dry_run=True, allow_duplicate=True,
        idempotency_key=_key(),
    )
    assert allowed_dry["dry_run"] is True
    assert allowed_dry["created"] is False
    assert len(await queries.list_operations()) == 1


async def test_card_purchase_moves_debt_once(sqlite_database, today):
    card = await _card()
    result = await mcp_operations.create(
        _expense(amount="500", comment="#кредитка_альфа"),
        idempotency_key=_key(),
    )
    assert result["created"] is True
    operation = result["operation"]
    assert operation["source"] == "mcp"
    assert operation["type"] == "расход"
    assert operation["card_effect"] == "purchase"
    assert operation["card_tag"] == "альфа"
    debt = await queries.get_debt(card["id"])
    assert debt["balance"] == Decimal("500.00")
    movements = await connection.get_pool().fetch("SELECT * FROM card_movements")
    assert len(movements) == 1


async def test_card_unknown_tag_and_bad_combination(sqlite_database, today):
    await _card()
    missing = await mcp_operations.create(
        _expense(amount="50", comment="#кредитка_втб"),
        idempotency_key=_key(),
    )
    assert missing["error"] == "card_not_found"
    bad = await mcp_operations.create(
        _expense(amount="50", comment="Погашение #кредитка_альфа"),
        idempotency_key=_key(),
    )
    assert bad["error"] == "debt_rule_violation"
    bad_purchase = await mcp_operations.create(
        _expense(
            type="доход", category="Зарплата", amount="50",
            comment="#кредитка_альфа",
        ),
        idempotency_key=_key(),
    )
    assert bad_purchase["error"] == "debt_rule_violation"
    assert await queries.list_operations() == []


async def test_dry_run_card_validates_and_writes_nothing(
    sqlite_database, today
):
    card = await _card()
    before = await _table_rows("operations", "debts", "card_movements")
    preview = await mcp_operations.create(
        _expense(amount="300", comment="#кредитка_альфа"), dry_run=True,
        idempotency_key=_key(),
    )
    assert preview["dry_run"] is True
    assert preview["operation"]["type"] == "расход"
    assert preview["operation"]["category"] == "Еда дома"
    assert preview["operation"]["account"] is None
    assert await _table_rows("operations", "debts", "card_movements") == before

    missing = await mcp_operations.create(
        _expense(amount="50", comment="#кредитка_втб"), dry_run=True,
        idempotency_key=_key(),
    )
    assert missing["error"] == "card_not_found"
    bad = await mcp_operations.create(
        _expense(amount="50", comment="Погашение #кредитка_альфа"),
        dry_run=True,
        idempotency_key=_key(),
    )
    assert bad["error"] == "debt_rule_violation"

    created = await mcp_operations.create(
        _expense(amount="300", comment="#кредитка_альфа"),
        idempotency_key=_key(),
    )
    assert created["created"] is True
    before_repay = await _table_rows("operations", "debts", "card_movements")
    repay_preview = await mcp_operations.create(
        {
            "type": "перевод",
            "amount": "100",
            "transfer_direction": "out",
            "comment": "Погашение #кредитка_альфа",
            "op_date": "2026-09-21",
        },
        dry_run=True,
        idempotency_key=_key(),
    )
    assert repay_preview["operation"]["type"] == "расход"
    assert repay_preview["operation"]["category"] == "Финансовые обязательства"
    assert repay_preview["operation"]["card_effect"] == "repayment"
    assert repay_preview["operation"]["transfer_direction"] is None
    too_much = await mcp_operations.create(
        {
            "type": "перевод",
            "amount": "500",
            "transfer_direction": "out",
            "comment": "Погашение #кредитка_альфа",
            "op_date": "2026-09-21",
        },
        dry_run=True,
        idempotency_key=_key(),
    )
    assert too_much["error"] == "debt_rule_violation"
    assert await _table_rows("operations", "debts", "card_movements") == before_repay
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("300.00")


async def test_update_changes_fields_and_review_flag(sqlite_database, today):
    op_id = await _insert(
        amount="100", comment="старый", needs_review=True
    )
    result = await mcp_operations.update(
        op_id,
        {
            "amount": "250.50",
            "comment": " новый ",
            "op_date": "2026-09-20",
            "account": "Карта",
            "category": "Транспорт",
        },
        idempotency_key=_key(),
    )
    assert result["updated"] is True
    operation = result["operation"]
    assert operation["amount"] == "250.50"
    assert operation["comment"] == "новый"
    assert operation["op_date"] == "2026-09-20"
    assert operation["account"] == "Карта"
    assert operation["category"] == "Транспорт"
    assert operation["needs_review"] is False

    note_id = await _insert(amount="200", needs_review=True)
    noted = await mcp_operations.update(note_id, {"note": "пометка"}, idempotency_key=_key())
    assert noted["updated"] is True
    assert noted["operation"]["needs_review"] is True


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "Зарплата"},
        {"category": "Продукты"},
        {
            "op_date": "2026-09-22",
        },
        {"unknown": 1},
        {},
        {"type": "доход"},
    ],
)
async def test_update_rejects_invalid_final_state(
    sqlite_database, today, changes
):
    op_id = await _insert(amount="100", comment="исходная")
    result = await mcp_operations.update(op_id, changes, idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    stored = await queries.get_operation(op_id)
    assert stored["amount"] == Decimal("100.00")
    assert stored["comment"] == "исходная"
    assert stored["category"] == "Еда дома"
    assert stored["type"] == "расход"


async def test_update_type_change_to_transfer_clears_category(
    sqlite_database, today
):
    op_id = await _insert(amount="100")
    result = await mcp_operations.update(
        op_id, {"type": "перевод", "category": "Еда дома"},
        idempotency_key=_key(),
    )
    assert result["updated"] is True
    assert result["operation"]["type"] == "перевод"
    assert result["operation"]["category"] is None
    assert result["operation"]["transfer_direction"] == "out"


async def test_update_transfer_to_expense_needs_category(
    sqlite_database, today
):
    op_id = await _insert(
        type_="перевод", category=None, transfer_direction="out"
    )
    missing = await mcp_operations.update(op_id, {"type": "расход"}, idempotency_key=_key())
    assert missing["error"] == "invalid_tool_request"
    fixed = await mcp_operations.update(
        op_id, {"type": "расход", "category": "Еда дома"},
        idempotency_key=_key(),
    )
    assert fixed["updated"] is True
    assert fixed["operation"]["category"] == "Еда дома"


async def test_update_missing_and_deleted_ids(sqlite_database, today):
    assert (await mcp_operations.update(999999, {"amount": "1"}, idempotency_key=_key()))["error"] == (
        "not_found"
    )
    assert (await mcp_operations.update(0, {"amount": "1"}, idempotency_key=_key()))["error"] == "not_found"
    assert (await mcp_operations.update(True, {"amount": "1"}, idempotency_key=_key()))["error"] == (
        "not_found"
    )
    op_id = await _insert(amount="100")
    await queries.soft_delete_operation(op_id)
    assert (await mcp_operations.update(op_id, {"amount": "1"}, idempotency_key=_key()))["error"] == (
        "not_found"
    )


async def test_update_expected_match_and_conflict(sqlite_database, today):
    op_id = await _insert(
        amount="100", comment="обед", needs_review=True
    )
    conflict = await mcp_operations.update(
        op_id,
        {"amount": "150"},
        expected={"amount": "999.00"},
        idempotency_key=_key(),
    )
    assert conflict == {"error": "conflict"}
    stored = await queries.get_operation(op_id)
    assert stored["amount"] == Decimal("100.00")
    assert stored["needs_review"] is True

    updated = await mcp_operations.update(
        op_id,
        {"amount": "150"},
        expected={
            "amount": "100.00",
            "op_date": "2026-09-21",
            "category": "Еда дома",
            "comment": "обед",
            "account": None,
            "note": None,
            "type": "расход",
            "transfer_direction": None,
        },
        idempotency_key=_key(),
    )
    assert updated["updated"] is True
    assert updated["operation"]["amount"] == "150.00"
    assert updated["operation"]["needs_review"] is False


@pytest.mark.parametrize(
    "expected",
    [
        ["amount"],
        {"unknown": "x"},
        {"amount": "abc"},
        {"amount": "NaN"},
        {"op_date": "2026-02-30"},
        {"transfer_direction": "sideways"},
        {"category": 123},
        {"type": "bogus"},
    ],
)
async def test_update_rejects_bad_expected(sqlite_database, today, expected):
    op_id = await _insert(amount="100")
    result = await mcp_operations.update(
        op_id, {"amount": "150"}, expected=expected,
        idempotency_key=_key(),
    )
    assert result["error"] == "invalid_tool_request"
    assert (await queries.get_operation(op_id))["amount"] == Decimal("100.00")


async def test_update_expected_transfer_direction_change(
    sqlite_database, today
):
    op_id = await _insert(
        type_="перевод", category=None, transfer_direction="out"
    )
    result = await mcp_operations.update(
        op_id,
        {"transfer_direction": "in", "type": "расход", "category": "Еда дома"},
        expected={"transfer_direction": "out"},
        idempotency_key=_key(),
    )
    assert result["updated"] is True
    assert result["operation"]["transfer_direction"] is None


async def test_update_loan_linked_type_and_amount_rules(
    sqlite_database, today
):
    debt, op_id = await _loan_payment()
    debt_before = (await queries.get_debt(debt["id"]))["balance"]
    type_change = await mcp_operations.update(op_id, {"type": "перевод"}, idempotency_key=_key())
    assert type_change["error"] == "debt_rule_violation"
    assert "detail" in type_change
    below = await mcp_operations.update(op_id, {"amount": "50"}, idempotency_key=_key())
    assert below["error"] == "debt_rule_violation"
    dry_below = await mcp_operations.update(
        op_id, {"amount": "50"}, dry_run=True,
        idempotency_key=_key(),
    )
    assert dry_below["error"] == "debt_rule_violation"
    stored = await queries.get_operation(op_id)
    assert stored["type"] == "расход"
    assert stored["amount"] == Decimal("100.00")
    assert (await queries.get_debt(debt["id"]))["balance"] == debt_before


async def test_update_dry_run_writes_nothing(sqlite_database, today):
    op_id = await _insert(amount="100", comment="исходная")
    before = await _table_rows(
        "operations", "debts", "debt_payments", "card_movements",
        "api_idempotency",
    )
    result = await mcp_operations.update(
        op_id, {"amount": "777", "comment": "черновик"}, dry_run=True,
        idempotency_key=_key(),
    )
    assert result["dry_run"] is True
    assert result["updated"] is False
    assert result["operation"]["amount"] == "777.00"
    assert result["operation"]["comment"] == "черновик"
    after = await _table_rows(
        "operations", "debts", "debt_payments", "card_movements",
        "api_idempotency",
    )
    assert after == before


async def test_confirm_operation_is_idempotent(sqlite_database):
    op_id = await _insert(needs_review=True)
    first = await mcp_operations.confirm(op_id, idempotency_key=_key())
    assert first["confirmed"] is True
    assert first["operation"]["needs_review"] is False
    second = await mcp_operations.confirm(op_id, idempotency_key=_key())
    assert second["confirmed"] is True
    assert second["operation"]["needs_review"] is False

    assert (await mcp_operations.confirm(999999, idempotency_key=_key()))["error"] == "not_found"
    assert (await mcp_operations.confirm(0, idempotency_key=_key()))["error"] == "not_found"
    deleted = await _insert(needs_review=True)
    await queries.soft_delete_operation(deleted)
    assert (await mcp_operations.confirm(deleted, idempotency_key=_key()))["error"] == "not_found"


async def test_delete_requires_confirm_and_reports_links(sqlite_database):
    _, op_id = await _loan_payment()
    for kwargs in ({"confirm": None}, {"confirm": False}, {"confirm": "true"}):
        preview = await mcp_operations.delete(op_id, **kwargs, idempotency_key=_key())
        assert preview["error"] == "confirmation_required"
        assert preview["operation"]["id"] == op_id
        assert preview["links"] == ["платёж по кредиту"]
        assert await queries.get_operation(op_id) is not None

    deleted = await mcp_operations.delete(op_id, confirm=True, idempotency_key=_key())
    assert deleted == {
        "deleted": True,
        "id": op_id,
        "links": ["платёж по кредиту"],
    }
    assert await queries.get_operation(op_id) is None
    assert (await queries.get_operation(op_id, include_deleted=True))[
        "deleted_at"
    ] is not None

    repeated = await mcp_operations.delete(op_id, confirm=True, idempotency_key=_key())
    assert repeated["deleted"] is True
    assert repeated["already_deleted"] is True
    assert (await mcp_operations.delete(999999, confirm=True, idempotency_key=_key()))["error"] == (
        "not_found"
    )
    assert (await mcp_operations.delete(0, confirm=True, idempotency_key=_key()))["error"] == "not_found"


async def test_delete_without_links_omits_links_field(sqlite_database):
    op_id = await _insert()
    preview = await mcp_operations.delete(op_id, idempotency_key=_key())
    assert preview["error"] == "confirmation_required"
    assert "links" not in preview
    deleted = await mcp_operations.delete(op_id, confirm=True, idempotency_key=_key())
    assert deleted == {"deleted": True, "id": op_id}
    assert "links" not in deleted


async def test_delete_card_debt_violation(sqlite_database, today):
    card = await _card()
    purchase, _ = await queries.post_card_operation(
        debt_id=card["id"], effect="purchase", amount=Decimal("3000"),
        op_date=TODAY, category="Еда дома", comment="#кредитка_альфа",
        source="test",
    )
    await queries.post_card_operation(
        debt_id=card["id"], effect="repayment", amount=Decimal("1000"),
        op_date=TODAY, category=None, comment="Погашение #кредитка_альфа",
        source="test",
    )
    result = await mcp_operations.delete(purchase["id"], confirm=True, idempotency_key=_key())
    assert result["error"] == "debt_rule_violation"
    assert await queries.get_operation(purchase["id"]) is not None


async def test_restore_deleted_operation_and_already_active(sqlite_database):
    op_id = await _insert()
    active = await mcp_operations.restore(op_id, idempotency_key=_key())
    assert active == {"restored": False, "already_active": True}

    await queries.soft_delete_operation(op_id)
    restored = await mcp_operations.restore(op_id, idempotency_key=_key())
    assert restored["restored"] is True
    assert restored["operation"]["id"] == op_id
    assert restored["operation"]["deleted_at"] is None
    assert await queries.get_operation(op_id) is not None

    assert (await mcp_operations.restore(999999, idempotency_key=_key()))["error"] == "not_found"
    assert (await mcp_operations.restore(0, idempotency_key=_key()))["error"] == "not_found"


async def test_restore_debt_rule_violation_and_missing(
    sqlite_database, monkeypatch
):
    op_id = await _insert()
    await queries.soft_delete_operation(op_id)

    async def fail(_op_id):
        raise queries.DebtPaymentError("нельзя восстановить")

    monkeypatch.setattr(queries, "restore_operation", fail)
    result = await mcp_operations.restore(op_id, idempotency_key=_key())
    assert result["error"] == "debt_rule_violation"

    async def missing(_op_id):
        return None

    monkeypatch.setattr(queries, "restore_operation", missing)
    assert (await mcp_operations.restore(op_id, idempotency_key=_key()))["error"] == "not_found"


async def test_dry_run_create_writes_nothing(sqlite_database, today):
    before = await _table_rows(
        "operations", "debts", "debt_payments", "card_movements",
        "api_idempotency",
    )
    result = await mcp_operations.create(
        _expense(amount="321.00", comment="предпросмотр"), dry_run=True,
        idempotency_key=_key(),
    )
    assert result["dry_run"] is True
    assert result["created"] is False
    preview = result["operation"]
    assert preview["amount"] == "321.00"
    assert preview["op_date"] == "2026-09-21"
    assert preview["source"] == "mcp"
    assert preview["needs_review"] is False
    assert "id" not in preview
    after = await _table_rows(
        "operations", "debts", "debt_payments", "card_movements",
        "api_idempotency",
    )
    assert after == before


async def test_new_expense_triggers_budget_check_and_income_does_not(
    sqlite_database, monkeypatch, today
):
    monkeypatch.setattr(budget_service, "effective_today", lambda: TODAY)
    await budget_service.save_settings(
        Decimal("1000"),
        [{"category": "Еда дома", "limit": Decimal("2000")}],
        today=TODAY,
    )
    bot = FakeBot()
    expense = await mcp_operations.create(
        _expense(amount="1100"), bot=bot,
        idempotency_key=_key(),
    )
    assert expense["created"] is True
    assert len(bot.messages) == 1
    assert "80%" in bot.messages[0][0][1]
    assert "100%" in bot.messages[0][0][1]

    income = await mcp_operations.create(
        {
            "type": "доход",
            "amount": "500",
            "category": "Зарплата",
            "op_date": "2026-09-21",
        },
        bot=bot,
        idempotency_key=_key(),
    )
    assert income["created"] is True
    assert len(bot.messages) == 1

    plain_second = await mcp_operations.create(
        _expense(amount="10"), dry_run=True, bot=bot,
        idempotency_key=_key(),
    )
    assert plain_second["dry_run"] is True
    assert len(bot.messages) == 1


async def test_update_maps_unexpected_value_error(
    sqlite_database, today, monkeypatch
):
    op_id = await _insert(amount="100")

    async def broken(_op_id, _fields, *, dry_run=False):
        raise ValueError("плохое значение")

    monkeypatch.setattr(queries, "patch_operation", broken)
    result = await mcp_operations.update(op_id, {"amount": "150"}, idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert result["detail"] == "плохое значение"


async def test_create_maps_unexpected_value_error(
    sqlite_database, today, monkeypatch
):
    async def broken(**_fields):
        raise ValueError("сбой создания")

    monkeypatch.setattr(
        mcp_operations.operation_service, "create_operation", broken
    )
    result = await mcp_operations.create(_expense(), idempotency_key=_key())
    assert result["error"] == "invalid_tool_request"
    assert result["detail"] == "сбой создания"


async def test_delete_returns_not_found_when_operation_disappears(
    sqlite_database, monkeypatch
):
    op_id = await _insert()

    async def gone(_op_id):
        return None

    monkeypatch.setattr(queries, "soft_delete_operation", gone)
    assert (await mcp_operations.delete(op_id, confirm=True, idempotency_key=_key()))["error"] == (
        "not_found"
    )


async def test_update_returns_not_found_when_operation_disappears(
    sqlite_database, today, monkeypatch
):
    op_id = await _insert(amount="100")

    async def gone(_op_id, _fields, *, dry_run=False):
        return None

    monkeypatch.setattr(queries, "patch_operation", gone)
    assert (await mcp_operations.update(op_id, {"amount": "150"}, idempotency_key=_key()))["error"] == (
        "not_found"
    )


async def test_create_does_not_call_notify_for_budget_bot_absence(
    sqlite_database, today
):
    result = await mcp_operations.create(_expense(), idempotency_key=_key())
    assert result["created"] is True
