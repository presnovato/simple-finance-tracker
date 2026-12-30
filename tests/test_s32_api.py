from datetime import date, timezone, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api.auth import TelegramInitDataAuthenticator
from finance_bot.api.routes import service as service_routes
from finance_bot.api.server import create_app
from finance_bot.core.dates import effective_today
from finance_bot.core.help import BOT_COMMANDS, HELP_TEXT
from finance_bot.database import connection, queries
from finance_bot.services import backup as backup_service
from finance_bot.services import llm
from finance_bot.services import scheduler


def signed_init_data(
    token: str, user_id: int, auth_date: int | None = None
) -> str:
    values = {
        "auth_date": str(auth_date or int(time.time())),
        "query_id": "s32-test-query",
        "user": json.dumps(
            {"id": user_id, "first_name": "Synthetic"},
            separators=(",", ":"),
        ),
    }
    check_string = "\n".join(
        f"{key}={values[key]}" for key in sorted(values)
    )
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(
        secret, check_string.encode(), hashlib.sha256
    ).hexdigest()
    return urlencode(values)


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "finance.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield tmp_path / "finance.db"
    finally:
        await connection.close_pool()


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


class FakeBot:
    def __init__(self) -> None:
        self.documents: list[SimpleNamespace] = []
        self.messages: list[tuple] = []

    async def send_document(
        self, chat_id, document, caption=None, **_kwargs
    ):
        self.documents.append(SimpleNamespace(
            chat_id=chat_id,
            filename=getattr(document, "filename", None),
            data=getattr(document, "data", None),
            path=getattr(document, "path", None),
            caption=caption,
        ))
        return SimpleNamespace(message_id=len(self.documents))

    async def send_message(self, chat_id, text, **_kwargs):
        self.messages.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.messages))


def _client(bot=None, authenticator=None):
    return TestClient(TestServer(create_app(
        authenticator=authenticator or AllowAuthenticator(), bot=bot
    )))


def _parsed(
    amount: str = "450",
    *,
    category: str | None = "Транспорт",
    op_date: date | None = None,
    type_: str = "расход",
    needs_review: bool = False,
    **extra,
):
    parsed = {
        "intent": "operation",
        "date": op_date or effective_today(),
        "type": type_,
        "amount": Decimal(amount),
        "category": category,
        "comment": "синтетика",
        "account": None,
        "transfer_direction": None,
        "card_tag": None,
        "card_effect": None,
        "needs_review": needs_review,
    }
    parsed.update(extra)
    return parsed


def _form(**fields):
    form = aiohttp.FormData()
    for key, value in fields.items():
        form.add_field(key, value)
    return form


def _multipart(
    data: bytes, filename: str, content_type: str, *,
    many: bool = False, force: bool = False,
):
    form = aiohttp.FormData()
    form.add_field("file", data, filename=filename, content_type=content_type)
    form.add_field("many", "1" if many else "0")
    form.add_field("force", "1" if force else "0")
    return form


# --- access control and auth ------------------------------------------------

@pytest.mark.parametrize(("method", "path"), [
    ("get", "/api/service/help"),
    ("get", "/api/settings/reminder"),
    ("put", "/api/settings/reminder"),
    ("post", "/api/export/send"),
    ("get", "/api/backup"),
    ("post", "/api/backup/send"),
    ("post", "/api/capture/text"),
    ("post", "/api/capture/file"),
    ("post", "/api/capture/batch/token"),
])
async def test_s32_routes_require_owner_auth(sqlite_database, method, path):
    bot = FakeBot()
    client = _client(bot=bot, authenticator=TelegramInitDataAuthenticator(
        "secret", 123, max_age_seconds=60
    ))
    await client.start_server()
    try:
        response = await getattr(client, method)(
            path, headers={"X-Telegram-Init-Data": ""}
        )
        assert response.status == 401
        assert bot.documents == []
        assert bot.messages == []
        assert await queries.list_operations() == []
    finally:
        await client.close()


async def test_s32_stale_init_data_and_foreign_user_have_no_side_effects(
    sqlite_database, tmp_path, monkeypatch
):
    bot = FakeBot()
    auth = TelegramInitDataAuthenticator("secret", 123, max_age_seconds=60)
    client = _client(bot=bot, authenticator=auth)
    await client.start_server()
    try:
        stale = signed_init_data("secret", 123, int(datetime.now(timezone.utc).timestamp()) - 120)
        foreign = signed_init_data("secret", 999)
        for init_data in (stale, foreign):
            headers = {"X-Telegram-Init-Data": init_data,
                       "Idempotency-Key": "auth-key-1"}
            export = await client.post(
                "/api/export/send",
                json={"period": "30", "format": "csv"},
                headers=headers,
            )
            capture = await client.post(
                "/api/capture/text", json={"text": "такси 450"}, headers=headers
            )
            backup = await client.get("/api/backup", headers=headers)
            assert export.status == capture.status == backup.status == 401
            assert "items" not in await backup.json()
        assert bot.documents == []
        assert await queries.list_operations() == []
    finally:
        await client.close()


# --- help and reminder ------------------------------------------------------

async def test_s32_help_matches_bot_commands_and_text(sqlite_database):
    client = _client()
    await client.start_server()
    try:
        response = await client.get("/api/service/help")
        assert response.status == 200
        payload = await response.json()
        assert payload["text"] == HELP_TEXT
        assert [(item["name"], item["description"]) for item in payload["commands"]] == list(BOT_COMMANDS)
    finally:
        await client.close()


async def test_s32_reminder_changes_saved_time_without_repeat_send(
    sqlite_database, monkeypatch
):
    reschedules = []
    monkeypatch.setattr(scheduler, "reschedule", lambda hour, minute: reschedules.append((hour, minute)))
    bot = FakeBot()
    client = _client(bot=bot)
    await client.start_server()
    try:
        initial = await client.get("/api/settings/reminder")
        assert initial.status == 200
        assert (await initial.json())["time"] == "21:00"

        bad = await client.put("/api/settings/reminder", json={"time": "25:99"})
        assert bad.status == 400
        assert await queries.get_setting("reminder_time") is None

        saved = await client.put("/api/settings/reminder", json={"time": "22:30"})
        assert saved.status == 200
        assert await saved.json() == {"time": "22:30"}
        assert await queries.get_setting("reminder_time") == "22:30"
        assert reschedules[-1] == (22, 30)

        again = await client.put("/api/settings/reminder", json={"time": "22:30"})
        assert again.status == 200
        assert await queries.get_setting("reminder_time") == "22:30"
        assert bot.messages == []
        assert len(reschedules) == 2
    finally:
        await client.close()


# --- export and backup private delivery ------------------------------------

async def test_s32_export_matches_selected_period_and_repeat_is_idempotent(
    sqlite_database, monkeypatch
):
    today = date(2026, 12, 29)
    monkeypatch.setattr(service_routes, "effective_today", lambda: today)
    monkeypatch.setattr(service_routes, "ALLOWED_USER_ID", 123)
    await queries.insert_operation(
        today, "расход", Decimal("100.50"), "Еда дома", "свежая", None, "synthetic", False
    )
    await queries.insert_operation(
        today - timedelta(days=3), "доход", Decimal("2000"), "Прочее",
        "в периоде", None, "synthetic", False
    )
    await queries.insert_operation(
        today - timedelta(days=20), "расход", Decimal("900"), "Жильё",
        "вне 7 дней", None, "synthetic", False
    )

    bot = FakeBot()
    client = _client(bot=bot)
    await client.start_server()
    try:
        bad = await client.post("/api/export/send", json={"period": "bad", "format": "csv"})
        assert bad.status == 400
        assert bot.documents == []

        response = await client.post(
            "/api/export/send",
            json={"period": "7", "format": "csv"},
            headers={"Idempotency-Key": "export-key-1"},
        )
        assert response.status == 200
        payload = await response.json()
        assert payload["status"] == "sent"
        assert payload["filename"] == "finance_export_7d.csv"
        assert payload["operations_count"] == 2
        assert len(bot.documents) == 1
        sent = bot.documents[0]
        assert sent.chat_id == 123
        assert sent.filename == "finance_export_7d.csv"
        text = sent.data.decode("utf-8-sig")
        assert "свежая" in text and "в периоде" in text
        assert "вне 7 дней" not in text
        assert "100.50" in text and "2000.00" in text

        retry = await client.post(
            "/api/export/send",
            json={"period": "7", "format": "csv"},
            headers={"Idempotency-Key": "export-key-1"},
        )
        assert retry.status == 200
        assert await retry.json() == payload
        assert len(bot.documents) == 1

        conflict = await client.post(
            "/api/export/send", json={"period": "all", "format": "md"},
            headers={"Idempotency-Key": "export-key-1"},
        )
        assert conflict.status == 409
        assert len(bot.documents) == 1

        markdown = await client.post(
            "/api/export/send", json={"period": "all", "format": "md"}
        )
        assert markdown.status == 200
        md_payload = await markdown.json()
        assert md_payload["filename"] == "finance_export_all.md"
        assert md_payload["operations_count"] == 3
        md_text = bot.documents[-1].data.decode("utf-8")
        assert "# Экспорт операций" in md_text and "вне 7 дней" in md_text
    finally:
        await client.close()


def _write_backup(directory, day, *, operations_count=3):
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / f"finance_backup_{day.isoformat()}.db.gz"
    archive.write_bytes(b"synthetic-backup")
    metadata = directory / f"finance_backup_{day.isoformat()}.json"
    metadata.write_text(
        '{"created_at": "2026-12-28T04:00:00+00:00", '
        '"size_bytes": 100, "sha256": "abcdef1234560000000000000000000000000000000000000000000000000000", '
        f'"operations_count": {operations_count}}}',
        encoding="utf-8",
    )


async def test_s32_backup_list_and_send_use_owner_channel_with_explanation(
    sqlite_database, tmp_path, monkeypatch
):
    today = date(2026, 12, 29)
    directory = tmp_path / "daily"
    _write_backup(directory, date(2026, 12, 28), operations_count=3)
    _write_backup(directory, date(2026, 12, 26), operations_count=1)
    monkeypatch.setattr(backup_service, "BACKUP_DIR", str(directory))
    monkeypatch.setattr(backup_service, "effective_today", lambda: today)
    monkeypatch.setattr(service_routes, "effective_today", lambda: today)
    monkeypatch.setattr(service_routes, "ALLOWED_USER_ID", 123)
    bot = FakeBot()
    client = _client(bot=bot)
    await client.start_server()
    try:
        listing = await client.get("/api/backup")
        assert listing.status == 200
        payload = await listing.json()
        assert payload["today"] == "2026-12-29"
        assert [item["date"] for item in payload["items"]] == ["2026-12-28", "2026-12-26"]
        assert all("path" not in item and "archive" not in item for item in payload["items"])

        exact = await client.post(
            "/api/backup/send",
            json={"date": "2026-12-28"},
            headers={"Idempotency-Key": "backup-key-1"},
        )
        assert exact.status == 200
        exact_payload = await exact.json()
        assert exact_payload["status"] == "sent"
        assert exact_payload["nearest"] is False
        assert exact_payload["filename"] == "finance_backup_2026-12-28.db.gz"
        assert len(bot.documents) == 1
        assert bot.documents[0].chat_id == 123
        assert bot.documents[0].filename == "finance_backup_2026-12-28.db.gz"
        assert "28.12.2026" in bot.documents[0].caption
        assert "Операций: 3" in bot.documents[0].caption

        retry = await client.post(
            "/api/backup/send",
            json={"date": "2026-12-28"},
            headers={"Idempotency-Key": "backup-key-1"},
        )
        assert retry.status == 200 and len(bot.documents) == 1

        conflict = await client.post(
            "/api/backup/send", json={"date": "2026-12-26"},
            headers={"Idempotency-Key": "backup-key-1"},
        )
        assert conflict.status == 409 and len(bot.documents) == 1
        nearest = await client.post("/api/backup/send", json={"date": "2026-12-27"})
        nearest_payload = await nearest.json()
        assert nearest_payload["status"] == "sent"
        assert nearest_payload["nearest"] is True
        assert "ближайший: 26.12" in nearest_payload["caption"]
        assert "ближайшую за 26.12" in nearest_payload["message"]

        missing = await client.post("/api/backup/send", json={"date": "2025-01-01"})
        assert missing.status == 200
        missing_payload = await missing.json()
        assert missing_payload["status"] == "sent"
        assert missing_payload["nearest"] is True
        assert missing_payload["filename"] == "finance_backup_2026-12-26.db.gz"

        fresh = await client.post("/api/backup/send", json={"now": True})
        assert fresh.status == 200
        fresh_payload = await fresh.json()
        assert fresh_payload["status"] == "sent"
        assert (directory / "finance_backup_2026-12-29.db.gz").is_file()
        assert bot.documents[-1].filename == "finance_backup_2026-12-29.db.gz"

        monkeypatch.setattr(backup_service, "MAX_UPLOAD_BYTES", 1)
        oversize = await client.post("/api/backup/send", json={"date": "2026-12-28"})
        oversize_payload = await oversize.json()
        assert oversize_payload["status"] == "too_large"
        assert "45 МБ" in oversize_payload["message"]
        count_before = len(bot.documents)

        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        monkeypatch.setattr(backup_service, "BACKUP_DIR", str(empty_dir))
        empty = await client.post("/api/backup/send", json={"date": "2026-12-28"})
        empty_payload = await empty.json()
        assert empty_payload["status"] == "empty"
        assert empty_payload["message"] == backup_service.NO_BACKUPS_TEXT
        assert len(bot.documents) == count_before
    finally:
        await client.close()


# --- capture from TMA -------------------------------------------------------

async def test_s32_capture_text_is_idempotent_and_marks_duplicates(
    sqlite_database, monkeypatch
):
    calls = []

    async def extract(text, today):
        calls.append(text)
        return _parsed("450", category="Транспорт")

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", extract)
    bot = FakeBot()
    client = _client(bot=bot)
    await client.start_server()
    try:
        no_key = await client.post("/api/capture/text", json={"text": "неизвестный запрос 450"})
        assert no_key.status == 400
        empty = await client.post(
            "/api/capture/text", json={"text": "   "},
            headers={"Idempotency-Key": "text-empty"},
        )
        assert empty.status == 400
        assert calls == []

        first = await client.post(
            "/api/capture/text",
            json={"text": "неизвестный запрос 450"},
            headers={"Idempotency-Key": "text-key-1"},
        )
        assert first.status == 200
        payload = await first.json()
        assert payload["status"] == "saved"
        assert payload["saved"] is True
        assert payload["duplicate"] is False
        assert payload["operation"]["amount"] == "450.00"
        assert payload["operation"]["category"] == "Транспорт"
        op_id = payload["operation"]["id"]
        conflict = await client.post(
            "/api/capture/text", json={"text": "неизвестный запрос 900"},
            headers={"Idempotency-Key": "text-key-1"},
        )
        assert conflict.status == 409

        retry = await client.post(
            "/api/capture/text",
            json={"text": "неизвестный запрос 450"},
            headers={"Idempotency-Key": "text-key-1"},
        )
        assert retry.status == 200
        assert await retry.json() == payload
        assert len(calls) == 1
        assert len(await queries.list_operations()) == 1

        second = await client.post(
            "/api/capture/text",
            json={"text": "неизвестный запрос 450"},
            headers={"Idempotency-Key": "text-key-2"},
        )
        second_payload = await second.json()
        assert second_payload["status"] == "saved"
        assert second_payload["duplicate"] is True
        assert second_payload["duplicate_id"] == op_id
        assert "дубль" in second_payload["message"]
        assert len(await queries.list_operations()) == 2
    finally:
        await client.close()


async def test_s32_capture_text_quick_amount_subscription_and_timeout_retry(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(llm, "is_available", lambda: False)
    client = _client()
    await client.start_server()
    try:
        quick = await client.post(
            "/api/capture/text",
            json={"text": "450"},
            headers={"Idempotency-Key": "quick-1"},
        )
        quick_payload = await quick.json()
        assert quick_payload["status"] == "saved"
        assert quick_payload["operation"]["category"] == "Прочее"
        assert quick_payload["operation"]["needs_review"] is True

        unavailable = await client.post(
            "/api/capture/text",
            json={"text": "неизвестный запрос 450"},
            headers={"Idempotency-Key": "llm-down-1"},
        )
        unavailable_payload = await unavailable.json()
        assert unavailable_payload["status"] == "llm_unavailable"
        assert len(await queries.list_operations()) == 1
    finally:
        await client.close()

    async def subscription(_text, today):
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

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", subscription)
    client = _client()
    await client.start_server()
    try:
        first = await client.post(
            "/api/capture/text",
            json={"text": "подписка 899"},
            headers={"Idempotency-Key": "sub-key-1"},
        )
        payload = await first.json()
        assert payload["status"] == "saved"
        assert payload["subscription"]["title"] == "Синтетика"
        assert len(await queries.list_subscriptions()) == 1
        retry = await client.post(
            "/api/capture/text",
            json={"text": "подписка 899"},
            headers={"Idempotency-Key": "sub-key-1"},
        )
        assert await retry.json() == payload
        assert len(await queries.list_subscriptions()) == 1

        original = queries.save_idempotent_response

        async def fail_response(key, status, payload):
            if key == "capture:text:sub-lost":
                raise RuntimeError("response cache unavailable")
            await original(key, status, payload)

        monkeypatch.setattr(queries, "save_idempotent_response", fail_response)
        request = {"json": {"text": "подписка 899"}, "headers": {"Idempotency-Key": "sub-lost"}}
        assert (await client.post("/api/capture/text", **request)).status == 500
        monkeypatch.setattr(queries, "save_idempotent_response", original)
        async def changed_parse(*args):
            pytest.fail("A saved subscription must bypass the model")

        monkeypatch.setattr(llm, "extract_from_text", changed_parse)
        conflict = await client.post(
            "/api/capture/text", json={"text": "кофе 100"}, headers=request["headers"],
        )
        assert conflict.status == 409
        for available in (True, False):
            monkeypatch.setattr(llm, "is_available", lambda: available)
            recovered = await client.post("/api/capture/text", **request)
            assert recovered.status == 200
            assert (await recovered.json())["subscription"]["title"] == "Синтетика"
        assert len(await queries.list_subscriptions()) == 2
    finally:
        await client.close()


async def test_s32_capture_text_credit_card_commands_work_without_llm(
    sqlite_database, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Синтетика", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="synthetic",
    )
    monkeypatch.setattr(llm, "is_available", lambda: False)
    client = _client()
    await client.start_server()
    try:
        purchase = await client.post(
            "/api/capture/text",
            json={"text": "Покупки и техника 300 #кредитка_synthetic"},
            headers={"Idempotency-Key": "card-command-1"},
        )
        purchase_payload = await purchase.json()
        assert purchase_payload["status"] == "saved"
        assert purchase_payload["operation"]["card_effect"] == "purchase"
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1300.00")
        retry = await client.post(
            "/api/capture/text",
            json={"text": "Покупки и техника 300 #кредитка_synthetic"},
            headers={"Idempotency-Key": "card-command-1"},
        )
        assert await retry.json() == purchase_payload
        assert len(await queries.list_operations()) == 1

        repayment = await client.post(
            "/api/capture/text",
            json={"text": "Погашение 200 #кредитка_synthetic"},
            headers={"Idempotency-Key": "card-command-2"},
        )
        repayment_payload = await repayment.json()
        assert repayment_payload["status"] == "saved"
        assert repayment_payload["operation"]["card_effect"] == "repayment"
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1100.00")

        clarify = await client.post(
            "/api/capture/text",
            json={"text": "500 #кредитка_synthetic"},
            headers={"Idempotency-Key": "card-command-3"},
        )
        clarify_payload = await clarify.json()
        assert clarify_payload["status"] == "error"
        assert "покупка" in clarify_payload["message"].casefold()

        missing = await client.post(
            "/api/capture/text",
            json={"text": "Покупки и техника 100 #кредитка_missing"},
            headers={"Idempotency-Key": "card-command-4"},
        )
        missing_payload = await missing.json()
        assert missing_payload["status"] == "error"
        assert "Нет активной карты" in missing_payload["message"]
        assert len(await queries.list_operations()) == 2
        await queries.insert_debt(
            creditor="Новая", principal=Decimal("1000"), rate=None,
            min_payment=None, priority=None, due_date=None,
            kind="credit_card", card_tag="missing",
        )
        retried = await client.post(
            "/api/capture/text",
            json={"text": "Покупки и техника 100 #кредитка_missing"},
            headers={"Idempotency-Key": "card-command-4"},
        )
        assert (await retried.json())["status"] == "saved"
    finally:
        await client.close()


async def test_s32_intents_before_expense(sqlite_database, monkeypatch):
    async def debt(text, today):
        return {"intent": "personal_debt_new", "person": "Вася", "date": today,
                "amount": Decimal("5000"), "direction": "owed_to_me"}

    monkeypatch.setattr(llm, "extract_debt_intent", debt)
    async with _client() as client:
        for text, status in [("исправь сумму на 540", "correction"), ("дал Васе 5000", "saved")]:
            response = await client.post(
                "/api/capture/text", json={"text": text}, headers={"Idempotency-Key": status},
            )
            assert (await response.json())["status"] == status
        assert len(await queries.list_personal_debts("open")) == 1
        operation, = await queries.list_operations()
        assert operation["type"] == "перевод" and operation["transfer_direction"] == "out"


async def test_s32_parsed_card_before_free_text_fallback(sqlite_database, monkeypatch):
    card = await queries.insert_debt(
        creditor="Карта", principal=Decimal("1000"), rate=None, min_payment=None,
        priority=None, due_date=None, kind="credit_card", card_tag="synthetic",
    )

    async def parsed_card(text, today):
        return {**_parsed("450", category="Транспорт"),
                "card_effect": "purchase", "card_tag": "synthetic"}

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", parsed_card)
    async with _client() as client:
        response = await client.post(
            "/api/capture/text", json={"text": "такси 450 #кредитка_synthetic"},
            headers={"Idempotency-Key": "card-phrased"},
        )
        assert (await response.json())["status"] == "saved"
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1450.00")


async def test_s32_capture_text_concurrent_same_key_creates_one_operation(
    sqlite_database, monkeypatch
):
    import asyncio

    async def extract(_text, _today):
        await asyncio.sleep(0.05)
        return _parsed("321", category="Еда вне дома")

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", extract)
    client = _client()
    await client.start_server()
    try:
        headers = {"Idempotency-Key": "same-key-concurrent"}
        responses = await asyncio.gather(*[
            client.post("/api/capture/text", json={"text": "неизвестный запрос 321"}, headers=headers)
            for _ in range(3)
        ])
        payloads = [await item.json() for item in responses]
        assert all(item["status"] == "saved" for item in payloads)
        assert len(await queries.list_operations()) == 1
    finally:
        await client.close()


async def test_s32_capture_text_retry_after_lost_response_does_not_duplicate(
    sqlite_database, monkeypatch
):
    async def extract(_text, _today):
        return _parsed("250", category="Еда дома")

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_from_text", extract)
    original_save = queries.save_idempotent_response
    failed = {"once": False}

    async def flaky_save(key, status, payload):
        if not failed["once"]:
            failed["once"] = True
            raise RuntimeError("network response lost")
        return await original_save(key, status, payload)

    monkeypatch.setattr(queries, "save_idempotent_response", flaky_save)
    client = _client()
    await client.start_server()
    try:
        headers = {"Idempotency-Key": "lost-response-key"}
        first = await client.post(
            "/api/capture/text", json={"text": "неизвестный запрос 250"}, headers=headers
        )
        assert first.status == 500
        assert len(await queries.list_operations()) == 1
        retry = await client.post(
            "/api/capture/text", json={"text": "неизвестный запрос 250"}, headers=headers
        )
        assert retry.status == 200
        payload = await retry.json()
        assert payload["status"] == "replayed"
        assert len(await queries.list_operations()) == 1
    finally:
        await client.close()


async def test_multiline_correction_is_not_a_new_batch(sqlite_database):
    async with _client() as client:
        response = await client.post(
            "/api/capture/text", json={"text": "Исправь такси 400\nкофе 300"},
            headers={"Idempotency-Key": "correction-list"},
        )
        assert (await response.json())["status"] == "correction"
        assert await queries.list_operations() == []


@pytest.mark.parametrize("kind", ["message", "semicolon", "txt", "image", "pdf"])
async def test_capture_detects_batches_without_list_mode(sqlite_database, monkeypatch, kind):
    text = "600 Яндекс Подписка\n450р Вкусвилл продукты новый год\n1099р Отдал долг Ване"
    if kind == "semicolon":
        text = text.replace("\n", "; ")
    files = {
        "txt": (text.encode("utf-8-sig"), "list.txt", "application/octet-stream"),
        "image": (b"\x89PNG\r\n\x1a\nlist", "list.png", "image/png"),
        "pdf": (b"%PDF-1.4\nstartxref\n9\n%%EOF", "list.pdf", "application/pdf"),
    }
    calls = []

    async def extract(data, *args):
        calls.append(data)
        return [
            _parsed("600", category="Подписки"),
            _parsed("450", category="Еда дома", needs_review=True),
            _parsed("1099", category=None, type_="перевод", transfer_direction="out"),
        ]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    method = kind if kind in {"image", "pdf"} else "text"
    monkeypatch.setattr(llm, f"extract_many_from_{method}", extract)
    async with _client() as client:
        async def submit(key):
            headers = {"Idempotency-Key": key}
            if kind not in files:
                return await client.post("/api/capture/text", json={"text": text}, headers=headers)
            return await client.post(
                "/api/capture/file", data=_multipart(*files[kind]), headers=headers,
            )

        first = await submit("batch-1")
        assert first.status == 200
        payload = await first.json()
        assert payload["saved"] == 3
        assert await (await submit("batch-1")).json() == payload
        assert calls == [text if method == "text" else files[kind][0]]
        rows = {row["amount"]: row for row in await queries.list_operations()}
        assert rows[450]["needs_review"]
        assert rows[1099]["transfer_direction"] == "out"
        repeat = await (await submit("batch-2")).json()
        assert repeat["status"] == ("repeat_file" if kind in files else "needs_confirmation")
        assert len(await queries.list_operations()) == 3
        if kind not in files:
            await client.post(
                f"/api/capture/batch/{repeat['token']}", json={"action": "cancel"},
                headers={"Idempotency-Key": "batch-cancel"},
            )


async def test_capture_rejects_binary_txt_before_extraction(sqlite_database, monkeypatch):
    monkeypatch.setattr(llm, "is_available", lambda: True)
    async with _client() as client:
        response = await client.post(
            "/api/capture/file", data=_multipart(b"\x00\x00", "list.txt", "text/plain"),
            headers={"Idempotency-Key": "bad-txt"},
        )
        assert response.status == 400
        assert await queries.list_operations() == []


async def test_s32_capture_file_single_repeat_corrupt_pdf_and_batch(
    sqlite_database, monkeypatch
):
    image = b"\x89PNG\r\n\x1a\nsynthetic"
    extracted = {"value": _parsed("500", category="Покупки и техника")}

    async def from_image(data, mime, today):
        assert data == image and mime == "image/png"
        return [extracted["value"]]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_image", from_image)
    client = _client()
    await client.start_server()
    try:
        corrupt = await client.post(
            "/api/capture/file",
            data=_multipart(b"not a pdf", "broken.pdf", "application/pdf"),
            headers={"Idempotency-Key": "pdf-bad-1"},
        )
        assert corrupt.status == 400
        assert (await corrupt.json())["status"] == "corrupt_pdf"
        unsupported = await client.post(
            "/api/capture/file",
            data=_multipart(b"docx", "file.docx", "application/octet-stream"),
            headers={"Idempotency-Key": "docx-1"},
        )
        assert unsupported.status == 400
        assert await queries.list_operations() == []

        first = await client.post(
            "/api/capture/file",
            data=_multipart(image, "check.png", "image/png"),
            headers={"Idempotency-Key": "file-key-1"},
        )
        assert first.status == 200
        payload = await first.json()
        assert payload["status"] == "saved"
        assert payload["operation"]["amount"] == "500.00"
        assert len(await queries.list_operations()) == 1

        retry = await client.post(
            "/api/capture/file",
            data=_multipart(image, "check.png", "image/png"),
            headers={"Idempotency-Key": "file-key-1"},
        )
        assert await retry.json() == payload
        assert len(await queries.list_operations()) == 1

        conflict = await client.post(
            "/api/capture/file",
            data=_multipart(image + b"other", "check.png", "image/png"),
            headers={"Idempotency-Key": "file-key-1"},
        )
        assert conflict.status == 409
        repeat = await client.post(
            "/api/capture/file",
            data=_multipart(image, "check.png", "image/png"),
            headers={"Idempotency-Key": "file-key-2"},
        )
        repeat_payload = await repeat.json()
        assert repeat_payload["status"] == "repeat_file"
        assert "уже присылали" in repeat_payload["message"]
        assert len(await queries.list_operations()) == 1

        force = await client.post(
            "/api/capture/file",
            data=_multipart(image, "check.png", "image/png", force=True),
            headers={"Idempotency-Key": "file-key-3"},
        )
        force_payload = await force.json()
        assert force_payload["status"] == "saved"
        assert force_payload["duplicate"] is True
        assert len(await queries.list_operations()) == 2
    finally:
        await client.close()


async def test_s32_capture_batch_duplicate_confirmation_cancel_and_retry(
    sqlite_database, monkeypatch
):
    today = effective_today()
    image = b"\x89PNG\r\n\x1a\nbatch"
    items = [
        _parsed("100", category="Еда дома", op_date=today),
        _parsed("777", category="Дом", op_date=today),
    ]

    async def from_many(data, mime, today_):
        return [dict(item) for item in items]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_image", from_many)
    await queries.insert_operation(
        today, "расход", Decimal("100"), "Еда дома", "existing", None,
        "synthetic", False,
    )
    client = _client()
    await client.start_server()
    try:
        first = await client.post(
            "/api/capture/file",
            data=_multipart(image, "list.png", "image/png", many=True),
            headers={"Idempotency-Key": "batch-key-1"},
        )
        payload = await first.json()
        assert payload["status"] == "needs_confirmation"
        assert payload["suspected"] == 1 and payload["total"] == 2
        assert len(await queries.list_operations()) == 1
        token = payload["token"]
        invalid = await client.post(
            f"/api/capture/batch/{token}", json={"action": []},
            headers={"Idempotency-Key": "invalid-action"},
        )
        assert invalid.status == 400

        retry = await client.post(
            "/api/capture/file",
            data=_multipart(image, "list.png", "image/png", many=True),
            headers={"Idempotency-Key": "batch-key-1"},
        )
        assert await retry.json() == payload

        cancel = await client.post(
            f"/api/capture/batch/{token}",
            json={"action": "cancel"},
            headers={"Idempotency-Key": "batch-cancel-1"},
        )
        cancel_payload = await cancel.json()
        assert cancel_payload["status"] == "cancelled"
        assert len(await queries.list_operations()) == 1

        second = await client.post(
            "/api/capture/file",
            data=_multipart(image, "list.png", "image/png", many=True, force=True),
            headers={"Idempotency-Key": "batch-key-2"},
        )
        token2 = (await second.json())["token"]
        from finance_bot.services import capture_intake

        async def fail_batch(*args, **kwargs):
            return -1, None, []

        with monkeypatch.context() as patch:
            patch.setattr(capture_intake, "_save_batch", fail_batch)
            failed = await client.post(
                f"/api/capture/batch/{token2}", json={"action": "save"},
                headers={"Idempotency-Key": "batch-save-1"},
            )
            assert failed.status == 503
            assert len(await queries.list_operations()) == 1
        saved = await client.post(
            f"/api/capture/batch/{token2}",
            json={"action": "save"},
            headers={"Idempotency-Key": "batch-save-1"},
        )
        saved_payload = await saved.json()
        assert saved_payload["status"] == "saved"
        assert saved_payload["saved"] == 2
        assert len(await queries.list_operations()) == 3

        saved_retry = await client.post(
            f"/api/capture/batch/{token2}",
            json={"action": "save"},
            headers={"Idempotency-Key": "batch-save-1"},
        )
        assert await saved_retry.json() == saved_payload
        assert len(await queries.list_operations()) == 3

        gone = await client.post(
            f"/api/capture/batch/{token2}",
            json={"action": "save"},
            headers={"Idempotency-Key": "batch-save-2"},
        )
        gone_payload = await gone.json()
        assert gone_payload["status"] == "gone"
        assert len(await queries.list_operations()) == 3
    finally:
        await client.close()


async def test_s32_pdf_receipt_and_batch_rollback_are_handled(
    sqlite_database, monkeypatch
):
    pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nstartxref\n9\n%%EOF\n"
    monkeypatch.setattr(llm, "is_available", lambda: True)

    async def from_pdf(data, filename, today):
        assert data == pdf and filename == "receipt.pdf"
        return [_parsed("640", category="Еда вне дома")]

    monkeypatch.setattr(llm, "extract_many_from_pdf", from_pdf)
    client = _client()
    await client.start_server()
    try:
        truncated = await client.post(
            "/api/capture/file",
            data=_multipart(b"%PDF-1.4 truncated", "receipt.pdf", "application/pdf"),
            headers={"Idempotency-Key": "truncated"},
        )
        assert truncated.status == 400
        assert (await truncated.json())["status"] == "corrupt_pdf"
        response = await client.post(
            "/api/capture/file",
            data=_multipart(pdf, "receipt.pdf", "application/pdf"),
            headers={"Idempotency-Key": "pdf-ok-1"},
        )
        payload = await response.json()
        assert payload["status"] == "saved"
        assert payload["operation"]["amount"] == "640.00"
    finally:
        await client.close()

    async def many(data, mime, today):
        return [_parsed("10", category="А"), _parsed("20", category="Б")]

    monkeypatch.setattr(llm, "extract_many_from_image", many)
    original_insert = queries.insert_operation_once
    calls = {"count": 0}

    async def fail_second(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("write failed")
        return await original_insert(*args, **kwargs)

    monkeypatch.setattr(queries, "insert_operation_once", fail_second)
    client = _client()
    await client.start_server()
    try:
        before = len(await queries.list_operations())
        failed = await client.post(
            "/api/capture/file",
            data=_multipart(b"\x89PNG\r\n\x1a\nrollback", "list.png", "image/png", many=True),
            headers={"Idempotency-Key": "batch-rollback-1"},
        )
        assert failed.status == 500
        assert len(await queries.list_operations()) == before
        monkeypatch.setattr(queries, "insert_operation_once", original_insert)
        retry = await client.post(
            "/api/capture/file",
            data=_multipart(b"\x89PNG\r\n\x1a\nrollback", "list.png", "image/png", many=True),
            headers={"Idempotency-Key": "batch-rollback-1"},
        )
        assert retry.status == 200
        retry_payload = await retry.json()
        assert retry_payload["status"] == "saved"
        assert retry_payload["saved"] == 2
        assert len(await queries.list_operations()) == before + 2
    finally:
        await client.close()


async def test_s32_capture_batch_preserves_same_day_identical_payments(
    sqlite_database, monkeypatch
):
    today = effective_today()
    items = [
        _parsed("250", category="Еда вне дома", op_date=today, comment="Кофе"),
        _parsed("250", category="Еда вне дома", op_date=today, comment="Кофе"),
    ]

    async def extract_text(_text, _today):
        return [dict(item) for item in items]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_text", extract_text)
    async with _client() as client:
        response = await client.post(
            "/api/capture/text",
            json={"text": "кофе 250\nкофе 250"},
            headers={"Idempotency-Key": "same-day-identical-1"},
        )
        assert response.status == 200
        payload = await response.json()
        assert payload["status"] == "saved"
        assert payload["saved"] == 2
        rows = await queries.list_operations(op_date=today)
        assert [row["amount"] for row in rows] == [Decimal("250"), Decimal("250")]


async def test_s32_capture_handles_negative_and_invalid_items_safely(
    sqlite_database, monkeypatch
):
    today = effective_today()
    pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nstartxref\n9\n%%EOF\n"

    async def negative_single(_data, _mime, _today):
        return [_parsed("-250.90", category="Транспорт", op_date=today)]

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "extract_many_from_image", negative_single)
    async with _client() as client:
        empty_resp = await client.post(
            "/api/capture/file",
            data=_multipart(b"\x89PNG\r\n\x1a\nneg", "neg.png", "image/png"),
            headers={"Idempotency-Key": "neg-single-1"},
        )
        assert empty_resp.status == 200
        empty_payload = await empty_resp.json()
        assert empty_payload["status"] == "empty"
        assert empty_payload["draft"]["amount"] is None
        assert await queries.list_operations() == []

        async def mixed_batch(_text, _today):
            return [
                _parsed("300", category="Еда дома", op_date=today),
                _parsed("-100", category="Транспорт", op_date=today),
                {**_parsed("50", category="Прочее", op_date=today), "date": None},
            ]

        monkeypatch.setattr(llm, "extract_many_from_text", mixed_batch)
        mixed_resp = await client.post(
            "/api/capture/text",
            json={"text": "еда 300\nтакси -100\nмусор 50"},
            headers={"Idempotency-Key": "mixed-batch-1"},
        )
        assert mixed_resp.status == 200
        mixed_payload = await mixed_resp.json()
        assert mixed_payload["status"] == "saved"
        assert mixed_payload["saved"] == 1
        assert mixed_payload["skipped"] == 2
        assert "Пропустил 2" in mixed_payload["message"]
        assert [row["amount"] for row in await queries.list_operations()] == [Decimal("300")]

        async def pdf_mixed_dup(_data, _filename, _today):
            return [
                _parsed("300", category="Еда дома", op_date=today),
                _parsed("-99", category="Прочее", op_date=today),
                _parsed("0", category="Прочее", op_date=today),
            ]

        monkeypatch.setattr(llm, "extract_many_from_pdf", pdf_mixed_dup)
        pdf_resp = await client.post(
            "/api/capture/file",
            data=_multipart(pdf, "dup.pdf", "application/pdf"),
            headers={"Idempotency-Key": "pdf-mixed-dup-1"},
        )
        assert pdf_resp.status == 200
        pdf_payload = await pdf_resp.json()
        assert pdf_payload["status"] == "needs_confirmation"
        assert pdf_payload["suspected"] == 1
        assert pdf_payload["total"] == 1
        assert pdf_payload["skipped"] == 2

        async def pdf_overflow_with_invalid(_data, _filename, _today):
            return [
                _parsed(str(100 + i), category="Еда дома", op_date=today)
                for i in range(20)
            ] + [_parsed("-50", category="Прочее", op_date=today)]

        monkeypatch.setattr(llm, "extract_many_from_pdf", pdf_overflow_with_invalid)
        overflow_resp = await client.post(
            "/api/capture/file",
            data=_multipart(pdf, "overflow.pdf", "application/pdf"),
            headers={"Idempotency-Key": "pdf-overflow-invalid-1"},
        )
        assert overflow_resp.status == 200
        overflow_payload = await overflow_resp.json()
        assert overflow_payload["status"] == "error"
        assert overflow_payload["saved"] is False
        assert "больше 20 операций" in overflow_payload["message"]
        assert [row["amount"] for row in await queries.list_operations()] == [Decimal("300")]


async def test_s32_capture_unspecified_card_defaults_to_debit_and_keeps_credit_protections(
    sqlite_database, monkeypatch
):
    card = await queries.insert_debt(
        creditor="Синтетика", principal=Decimal("1000"), rate=None,
        min_payment=None, priority=None, due_date=None,
        kind="credit_card", card_tag="synthetic",
    )
    answers = iter([
        '{"type":"расход","amount":250,"category":"Еда вне дома","account":"карта",'
        '"comment":"Кофе","needs_review":false}',
        '{"type":"расход","amount":500,"category":"Прочее","account":"карта",'
        '"comment":"Покупка","needs_review":false}',
        '{"type":"расход","amount":300,"category":"Здоровье","account":"нал",'
        '"comment":"Аптека","needs_review":false}',
        '{"type":"перевод","amount":1000,"transfer_direction":"self",'
        '"comment":"Себе","needs_review":false}',
        '[{"type":"расход","amount":420,"category":"Еда дома","account":"карта",'
        '"comment":"Чек","needs_review":false}]',
        '{"type":"расход","amount":200,"category":"Еда дома","account":"карта",'
        '"card_tag":"synthetic","card_effect":"purchase","needs_review":false}',
    ])

    async def fake_call(_model, messages, plugins=None):
        if "классификатор сообщений о долгах" in messages[0]["content"]:
            return '{"intent":"expense"}'
        return next(answers)

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)
    pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nstartxref\n0\n%%EOF"

    async with _client() as client:
        debit_resp = await client.post(
            "/api/capture/text",
            json={"text": "кофе 250 картой"},
            headers={"Idempotency-Key": "card-debit-1"},
        )
        debit_payload = await debit_resp.json()
        assert debit_payload["status"] == "saved"
        assert debit_payload["operation"]["account"] == "карта"
        assert debit_payload["operation"]["needs_review"] is False
        assert debit_payload["operation"].get("card_effect") is None

        unknown_credit_resp = await client.post(
            "/api/capture/text",
            json={"text": "покупка кредиткой 500"},
            headers={"Idempotency-Key": "card-credit-unknown-1"},
        )
        unknown_credit_payload = await unknown_credit_resp.json()
        assert unknown_credit_payload["status"] == "saved"
        assert unknown_credit_payload["operation"]["needs_review"] is True
        assert unknown_credit_payload["operation"].get("card_effect") is None

        cash_resp = await client.post(
            "/api/capture/text",
            json={"text": "наличные аптека 300"},
            headers={"Idempotency-Key": "card-cash-1"},
        )
        cash_payload = await cash_resp.json()
        assert cash_payload["operation"]["account"] == "нал"
        assert cash_payload["operation"]["needs_review"] is False

        transfer_resp = await client.post(
            "/api/capture/text",
            json={"text": "перевод себе 1000"},
            headers={"Idempotency-Key": "card-transfer-1"},
        )
        transfer_payload = await transfer_resp.json()
        assert transfer_payload["operation"]["type"] == "перевод"
        assert transfer_payload["operation"]["account"] is None
        assert transfer_payload["operation"]["needs_review"] is False

        pdf_resp = await client.post(
            "/api/capture/file",
            data=_multipart(pdf, "debit-receipt.pdf", "application/pdf"),
            headers={"Idempotency-Key": "card-pdf-debit-1"},
        )
        pdf_payload = await pdf_resp.json()
        assert pdf_payload["status"] == "saved"
        assert pdf_payload["operation"]["account"] == "карта"
        assert pdf_payload["operation"]["needs_review"] is False
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1000.00")

        active_credit_resp = await client.post(
            "/api/capture/text",
            json={"text": "покупка синтетика 200"},
            headers={"Idempotency-Key": "card-credit-active-1"},
        )
        active_credit_payload = await active_credit_resp.json()
        assert active_credit_payload["status"] == "saved"
        assert active_credit_payload["operation"]["card_effect"] == "purchase"
        assert (await queries.get_debt(card["id"]))["balance"] == Decimal("1200.00")
