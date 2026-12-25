import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.server import create_app
from finance_bot.core import dates as date_utils
from finance_bot.database import connection, queries
from finance_bot.services import mcp_operations

TODAY = date(2026, 9, 21)
KEY = "test-key-0001"


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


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
    needs_review: bool = False,
    transfer_direction: str | None = None,
) -> int:
    return await queries.insert_operation(
        op_date, type_, Decimal(amount), category, comment, None,
        "mcp-test", needs_review, transfer_direction,
    )


async def _idempotency_rows() -> list[dict]:
    return await connection.get_pool().fetch(
        "SELECT * FROM api_idempotency ORDER BY key"
    )


async def test_same_key_and_body_replays_create_without_second_write(
    sqlite_database, today
):
    first = await mcp_operations.create(
        _expense(comment="обед"), idempotency_key=KEY
    )
    second = await mcp_operations.create(
        _expense(comment="обед"), idempotency_key=KEY
    )

    assert first["created"] is True
    assert first["replayed"] is False
    assert second["created"] is True
    assert second["replayed"] is True
    assert second["operation"] == first["operation"]
    assert len(await queries.list_operations()) == 1

    rows = await _idempotency_rows()
    assert [row["key"] for row in rows] == [
        f"mcp:finance_create_operation:{KEY}"
    ]
    stored = await queries.get_idempotent_response(rows[0]["key"])
    assert stored is not None
    status, payload = stored
    assert status == 200
    assert set(payload) == {"fingerprint", "result"}
    assert len(payload["fingerprint"]) == 64
    int(payload["fingerprint"], 16)
    assert payload["result"]["operation"]["id"] == first["operation"]["id"]
    assert payload["result"]["replayed"] is False


async def test_same_key_different_body_conflicts_without_write(
    sqlite_database, today
):
    first = await mcp_operations.create(
        _expense(amount="100"), idempotency_key=KEY
    )
    assert first["created"] is True

    second = await mcp_operations.create(
        _expense(amount="150"), idempotency_key=KEY
    )

    assert second == {"error": "idempotency_conflict"}
    rows = await queries.list_operations()
    assert len(rows) == 1
    assert rows[0]["amount"] == Decimal("100.00")


async def test_validation_failure_does_not_consume_key(sqlite_database, today):
    failed = await mcp_operations.create(
        _expense(category="Неизвестная"), idempotency_key=KEY
    )
    assert failed["error"] == "invalid_tool_request"
    assert await _idempotency_rows() == []

    created = await mcp_operations.create(
        _expense(category="Еда дома"), idempotency_key=KEY
    )
    assert created["created"] is True
    assert created["replayed"] is False
    assert len(await queries.list_operations()) == 1


@pytest.mark.parametrize(
    "key",
    [
        "a" * 8,
        "a" * 100,
        "Az09._:-",
        "a" * 7,
        "a" * 101,
        "with space",
        "ключ-12345678",
        "",
        None,
        12345678,
        True,
        ["a" * 8],
    ],
)
async def test_idempotency_key_format(sqlite_database, today, key):
    result = await mcp_operations.create(
        _expense(comment=key), idempotency_key=key
    )
    if isinstance(key, str) and 8 <= len(key) <= 100 and all(
        character.isascii() and (character.isalnum() or character in "._:-")
        for character in key
    ):
        assert result["created"] is True
        assert len(await _idempotency_rows()) == 1
    else:
        assert result["error"] == "invalid_tool_request"
        assert "idempotency_key" in result["detail"]
        assert await queries.list_operations() == []
        assert await _idempotency_rows() == []


async def test_missing_idempotency_key_is_invalid(sqlite_database, today):
    result = await mcp_operations.create(_expense())
    assert result["error"] == "invalid_tool_request"
    assert "idempotency_key" in result["detail"]
    assert await queries.list_operations() == []


async def test_invalid_key_on_every_write_operation(sqlite_database, today):
    op_id = await _insert()
    calls = [
        mcp_operations.create(_expense(), idempotency_key="short"),
        mcp_operations.update(
            op_id, {"amount": "200"}, idempotency_key="short"
        ),
        mcp_operations.confirm(op_id, idempotency_key="short"),
        mcp_operations.delete(op_id, confirm=True, idempotency_key="short"),
        mcp_operations.restore(op_id, idempotency_key="short"),
    ]
    results = await asyncio.gather(*calls)
    for result in results:
        assert result["error"] == "invalid_tool_request"
    assert await _idempotency_rows() == []


async def test_dry_run_does_not_store_key(sqlite_database, today):
    preview = await mcp_operations.create(
        _expense(comment="черновик"), idempotency_key=KEY, dry_run=True
    )
    assert preview["dry_run"] is True
    assert await _idempotency_rows() == []
    assert await queries.list_operations() == []

    created = await mcp_operations.create(
        _expense(comment="черновик"), idempotency_key=KEY
    )
    assert created["created"] is True
    assert created["replayed"] is False

    op_id = created["operation"]["id"]
    preview_update = await mcp_operations.update(
        op_id, {"amount": "777"}, idempotency_key=KEY + "-upd", dry_run=True
    )
    assert preview_update["dry_run"] is True
    assert len(await _idempotency_rows()) == 1
    updated = await mcp_operations.update(
        op_id, {"amount": "777"}, idempotency_key=KEY + "-upd"
    )
    assert updated["updated"] is True


async def test_dry_run_with_invalid_key_is_rejected(sqlite_database, today):
    result = await mcp_operations.create(
        _expense(), idempotency_key="bad", dry_run=True
    )
    assert result["error"] == "invalid_tool_request"
    assert await _idempotency_rows() == []


async def test_expired_key_allows_new_write(sqlite_database, today, monkeypatch):
    first = await mcp_operations.create(
        _expense(amount="100"), idempotency_key=KEY
    )
    full_key = f"mcp:finance_create_operation:{KEY}"
    row = await connection.get_pool().fetchrow(
        "SELECT created_at FROM api_idempotency WHERE key = ?", full_key
    )
    created_at = datetime.fromisoformat(row["created_at"])
    await connection.get_pool().execute(
        "UPDATE api_idempotency SET created_at = ? WHERE key = ?",
        (created_at - timedelta(hours=25)).isoformat(),
        full_key,
    )
    monkeypatch.setattr(date_utils, "now_utc", lambda: created_at)

    # At 23 hours the key is still alive.
    await connection.get_pool().execute(
        "UPDATE api_idempotency SET created_at = ? WHERE key = ?",
        (created_at - timedelta(hours=23)).isoformat(),
        full_key,
    )
    alive = await mcp_operations.create(
        _expense(amount="100"), idempotency_key=KEY
    )
    assert alive["replayed"] is True
    assert alive["operation"]["id"] == first["operation"]["id"]

    await connection.get_pool().execute(
        "UPDATE api_idempotency SET created_at = ? WHERE key = ?",
        (created_at - timedelta(hours=25)).isoformat(),
        full_key,
    )
    second = await mcp_operations.create(
        _expense(amount="150"), idempotency_key=KEY
    )
    assert second["created"] is True
    assert second["replayed"] is False
    assert second["operation"]["id"] != first["operation"]["id"]
    assert len(await queries.list_operations()) == 2
    rows = await _idempotency_rows()
    assert len(rows) == 1
    assert rows[0]["created_at"] == created_at.replace(
        microsecond=0
    ).isoformat()


async def test_tma_and_mcp_keys_are_separate(sqlite_database, today):
    client = TestClient(TestServer(create_app(AllowAuthenticator())))
    await client.start_server()
    try:
        body = _expense(amount="100", comment="tma")
        first = await client.post(
            "/api/operations",
            json=body,
            headers={"Idempotency-Key": "shared-1"},
        )
        repeated = await client.post(
            "/api/operations",
            json=body,
            headers={"Idempotency-Key": "shared-1"},
        )
        assert first.status == 201
        assert await repeated.json() == await first.json()
    finally:
        await client.close()

    mcp = await mcp_operations.create(
        _expense(amount="250", comment="mcp"), idempotency_key="shared-1"
    )
    assert mcp["created"] is True
    assert mcp["replayed"] is False

    rows = await _idempotency_rows()
    assert [row["key"] for row in rows] == [
        "mcp:finance_create_operation:shared-1",
        "shared-1",
    ]
    _, tma_payload = await queries.get_idempotent_response("shared-1")
    assert "fingerprint" not in tma_payload
    assert tma_payload["source"] == "tma-ручной"
    _, mcp_payload = await queries.get_idempotent_response(
        "mcp:finance_create_operation:shared-1"
    )
    assert set(mcp_payload) == {"fingerprint", "result"}
    assert mcp_payload["result"]["operation"]["source"] == "mcp"
    assert len(await queries.list_operations()) == 2


def test_fingerprint_is_canonical_and_ignores_excluded_fields():
    first = {
        "type": "расход",
        "amount": "100",
        "nested": {"b": 2, "a": 1},
        "idempotency_key": "key-00001",
        "dry_run": True,
    }
    second = {
        "nested": {"a": 1, "b": 2},
        "amount": "100",
        "type": "расход",
    }
    value = mcp_operations._fingerprint(first)
    assert value == mcp_operations._fingerprint(second)
    assert len(value) == 64
    int(value, 16)
    assert value != mcp_operations._fingerprint({"amount": "101"})


async def test_stored_fingerprint_matches_canonical_arguments(
    sqlite_database, today
):
    arguments = _expense(comment="отпечаток")
    await mcp_operations.create(arguments, idempotency_key=KEY)
    full_key = f"mcp:finance_create_operation:{KEY}"
    _, payload = await queries.get_idempotent_response(full_key)
    assert payload["fingerprint"] == mcp_operations._fingerprint(arguments)


async def test_failed_data_write_leaves_no_key(sqlite_database, today):
    failed = await mcp_operations.create(
        _expense(comment="#кредитка_нет"), idempotency_key=KEY
    )
    assert failed["error"] == "card_not_found"
    assert await _idempotency_rows() == []
    assert await queries.list_operations() == []

    created = await mcp_operations.create(
        _expense(comment="обычная"), idempotency_key=KEY
    )
    assert created["created"] is True


async def test_unexpected_exception_leaves_no_key_and_reraises(
    sqlite_database, today, monkeypatch
):
    async def broken(**_fields):
        raise RuntimeError("сбой записи")

    monkeypatch.setattr(
        mcp_operations.operation_service, "create_operation", broken
    )
    with pytest.raises(RuntimeError):
        await mcp_operations.create(_expense(), idempotency_key=KEY)
    assert await _idempotency_rows() == []
    assert await queries.list_operations() == []


async def test_error_responses_do_not_store_key(sqlite_database, today):
    first = await mcp_operations.create(
        _expense(comment="первый"), idempotency_key="key-dup-01"
    )
    duplicate = await mcp_operations.create(
        _expense(comment="второй"), idempotency_key="key-dup-02"
    )
    assert duplicate["error"] == "possible_duplicate"
    assert duplicate["duplicate_id"] == first["operation"]["id"]

    op_id = await _insert(amount="100")
    confirmation = await mcp_operations.delete(
        op_id, idempotency_key="key-del-01"
    )
    assert confirmation["error"] == "confirmation_required"

    conflict = await mcp_operations.update(
        op_id,
        {"amount": "150"},
        expected={"amount": "999"},
        idempotency_key="key-upd-01",
    )
    assert conflict == {"error": "conflict"}

    missing = await mcp_operations.confirm(
        999999, idempotency_key="key-cnf-01"
    )
    assert missing["error"] == "not_found"

    keys = [
        row["key"] for row in await _idempotency_rows()
    ]
    assert keys == ["mcp:finance_create_operation:key-dup-01"]


async def test_replay_applies_to_update_confirm_delete_restore(
    sqlite_database, today
):
    op_id = await _insert(amount="100", needs_review=True)
    updated = await mcp_operations.update(
        op_id, {"amount": "200"}, idempotency_key="key-update-1"
    )
    assert updated["updated"] is True
    replayed_update = await mcp_operations.update(
        op_id, {"amount": "200"}, idempotency_key="key-update-1"
    )
    assert replayed_update["updated"] is True
    assert replayed_update["replayed"] is True
    assert replayed_update["operation"] == updated["operation"]
    conflict_update = await mcp_operations.update(
        op_id, {"amount": "300"}, idempotency_key="key-update-1"
    )
    assert conflict_update == {"error": "idempotency_conflict"}
    assert (await queries.get_operation(op_id))["amount"] == Decimal("200.00")

    confirm_id = await _insert(needs_review=True)
    confirmed = await mcp_operations.confirm(
        confirm_id, idempotency_key="key-confirm-1"
    )
    assert confirmed["confirmed"] is True
    replayed_confirm = await mcp_operations.confirm(
        confirm_id, idempotency_key="key-confirm-1"
    )
    assert replayed_confirm["confirmed"] is True
    assert replayed_confirm["replayed"] is True
    assert replayed_confirm["operation"] == confirmed["operation"]

    deleted = await mcp_operations.delete(
        op_id, confirm=True, idempotency_key="key-delete-1"
    )
    assert deleted == {"deleted": True, "id": op_id}
    replayed_delete = await mcp_operations.delete(
        op_id, confirm=True, idempotency_key="key-delete-1"
    )
    assert replayed_delete == {
        "deleted": True, "id": op_id, "replayed": True
    }
    assert await queries.get_operation(op_id) is None

    restored = await mcp_operations.restore(
        op_id, idempotency_key="key-restore-1"
    )
    assert restored["restored"] is True
    replayed_restore = await mcp_operations.restore(
        op_id, idempotency_key="key-restore-1"
    )
    assert replayed_restore["restored"] is True
    assert replayed_restore["replayed"] is True
    assert replayed_restore["operation"] == restored["operation"]
    assert len(await queries.list_operations()) == 2


async def test_same_key_different_tools_do_not_conflict(
    sqlite_database, today
):
    created = await mcp_operations.create(
        _expense(comment="общий ключ"), idempotency_key="shared-op-key"
    )
    assert created["created"] is True
    op_id = created["operation"]["id"]
    deleted = await mcp_operations.delete(
        op_id, confirm=True, idempotency_key="shared-op-key"
    )
    assert deleted == {"deleted": True, "id": op_id}
    rows = await _idempotency_rows()
    assert [row["key"] for row in rows] == [
        "mcp:finance_create_operation:shared-op-key",
        "mcp:finance_delete_operation:shared-op-key",
    ]
    assert len(await queries.list_operations()) == 0


async def test_card_purchase_replay_moves_debt_once(sqlite_database, today):
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    first = await mcp_operations.create(
        _expense(amount="500", comment="#кредитка_альфа"),
        idempotency_key="key-card-01",
    )
    second = await mcp_operations.create(
        _expense(amount="500", comment="#кредитка_альфа"),
        idempotency_key="key-card-01",
    )
    assert first["created"] is True
    assert second["replayed"] is True
    assert second["operation"]["id"] == first["operation"]["id"]
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("500.00")
    movements = await connection.get_pool().fetch("SELECT * FROM card_movements")
    assert len(movements) == 1
    assert len(await queries.list_operations()) == 1


async def test_concurrent_identical_calls_create_one_row(
    sqlite_database, today
):
    results = await asyncio.gather(
        mcp_operations.create(
            _expense(comment="параллельно"), idempotency_key=KEY
        ),
        mcp_operations.create(
            _expense(comment="параллельно"), idempotency_key=KEY
        ),
    )
    assert sorted(result["replayed"] for result in results) == [False, True]
    assert results[0]["operation"]["id"] == results[1]["operation"]["id"]
    assert len(await queries.list_operations()) == 1
    rows = await _idempotency_rows()
    assert len(rows) == 1
    assert rows[0]["status"] == 200


async def test_internal_locks_are_cleaned_up(sqlite_database, today):
    await mcp_operations.create(_expense(), idempotency_key=KEY)
    assert mcp_operations._key_locks == {}


async def test_create_rejects_non_object_payload(sqlite_database, today):
    result = await mcp_operations.create(["not", "object"], idempotency_key=KEY)
    assert result["error"] == "invalid_tool_request"
    assert await _idempotency_rows() == []


async def test_occupied_key_race_returns_conflict_or_replay(
    sqlite_database, today, monkeypatch
):
    async def occupied(_key):
        return False

    monkeypatch.setattr(queries, "reserve_idempotency_key", occupied)
    blocked = await mcp_operations.create(_expense(), idempotency_key=KEY)
    assert blocked == {"error": "idempotency_conflict"}

    fingerprint = mcp_operations._fingerprint(_expense())
    result = {
        "created": True,
        "operation": {"id": 7},
        "replayed": False,
    }
    calls = []

    async def transient(_key):
        calls.append(_key)
        if len(calls) == 1:
            return None
        return 200, {"fingerprint": fingerprint, "result": result}

    monkeypatch.setattr(queries, "get_idempotent_response", transient)
    replayed = await mcp_operations.create(_expense(), idempotency_key=KEY)
    assert replayed == {**result, "replayed": True}


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
async def test_failure_after_insert_rolls_back_operation_and_key(
    sqlite_database, today, monkeypatch, error_type
):
    async def fail_complete(*_args):
        raise error_type("сбой после вставки")

    with monkeypatch.context() as patch:
        patch.setattr(
            queries, "complete_idempotency_response", fail_complete
        )
        with pytest.raises(error_type):
            await mcp_operations.create(
                _expense(comment="атомарно"), idempotency_key=KEY
            )

    assert await queries.list_operations() == []
    assert await _idempotency_rows() == []

    retry = await mcp_operations.create(
        _expense(comment="атомарно"), idempotency_key=KEY
    )
    assert retry["created"] is True
    assert retry["replayed"] is False
    assert len(await queries.list_operations()) == 1
    rows = await _idempotency_rows()
    assert len(rows) == 1
    assert rows[0]["status"] == 200


async def test_failure_after_card_purchase_rolls_back_debt_and_key(
    sqlite_database, today, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Альфа", principal=Decimal("0"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="альфа",
    )
    payload = _expense(amount="500", comment="#кредитка_альфа")

    async def fail_complete(*_args):
        raise RuntimeError("сбой после карты")

    with monkeypatch.context() as patch:
        patch.setattr(
            queries, "complete_idempotency_response", fail_complete
        )
        with pytest.raises(RuntimeError):
            await mcp_operations.create(
                payload, idempotency_key="key-card-fail"
            )

    assert await queries.list_operations() == []
    assert await _idempotency_rows() == []
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("0.00")
    movements = await connection.get_pool().fetch("SELECT * FROM card_movements")
    assert movements == []

    retry = await mcp_operations.create(
        payload, idempotency_key="key-card-fail"
    )
    assert retry["created"] is True
    assert retry["replayed"] is False
    assert (await queries.get_debt(card["id"]))["balance"] == Decimal("500.00")
    movements = await connection.get_pool().fetch("SELECT * FROM card_movements")
    assert len(movements) == 1
    assert len(await queries.list_operations()) == 1
    assert len(await _idempotency_rows()) == 1


async def test_crash_after_reservation_does_not_poison_key(
    sqlite_database, today, monkeypatch
):
    reserve = queries.reserve_idempotency_key

    async def crash_after_reserve(key):
        await reserve(key)
        raise RuntimeError("обрыв после резерва")

    monkeypatch.setattr(
        queries, "reserve_idempotency_key", crash_after_reserve
    )
    with pytest.raises(RuntimeError):
        await mcp_operations.create(
            _expense(comment="резерв"), idempotency_key=KEY
        )
    assert await _idempotency_rows() == []
    assert await queries.list_operations() == []

    monkeypatch.setattr(queries, "reserve_idempotency_key", reserve)
    retry = await mcp_operations.create(
        _expense(comment="резерв"), idempotency_key=KEY
    )
    assert retry["created"] is True
    assert retry["replayed"] is False
    assert len(await queries.list_operations()) == 1
    rows = await _idempotency_rows()
    assert len(rows) == 1
    assert rows[0]["status"] == 200


def test_fingerprint_rejects_non_json_values():
    value = mcp_operations._fingerprint({
        "none": None,
        "flag": True,
        "count": 1,
        "ratio": 1.5,
        "text": "x",
        "items": [None, {"nested": ["ok"]}],
    })
    assert len(value) == 64
    with pytest.raises(ValueError):
        mcp_operations._fingerprint({"amount": Decimal("10.00")})
    with pytest.raises(ValueError):
        mcp_operations._fingerprint({"items": [object()]})
    with pytest.raises(ValueError):
        mcp_operations._fingerprint({"nested": {1: "x"}})
    with pytest.raises(ValueError):
        mcp_operations._fingerprint({"amount": ("100",)})
    for number in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            mcp_operations._fingerprint({"amount": number})


async def test_fingerprint_value_error_maps_to_invalid_tool_request(
    sqlite_database, today, monkeypatch
):
    def reject(_arguments):
        raise ValueError("не JSON-примитив")

    monkeypatch.setattr(mcp_operations, "_fingerprint", reject)
    result = await mcp_operations.create(_expense(), idempotency_key=KEY)
    assert result == {
        "error": "invalid_tool_request",
        "detail": "не JSON-примитив",
    }
    assert await queries.list_operations() == []
    assert await _idempotency_rows() == []
