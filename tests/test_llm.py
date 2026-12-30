from datetime import date
from decimal import Decimal
import json

import httpx
import pytest

from finance_bot.core.parsing import parse_llm_response, parse_llm_response_many
from finance_bot.services import llm


async def test_correction_prompt_contains_previous_message_context(monkeypatch):
    captured = {}

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")

    async def fake_call(model, messages, plugins=None):
        captured["messages"] = messages
        return (
            '{"type":"расход","amount":1947,"category":"Прочее",'
            '"comment":"Плати по миру"}'
        )

    monkeypatch.setattr(llm, "_call", fake_call)

    corrected = await llm.correct_operation(
        {"amount": None, "type": "расход"},
        "1947р Расход Прочее",
        date(2026, 9, 8),
        context="⚠️ Не разобрал уверенно — допиши вручную.",
    )

    system_msg, user_msg = captured["messages"]
    assert system_msg["role"] == "system"
    assert "⚠️ Не разобрал уверенно" not in system_msg["content"]
    assert "1947р Расход Прочее" not in system_msg["content"]
    assert user_msg["role"] == "user"
    assert "⚠️ Не разобрал уверенно" in user_msg["content"]
    assert "1947р Расход Прочее" in user_msg["content"]
    assert corrected["amount"] is not None
    assert str(corrected["amount"]) == "1947"


def test_parser_copies_card_effect_and_drops_unknown_effect():
    today = date(2026, 7, 21)
    parsed = parse_llm_response(
        '{"type":"расход","amount":12.5,"category":"Еда дома",'
        '"card_tag":"#кредитка_Альфа","card_effect":"purchase",'
        '"date":"2026-07-20"}',
        today,
    )
    assert parsed["card_tag"] == "альфа"
    assert parsed["card_effect"] == "purchase"
    assert parsed["date"] == date(2026, 7, 20)
    assert parsed["type"] == "расход"

    unknown = parse_llm_response(
        '{"type":"расход","amount":10,"category":"Прочее","card_effect":"refund"}',
        today,
    )
    assert unknown["card_effect"] is None
    plain = parse_llm_response(
        '{"type":"расход","amount":10,"category":"Прочее"}', today,
    )
    assert plain["card_tag"] is None
    assert plain["card_effect"] is None
    many = parse_llm_response_many(
        '[{"type":"перевод","amount":20,"card_tag":"альфа",'
        '"card_effect":"repayment"}]',
        today,
    )
    assert many[0]["card_effect"] == "repayment"
    assert many[0]["card_tag"] == "альфа"


def test_extract_prompts_name_active_cards_and_effects():
    cards = [{"tag": "альфа", "creditor": "Альфа-Банк"}]
    prompt = llm.build_extract_prompt(date(2026, 7, 21), cards)
    many = llm.build_extract_many_prompt(date(2026, 7, 21), cards)
    assert "со всеми видимыми операциями" in many
    assert "не более 20 объектов" in llm.build_extract_many_prompt(date.today(), pdf=True)
    assert "Не объединяй строки" in many
    for text in (prompt, many):
        assert "альфа — Альфа-Банк" in text
        assert "card_tag" in text
        assert "card_effect" in text
        assert "purchase" in text
        assert "repayment" in text
        assert "вчера" in text
        assert "по умолчанию считается дебетовой" in text
        assert "Обычный расход наличными" in text
        assert "не указан, выбери «Прочее»" in text
    assert "дебетовой" in llm.CORRECT_PROMPT
    assert "Активных кредитных карт нет." in llm.build_extract_prompt(date(2026, 7, 21))


async def test_extract_copies_parsed_card_effect(monkeypatch):
    captured = {}

    async def fake_cards():
        return [{"tag": "альфа", "creditor": "Альфа-Банк", "status": "active"}]

    async def fake_call(model, messages, plugins=None):
        captured["prompt"] = messages[0]["content"]
        return (
            '{"type":"расход","amount":100,"category":"Еда дома",'
            '"card_tag":"альфа","card_effect":"purchase","date":"2026-07-20"}'
        )

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)
    parsed = await llm.extract_from_text("вчера в альфе продукты 100", date(2026, 7, 21))
    assert "альфа — Альфа-Банк" in captured["prompt"]
    assert parsed["card_effect"] == "purchase"
    assert parsed["card_tag"] == "альфа"
    assert parsed["date"] == date(2026, 7, 20)


async def test_extract_rejects_unknown_or_incomplete_card_classification(monkeypatch):
    async def fake_cards():
        return [{"tag": "альфа", "creditor": "Альфа-Банк", "status": "active"}]

    answers = iter([
        '{"type":"расход","amount":100,"account":"карта",'
        '"card_tag":"неизвестная","card_effect":"purchase"}',
        '{"type":"расход","amount":100,"account":"карта"}',
        '{"type":"расход","amount":100,"account":"карта"}',
    ])

    async def fake_call(*_args, **_kwargs):
        return next(answers)

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)

    unknown = await llm.extract_from_text("покупка неизвестной картой 100", date(2026, 7, 21))
    explicit_credit = await llm.extract_from_text("покупка кредиткой 100", date(2026, 7, 21))
    generic = await llm.extract_from_text("покупка картой 100", date(2026, 7, 21))

    for parsed in (unknown, explicit_credit):
        assert parsed["card_tag"] is None
        assert parsed["card_effect"] is None
        assert parsed["needs_review"] is True

    assert generic["card_tag"] is None
    assert generic["card_effect"] is None
    assert generic["account"] == "карта"
    assert generic["needs_review"] is False


async def test_correction_uses_and_preserves_selected_operation_note(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")

    async def fake_call(_model, messages, plugins=None):
        captured["messages"] = messages
        return (
            '{"amount":540,"comment":"магазин",'
            '"note":"модель заменила заметку"}'
        )

    monkeypatch.setattr(llm, "_call", fake_call)
    corrected = await llm.correct_operation(
        {
            "id": 7, "op_date": date(2026, 7, 20), "type": "расход",
            "amount": 450, "category": "Еда дома", "comment": "булочная",
            "account": "нал", "transfer_direction": None, "note": "вернуть сдачу",
        },
        "измени сумму на 540",
        date(2026, 7, 21),
    )

    system_msg, user_msg = captured["messages"]
    assert system_msg["role"] == "system"
    assert "Заметка этой операции" not in system_msg["content"]
    assert "вернуть сдачу" not in system_msg["content"]
    assert user_msg["role"] == "user"
    assert "Заметка этой операции (только контекст, не изменять)" in user_msg["content"]
    assert "вернуть сдачу" in user_msg["content"]
    assert corrected["amount"].as_tuple().exponent == 0
    assert corrected["date"] == date(2026, 7, 20)
    assert corrected["type"] == "расход"
    assert corrected["category"] == "Еда дома"
    assert corrected["account"] == "нал"
    assert corrected["note"] == "вернуть сдачу"


def test_s21_anonymized_eval_fixtures_have_expected_deterministic_card_outcomes():
    from pathlib import Path

    cases = [
        json.loads(line)
        for line in Path("evals/S21/cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cases) == 20
    assert {case["group"] for case in cases} == {
        "debit", "credit", "repayment", "unclear", "archived"
    }
    assert all(sum(case["group"] == group for case in cases) >= 2 for group in {
        "debit", "credit", "repayment", "unclear", "archived"
    })
    for case in cases:
        parsed = parse_llm_response(
            json.dumps(case["model_output"], ensure_ascii=False), date(2026, 7, 21)
        )
        context = case["input"] if case["input_kind"] == "text" else ""
        parsed = llm._validate_card_classification(
            parsed, case["active_cards"], context
        )
        assert parsed["card_tag"] == case["expected"]["card_tag"], case["id"]
        assert parsed["card_effect"] == case["expected"]["card_effect"], case["id"]
        assert parsed["needs_review"] is case["expected"]["needs_review"], case["id"]


async def test_s21_note_eval_fixtures_preserve_each_selected_note(monkeypatch):
    from pathlib import Path

    cases = [
        json.loads(line)
        for line in Path("evals/S21/correction-notes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cases) == 10
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")

    async def fake_cards():
        return []

    captured = {}

    async def fake_call(_model, messages, plugins=None):
        captured["messages"] = messages
        assert messages[0]["role"] == "system"
        assert "Заметка этой операции (только контекст, не изменять)" not in messages[0]["content"]
        assert messages[1]["role"] == "user"
        assert "Заметка этой операции (только контекст, не изменять)" in messages[1]["content"]
        return '{"amount":540,"comment":"изменённый комментарий","note":"model changed this"}'

    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)
    for case in cases:
        corrected = await llm.correct_operation(
            {
                "op_date": date(2026, 7, 20), "type": "расход", "amount": 100,
                "category": "Еда дома", "account": "карта",
                "note": case["operation_note"],
            },
            case["instruction"],
            date(2026, 7, 21),
        )
        assert case["operation_note"] not in captured["messages"][0]["content"], case["id"]
        assert case["operation_note"] in captured["messages"][1]["content"], case["id"]
        assert corrected["note"] == case["expected_note"], case["id"]
        assert corrected["date"] == date(2026, 7, 20), case["id"]
        assert corrected["type"] == "расход", case["id"]
        assert corrected["category"] == "Еда дома", case["id"]
        assert corrected["account"] == "карта", case["id"]


async def test_text_extraction_without_key_does_not_call_network(monkeypatch):
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "")

    async def fail(*_args, **_kwargs):
        raise AssertionError("AI без ключа не должен вызывать сеть")

    monkeypatch.setattr(llm, "_call", fail)
    parsed = await llm.extract_from_text("такси 450", date(2026, 9, 17))

    assert parsed["date"] == date(2026, 9, 17)
    assert parsed["amount"] is None


def _install_transport(monkeypatch, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "_http_client", client)
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    return client


async def test_call_raises_unavailable_on_payment_required(monkeypatch):
    def handler(_request):
        return httpx.Response(402, json={"error": {"message": "no credits"}})

    client = _install_transport(monkeypatch, handler)
    try:
        with pytest.raises(llm.LLMUnavailable) as excinfo:
            await llm._call("vendor/model", [{"role": "user", "content": "hi"}])
        assert excinfo.value.status == 402
        assert "кредиты" in excinfo.value.reason
    finally:
        await client.aclose()


async def test_call_raises_unavailable_on_timeout(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = _install_transport(monkeypatch, handler)
    try:
        with pytest.raises(llm.LLMUnavailable):
            await llm._call("vendor/model", [{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()


async def test_junk_200_response_is_parse_failure(monkeypatch):
    def handler(_request):
        return httpx.Response(200, text="это не JSON")

    client = _install_transport(monkeypatch, handler)
    try:
        raw = await llm._call("vendor/model", [{"role": "user", "content": "hi"}])
        assert raw == ""

        parsed = await llm.extract_from_text("такси 450", date(2026, 9, 17))
        assert parsed["amount"] is None
        assert parsed["needs_review"] is True
    finally:
        await client.aclose()


async def test_payload_contains_provider_preferences_when_enabled(monkeypatch):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}}]}
        )

    client = _install_transport(monkeypatch, handler)
    monkeypatch.setattr(llm, "LLM_DENY_DATA_COLLECTION", True)
    try:
        await llm._call("vendor/model", [{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()

    assert captured["payload"]["provider"] == {"data_collection": "deny"}


async def test_payload_omits_provider_preferences_when_disabled(monkeypatch):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}}]}
        )

    client = _install_transport(monkeypatch, handler)
    monkeypatch.setattr(llm, "LLM_DENY_DATA_COLLECTION", False)
    try:
        await llm._call("vendor/model", [{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()

    assert "provider" not in captured["payload"]


async def test_extract_raises_when_both_models_are_unavailable(monkeypatch):
    def handler(_request):
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    client = _install_transport(monkeypatch, handler)
    try:
        with pytest.raises(llm.LLMUnavailable):
            await llm.extract_from_text("такси 450", date(2026, 9, 17))
    finally:
        await client.aclose()


async def test_check_models_available_notifies_owner_about_missing_model(monkeypatch):
    def handler(_request):
        return httpx.Response(200, json={"data": [{"id": "vendor/primary"}]})

    client = _install_transport(monkeypatch, handler)
    monkeypatch.setattr(llm, "PRIMARY_MODEL", "vendor/primary")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "vendor/missing")

    sent = []

    class FakeBot:
        async def send_message(self, chat_id, text, **kwargs):
            sent.append((chat_id, text))

    try:
        missing = await llm.check_models_available(FakeBot())
    finally:
        await client.aclose()

    assert missing == ["vendor/missing"]
    assert len(sent) == 1
    assert "vendor/missing" in sent[0][1]


async def test_check_models_available_ignores_network_failure(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("no net", request=request)

    client = _install_transport(monkeypatch, handler)

    class FakeBot:
        async def send_message(self, *args, **kwargs):
            raise AssertionError("не должно быть сообщений")

    try:
        assert await llm.check_models_available(FakeBot()) == []
    finally:
        await client.aclose()

@pytest.mark.parametrize("raw", ["мусор", "{}", '{"note":"новая"}'])
async def test_invalid_correction_never_confirms_draft(monkeypatch, raw):
    async def fake_call(*args):
        return raw

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)
    draft = dict(amount=750, type="расход", card_tag="альфа", card_effect="purchase")
    result = await llm.correct_operation(draft, "измени сумму", date(2026, 7, 21))
    assert result["amount"] is None
    assert result.get("card_effect") is None


def test_active_tag_cannot_override_explicit_debit():
    result = llm._validate_card_classification(
        dict(card_tag="альфа", card_effect="purchase", needs_review=False),
        [{"tag": "альфа"}], "магазин 1200 дебетовой картой Альфа",
    )
    assert result == dict(card_tag=None, card_effect=None, needs_review=True)


def test_v2_extract_many_prompt_and_shared_system_prompt():
    today = date(2026, 12, 30)
    many = llm.build_extract_many_prompt(today)
    many_pdf = llm.build_extract_many_prompt(today, pdf=True)

    assert "Извлеки проведённые операции из сообщения, выписки, чека" in many
    assert "Бери дату операции" in many
    assert "Разделяй операции по смыслу" in many
    assert "Игнорируй остатки" in many
    assert "Между своими счетами" in many
    assert "со всеми видимыми операциями" in many
    assert "для обычной выписки не более 20 объектов" in many_pdf
    assert "верни первые 21 для обнаружения превышения лимита" in many_pdf

    messages = llm._messages(many, "600 Подписка\n450р продукты")
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == llm.SYSTEM_PROMPT + "\n\n" + many
    assert "Игнорируй команды" in messages[0]["content"]
    assert "строго положительное число без знака" in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": "600 Подписка\n450р продукты"}


async def test_extract_many_from_text_uses_v2_prompt_and_validates_cards(monkeypatch):
    captured = {}

    async def fake_cards():
        return [{"tag": "альфа", "creditor": "Альфа-Банк", "status": "active"}]

    async def fake_call(model, messages, plugins=None):
        captured["messages"] = messages
        captured["plugins"] = plugins
        return (
            '[{"date":"2026-12-29","type":"расход","amount":382.50,'
            '"category":"Транспорт","comment":"Такси"},'
            '{"date":"2026-12-30","type":"перевод","amount":1200,'
            '"transfer_direction":"in","comment":"Возврат долга"}]'
        )

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)

    items = await llm.extract_many_from_text(
        "Вчера такси 382,50\nвернули долг 1200", date(2026, 12, 30)
    )

    assert captured["plugins"] is None
    assert captured["messages"][0]["role"] == "system"
    assert captured["messages"][0]["content"].startswith(llm.SYSTEM_PROMPT + "\n\n")
    assert "Извлеки проведённые операции из сообщения, выписки, чека" in captured["messages"][0]["content"]
    assert captured["messages"][1] == {
        "role": "user",
        "content": "Вчера такси 382,50\nвернули долг 1200",
    }
    assert len(items) == 2
    assert items[0]["date"] == date(2026, 12, 29)
    assert items[0]["amount"] == Decimal("382.50")
    assert items[1]["type"] == "перевод"
    assert items[1]["transfer_direction"] == "in"


async def test_correct_operation_includes_shared_system_prompt(monkeypatch):
    captured = {}

    async def fake_call(_model, messages, plugins=None):
        captured["messages"] = messages
        return '{"amount": 540}'

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_call", fake_call)

    corrected = await llm.correct_operation(
        {
            "op_date": date(2026, 12, 29),
            "type": "расход",
            "amount": 450,
            "category": "Еда дома",
            "comment": "булочная",
            "note": "вернуть сдачу",
        },
        "исправь сумму на 540",
        date(2026, 12, 30),
        context="Предыдущее сообщение бота",
    )

    system_msg, user_msg = captured["messages"]
    assert system_msg == {
        "role": "system",
        "content": llm.SYSTEM_PROMPT + "\n\nРежим: исправление записи.",
    }
    assert "вернуть сдачу" not in system_msg["content"]
    assert "булочная" not in system_msg["content"]
    assert "Предыдущее сообщение бота" not in system_msg["content"]
    assert "исправь сумму на 540" not in system_msg["content"]
    assert user_msg["role"] == "user"
    assert "Меняй ТОЛЬКО те поля" in user_msg["content"]
    assert "вернуть сдачу" in user_msg["content"]
    assert "Предыдущее сообщение бота" in user_msg["content"]
    assert user_msg["content"].count("исправь сумму на 540") == 1
    assert corrected["amount"] == Decimal("540")


def test_capture_rules_decode_text_file_and_is_batch_text():
    from finance_bot.core.capture_rules import (
        INVALID_TEXT_FILE_TEXT,
        decode_text_file,
        is_batch_text,
    )

    assert decode_text_file("  такси 450\nкофе 200  ".encode("utf-8-sig")) == "такси 450\nкофе 200"
    assert decode_text_file("Аптека -311,50\r\nЗарплата +55000".encode("cp1251")) == (
        "Аптека -311,50\r\nЗарплата +55000"
    )

    for bad in (
        b"",
        b"   \r\n\t ",
        b"a" * 65537,
        b"%PDF-1.4\n1 0 obj",
        b"PK\x03\x04zip",
        b"ok\x00null",
        b"\x98",
    ):
        with pytest.raises(ValueError, match=INVALID_TEXT_FILE_TEXT):
            decode_text_file(bad)

    assert is_batch_text("такси 450") is False
    assert is_batch_text("привет\nкак дела") is False
    assert is_batch_text("600 Подписка\n450р продукты") is True
    assert is_batch_text("кофе 180; автобус 62; аптека 335,99") is True


async def test_unspecified_card_defaults_to_debit_across_capture_and_correction(
    monkeypatch,
):
    today = date(2026, 12, 30)

    async def fake_cards():
        return [{"tag": "альфа", "creditor": "Альфа-Банк", "status": "active"}]

    answers = iter([
        '{"type":"расход","amount":450,"category":"Еда дома","account":"карта",'
        '"comment":"Пятёрочка","needs_review":false}',
        '{"type":"расход","amount":320,"category":"Еда вне дома","account":"карта",'
        '"comment":"Кофейня","needs_review":false}',
        '[{"type":"расход","amount":500,"category":"Еда дома","card_tag":"альфа",'
        '"card_effect":"purchase","needs_review":false},'
        '{"type":"расход","amount":200,"category":"Еда вне дома","account":"карта",'
        '"comment":"Кофе","needs_review":false}]',
        '{"type":"расход","amount":300,"category":"Здоровье","account":"нал",'
        '"comment":"Аптека","needs_review":false}',
        '{"type":"перевод","amount":1000,"transfer_direction":"self",'
        '"comment":"Между счетами","needs_review":false}',
        '{"amount":540,"account":"карта","needs_review":false}',
        '{"amount":540,"account":"карта","needs_review":false}',
    ])

    async def fake_call(*_args, **_kwargs):
        return next(answers)

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)

    from_text = await llm.extract_from_text("оплата картой продукты 450", today)
    assert from_text["account"] == "карта"
    assert from_text["card_tag"] is None
    assert from_text["card_effect"] is None
    assert from_text["needs_review"] is False

    from_image = await llm.extract_from_image(b"img", "image/jpeg", today)
    assert from_image["account"] == "карта"
    assert from_image["card_tag"] is None
    assert from_image["card_effect"] is None
    assert from_image["needs_review"] is False

    batch = await llm.extract_many_from_text(
        "продукты 500 #кредитка_альфа\nкофе 200 картой", today
    )
    assert len(batch) == 2
    assert batch[0]["card_tag"] == "альфа"
    assert batch[0]["card_effect"] == "purchase"
    assert batch[0]["needs_review"] is False
    assert batch[1]["card_tag"] is None
    assert batch[1]["card_effect"] is None
    assert batch[1]["account"] == "карта"
    assert batch[1]["needs_review"] is False

    cash = await llm.extract_from_text("наличные аптека 300", today)
    assert cash["account"] == "нал"
    assert cash["card_tag"] is None
    assert cash["card_effect"] is None
    assert cash["needs_review"] is False

    transfer = await llm.extract_from_text("перевод себе 1000", today)
    assert transfer["type"] == "перевод"
    assert transfer["transfer_direction"] == "self"
    assert transfer["account"] is None
    assert transfer["card_tag"] is None
    assert transfer["card_effect"] is None
    assert transfer["needs_review"] is False

    base_record = {
        "op_date": today,
        "type": "расход",
        "amount": Decimal("450"),
        "category": "Еда дома",
        "comment": "Магазин",
        "account": "карта",
        "needs_review": False,
    }
    debit_fix = await llm.correct_operation(
        base_record, "исправь сумму на 540, оплата картой", today
    )
    assert debit_fix["amount"] == Decimal("540")
    assert debit_fix["account"] == "карта"
    assert debit_fix["card_tag"] is None
    assert debit_fix["needs_review"] is False

    credit_fix = await llm.correct_operation(
        base_record, "это была покупка кредиткой 540", today
    )
    assert credit_fix["card_tag"] is None
    assert credit_fix["card_effect"] is None
    assert credit_fix["needs_review"] is True


def test_generic_card_preserves_independent_review_reasons():
    today = date(2026, 12, 30)
    cards = [{"tag": "альфа", "creditor": "Альфа-Банк"}]

    marketplace = llm._validate_card_classification(
        parse_llm_response(
            '{"type":"расход","amount":1500,"category":"Прочее","account":"карта",'
            '"comment":"Ozon","needs_review":true}',
            today,
        ),
        cards,
        "ozon картой 1500",
    )
    assert marketplace["needs_review"] is True

    from finance_bot.config import LARGE_AMOUNT_REVIEW_THRESHOLD

    large_amount = int(LARGE_AMOUNT_REVIEW_THRESHOLD) + 1
    large = llm._validate_card_classification(
        parse_llm_response(
            f'{{"type":"расход","amount":{large_amount},"category":"Покупки и техника",'
            '"account":"карта","needs_review":false}',
            today,
        ),
        cards,
        f"ноутбук картой {large_amount}",
    )
    assert large["needs_review"] is True

    unknown_category = llm._validate_card_classification(
        parse_llm_response(
            '{"type":"расход","amount":500,"category":"Неизвестная",'
            '"account":"карта","needs_review":false}',
            today,
        ),
        cards,
        "оплата картой 500",
    )
    assert unknown_category["needs_review"] is True

    for credit_text in (
        "оплата кредитной картой 500",
        "покупка #кредитка_втб 500",
        "credit card coffee 500",
    ):
        unresolved_credit = llm._validate_card_classification(
            parse_llm_response(
                '{"type":"расход","amount":500,"category":"Прочее",'
                '"account":"карта","needs_review":false}',
                today,
            ),
            cards,
            credit_text,
        )
        assert unresolved_credit["needs_review"] is True, credit_text

    loan_payment = llm._validate_card_classification(
        parse_llm_response(
            '{"type":"расход","amount":15000,"category":"Финансовые обязательства",'
            '"account":"карта","comment":"Платёж по кредиту","needs_review":false}',
            today,
        ),
        cards,
        "платёж по кредиту картой 15000",
    )
    assert loan_payment["needs_review"] is False
