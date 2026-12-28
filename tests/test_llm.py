from datetime import date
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

    prompt = captured["messages"][0]["content"]
    assert "⚠️ Не разобрал уверенно" in prompt
    assert "1947р Расход Прочее" in prompt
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
        assert "Обычный расход наличными" in text
        assert "не указан, выбери «Прочее»" in text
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
        '{"type":"расход","amount":100}',
    ])

    async def fake_call(*_args, **_kwargs):
        return next(answers)

    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_active_cards_for_prompt", fake_cards)
    monkeypatch.setattr(llm, "_call", fake_call)

    unknown = await llm.extract_from_text("покупка неизвестной картой 100", date(2026, 7, 21))
    generic = await llm.extract_from_text("покупка картой 100", date(2026, 7, 21))

    for parsed in (unknown, generic):
        assert parsed["card_tag"] is None
        assert parsed["card_effect"] is None
        assert parsed["needs_review"] is True


async def test_correction_uses_and_preserves_selected_operation_note(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm, "OPENROUTER_API_KEY", "test-key")

    async def fake_call(_model, messages, plugins=None):
        captured["prompt"] = messages[0]["content"]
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

    assert "Заметка этой операции (только контекст, не изменять)" in captured["prompt"]
    assert "вернуть сдачу" in captured["prompt"]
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
        parsed = llm._validate_card_classification(
            parsed, case["active_cards"]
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

    async def fake_call(_model, messages, plugins=None):
        assert "Заметка этой операции (только контекст, не изменять)" in messages[0]["content"]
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
