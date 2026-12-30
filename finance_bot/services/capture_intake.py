"""Общий конвейер захвата операций из текста и файлов для TMA и бота.

Сервис не зависит от Telegram-типов: транспорт передаёт только байты,
текст, ключ идемпотентности и (необязательно) бота для уведомлений бюджета.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import secrets
from datetime import date
from decimal import Decimal

from finance_bot.api import schemas
from finance_bot.core.capture_rules import (
    BATCH_GONE_TEXT,
    FILE_TOO_LARGE_TEXT,
    INVALID_TEXT_FILE_TEXT,
    MAX_TELEGRAM_FILE_BYTES,
    PDF_CORRUPT_TEXT,
    REPEAT_FILE_TEXT,
    SCREENSHOT_BATCH_SIZE,
    UNSUPPORTED_FILE_TEXT,
    batch_result,
    confirmation_text,
    decode_text_file,
    fmt_saved_amount,
    has_pdf_structure,
    is_batch_text,
)
from finance_bot.core.credit_cards import (
    normalize_card_tag,
    parse_credit_card_command,
)
from finance_bot.core.dates import (
    effective_today,
    resolve_relative_date,
    split_explicit_date_prefix,
)
from finance_bot.core.local_batch import parse_local_batch, parse_local_single
from finance_bot.core.parsing import parse_quick_amount, validate_operation_date
from finance_bot.core.subscriptions import format_subscription_amount
from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.database.queries._common import _transaction
from finance_bot.services import budget as budget_service
from finance_bot.services import llm
from finance_bot.services.capture_intents import dispatch_text_intent, is_explicit_correction

logger = logging.getLogger(__name__)

TMA_SOURCE_CHAT_ID = -2_000_000_001
TMA_SOURCE = "tma-быстрый-ввод"
TMA_FILE_SOURCE = "tma-чек"
TMA_LIST_SOURCE = "tma-список"

_CLARIFY = {
    "дебетовая карта": (
        "Указаны дебетовая карта и тег кредитки. Уточни карту и отправь ещё раз."
    ),
    "сумма": "Не разобрал сумму карты. Напиши одну сумму больше нуля.",
    "направление": (
        "Тег карты не говорит, покупка это или погашение. "
        "Для покупки укажи категорию, для возврата долга — слово «погашение»."
    ),
    "несколько карт": "В одном сообщении можно указать только одну карту.",
}

# Незавершённые пакеты живут в памяти процесса, как и в боте: подтверждение
# относится к последним минутам, а ключ идемпотентности не даёт повторить
# запрос и получить второй пакет.
_pending_batches: dict[str, dict] = {}
_key_locks: dict[str, list] = {}


def _llm_unavailable_message(error: llm.LLMUnavailable) -> str:
    return (
        f"ИИ сейчас недоступен ({error.reason}). "
        "Попробуй позже или запиши операцию вручную."
    )


def _missing_card_text(tag: str | None) -> str:
    name = f"#кредитка_{tag}" if tag else "с таким тегом"
    return (
        f"Нет активной карты {name}. "
        "Зарегистрируй её в разделе «Долги»: банк, тег и текущий долг. "
        "Проценты и комиссии сами не считаются."
    )


def _balance_with_kopecks(value: Decimal) -> str:
    quantized = Decimal(value).quantize(Decimal("0.01"))
    formatted = f"{quantized:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"


def source_ids(key: str) -> tuple[int, int]:
    """Стабильные числовые ID источника для идемпотентной вставки."""
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    message_id = int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)
    return TMA_SOURCE_CHAT_ID, message_id


def _fingerprint(arguments: dict) -> str:
    return hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).hexdigest()


async def run_idempotent(scope: str, key: str, arguments: dict, action):
    """Выполняет действие один раз для ключа и запоминает ответ."""
    db_key = f"{scope}:{key}"
    fingerprint = _fingerprint(arguments)
    entry = _key_locks.get(db_key)
    if entry is None:
        entry = [asyncio.Lock(), 0]
        _key_locks[db_key] = entry
    entry[1] += 1
    try:
        async with entry[0]:
            stored = await queries.get_idempotent_response(db_key)
            if stored is None and scope == "capture:text":
                # A crash can leave only the receipt committed with the subscription.
                stored = await queries.get_idempotent_response(f"subscription:{db_key}")
            if stored is not None:
                status, record = stored
                if record.get("fingerprint") != fingerprint:
                    return 409, {"error": "Этот ключ уже использован для другого запроса."}
                return status, record["result"]
            status, payload = await action()
            cacheable = (
                200 <= status < 300
                and payload.get("status") not in {
                    "llm_unavailable", "invalid", "error", "failed", "empty", "too_large",
                }
            )
            if cacheable:
                await queries.save_idempotent_response(
                    db_key, status, {"fingerprint": fingerprint, "result": payload}
                )
            return status, payload
    finally:
        entry[1] -= 1
        if entry[1] == 0:
            _key_locks.pop(db_key, None)


def _operation_view(op: dict) -> dict:
    return {
        "type": op["type"],
        "amount": op["amount"],
        "category": op.get("category"),
        "comment": op.get("comment"),
        "date": op.get("op_date") or op.get("date"),
        "needs_review": op.get("needs_review"),
        "transfer_direction": op.get("transfer_direction"),
    }


def _normalized_operation(parsed: dict) -> tuple[str, str | None]:
    raw_type = parsed.get("type")
    type_ = raw_type if raw_type in ("расход", "доход", "перевод") else "расход"
    direction = None
    if type_ == "перевод":
        direction = parsed.get("transfer_direction") or "out"
    return type_, direction


def is_empty_parsed(parsed: dict | None) -> bool:
    """Пустой разбор: суммы или даты нет — значит, операцию не распознали."""
    if not isinstance(parsed, dict):
        return True
    amount = parsed.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)):
        return True
    if isinstance(amount, float) and not math.isfinite(amount):
        return True
    if isinstance(amount, Decimal) and not amount.is_finite():
        return True
    if amount <= 0:
        return True
    if parsed.get("intent") != "subscription" and not isinstance(parsed.get("date"), date):
        return True
    return False


def format_unrecognized_amount(parsed: dict | None) -> str:
    raw_amount = parsed.get("amount") if isinstance(parsed, dict) else None
    if isinstance(raw_amount, bool) or not isinstance(raw_amount, (int, float, Decimal)):
        return "?"
    if isinstance(raw_amount, float) and not math.isfinite(raw_amount):
        return "?"
    if isinstance(raw_amount, Decimal) and not raw_amount.is_finite():
        return "?"
    if raw_amount == 0:
        return "?"
    return fmt_saved_amount(raw_amount)


_is_empty = is_empty_parsed


def _parsed_tag(parsed: dict) -> str | None:
    raw = parsed.get("card_tag")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return normalize_card_tag(raw)
    except ValueError:
        return raw.strip().casefold()


async def _is_suspected(parsed: dict) -> bool:
    if _is_empty(parsed) or parsed.get("intent") == "subscription":
        return False
    type_, _ = _normalized_operation(parsed)
    candidate = await queries.find_possible_duplicates(
        parsed["date"], parsed["amount"], type_, parsed.get("category")
    )
    return candidate is not None


def _parsed_for_operation(parsed: dict) -> dict:
    type_, direction = _normalized_operation(parsed)
    return {
        "intent": "operation",
        "date": parsed["date"],
        "type": type_,
        "amount": parsed["amount"],
        "category": parsed.get("category"),
        "comment": parsed.get("comment"),
        "account": parsed.get("account"),
        "transfer_direction": direction,
        "needs_review": bool(parsed.get("needs_review")),
        "card_tag": parsed.get("card_tag"),
        "card_effect": parsed.get("card_effect"),
    }


async def _run_or_defer(after_commit, func, *args) -> None:
    if after_commit is None:
        await func(*args)
    else:
        after_commit.append((func, args))


async def _post_card_line(
    parsed: dict,
    *,
    source: str,
    chat_id: int,
    message_id: int,
    item_index: int,
    bot,
    after_commit: list | None = None,
) -> dict:
    tag = _parsed_tag(parsed)
    card = await queries.find_credit_card(tag or "")
    if card is None:
        return {
            "status": "error",
            "message": _missing_card_text(tag),
            "saved": False,
        }
    effect = parsed.get("card_effect")
    amount = parsed.get("amount")
    op_date = parsed.get("date")
    try:
        operation, replayed = await queries.post_card_operation(
            debt_id=card["id"],
            effect=effect,
            amount=amount,
            op_date=op_date,
            category=parsed.get("category"),
            comment=parsed.get("comment"),
            source=source,
            source_chat_id=chat_id,
            source_message_id=message_id,
            source_item_index=item_index,
        )
    except queries.DebtPaymentError as exc:
        return {"status": "error", "message": f"⚠️ {exc}", "saved": False}
    if replayed:
        return {
            "status": "replayed",
            "saved": False,
            "operation": schemas.operation_json(operation),
            "message": "Операция уже записана.",
        }
    stored = await queries.get_debt(card["id"])
    balance = stored["balance"] if stored is not None else card["balance"]
    balance_text = _balance_with_kopecks(balance)
    if effect == "purchase":
        category_part = (
            f" · {parsed.get('category')}"
            if isinstance(parsed.get("category"), str) and parsed.get("category")
            else ""
        )
        message = (
            f"✅ Покупка {amount}{category_part} по карте {card['creditor']}. "
            "Свои деньги не списал, долг карты теперь "
            f"{balance_text}."
        )
    else:
        message = (
            f"✅ Погашение {amount} по карте {card['creditor']}. "
            "Расходы и собственные деньги уменьшились на эту сумму. "
            f"Долг карты теперь {balance_text}."
        )
    await _run_or_defer(
        after_commit, budget_service.notify_after_new_expense, bot, op_date
    )
    return {
        "status": "saved",
        "saved": True,
        "operation": schemas.operation_json(operation),
        "message": message,
    }


async def _save_one(
    parsed: dict,
    *,
    source: str,
    chat_id: int,
    message_id: int,
    item_index: int,
    bot,
    check_duplicate: bool,
    suspected_duplicate: bool = False,
    after_commit: list | None = None,
) -> dict:
    if _is_empty(parsed):
        return {"status": "unrecognized", "saved": False}
    if parsed.get("intent") == "subscription":
        # A subscription has no source columns. Commit its receipt alongside the insert.
        receipt = f"capture:subscription:{chat_id}:{message_id}:{item_index}"
        async with _transaction(get_pool()):
            stored = await queries.get_idempotent_response(receipt)
            if stored is not None:
                return stored[1]
            result = await save_subscription(parsed)
            if result.get("saved"):
                await queries.save_idempotent_response(receipt, 200, result)
            return result
    normalized = _parsed_for_operation(parsed)
    type_, direction = normalized["type"], normalized["transfer_direction"]
    duplicate_id = None
    if check_duplicate or suspected_duplicate:
        duplicate_id = await queries.find_possible_duplicates(
            normalized["date"], normalized["amount"], type_,
            normalized["category"],
        )
    duplicate = bool(duplicate_id is not None or suspected_duplicate)

    card_effect = normalized.get("card_effect")
    card_tag = _parsed_tag(normalized)
    if (
        not normalized["needs_review"]
        and card_effect in {"purchase", "repayment"}
        and card_tag is not None
    ):
        result = await _post_card_line(
            normalized,
            source=source,
            chat_id=chat_id,
            message_id=message_id,
            item_index=item_index,
            bot=bot,
            after_commit=after_commit,
        )
        if result["status"] == "replayed":
            return result
        result["duplicate"] = duplicate
        result["duplicate_id"] = duplicate_id
        return result

    try:
        op_id, replayed = await queries.insert_operation_once(
            op_date=normalized["date"],
            type_=normalized["type"],
            amount=normalized["amount"],
            category=normalized["category"] if normalized["type"] != "перевод" else None,
            comment=normalized["comment"],
            account=normalized["account"],
            source=source,
            needs_review=normalized["needs_review"],
            transfer_direction=direction,
            source_chat_id=chat_id,
            source_message_id=message_id,
            source_item_index=item_index,
        )
    except queries.DebtPaymentError as exc:
        return {"status": "error", "message": f"⚠️ {exc}", "saved": False}
    if replayed:
        operation = await queries.get_operation(op_id)
        return {
            "status": "replayed",
            "saved": False,
            "operation": (
                schemas.operation_json(operation) if operation is not None else None
            ),
            "message": "Операция уже записана.",
        }
    operation = await queries.get_operation(op_id)
    if operation is None:
        return {"status": "error", "message": "Не удалось прочитать операцию.", "saved": False}
    if normalized["type"] == "расход":
        await _run_or_defer(
            after_commit, budget_service.notify_after_new_expense,
            bot, normalized["date"],
        )
    message = confirmation_text(
        _operation_view(operation), duplicate=duplicate,
        review_hint="Проверь операцию в «Истории»."
    )
    return {
        "status": "saved",
        "saved": True,
        "operation": schemas.operation_json(operation),
        "duplicate": duplicate,
        "duplicate_id": duplicate_id,
        "message": message,
    }


async def save_subscription(parsed: dict) -> dict:
    amount = parsed.get("amount")
    title = parsed.get("title")
    if amount is None or amount <= 0 or not title:
        return {
            "status": "unrecognized",
            "saved": False,
            "message": "⚠️ Не разобрал платёж — укажи название и сумму.",
        }
    period = parsed.get("period") if parsed.get("period") in {"monthly", "yearly"} \
        else "monthly"
    next_charge = parsed.get("next_charge")
    if next_charge is None:
        from finance_bot.core.subscriptions import next_charge_after

        next_charge = next_charge_after(effective_today(), period)
    subscription = await queries.insert_subscription(
        title=title,
        amount=amount,
        period=period,
        next_charge=next_charge,
        category=parsed.get("category") or "Подписки",
        comment=parsed.get("comment"),
    )
    period_label = "/год" if period == "yearly" else "/мес"
    text = (
        f"✅ Платёж: {title} — "
        f"{format_subscription_amount(amount)}{period_label}, "
        f"следующее списание {next_charge:%d.%m}"
    )
    if parsed.get("subscription_defaults"):
        text += "\n⚠️ Период и дату уточни во вкладке «Платежи»."
    return {
        "status": "saved",
        "saved": True,
        "subscription": schemas.subscription_json(subscription),
        "message": text,
    }


async def _save_batch(
    items: list[dict],
    suspected: list[bool],
    *,
    source: str,
    chat_id: int,
    message_id: int,
    bot,
) -> tuple[int, str | None, list[dict]]:
    saved = 0
    messages: list[str] = []
    notifications: list = []
    try:
        async with get_pool().transaction():
            for offset in range(0, len(items), SCREENSHOT_BATCH_SIZE):
                for position, parsed in enumerate(
                    items[offset:offset + SCREENSHOT_BATCH_SIZE], start=offset
                ):
                    if _is_empty(parsed):
                        continue
                    result = await _save_one(
                        parsed,
                        source=source,
                        chat_id=chat_id,
                        message_id=message_id,
                        item_index=position,
                        bot=bot,
                        check_duplicate=False,
                        suspected_duplicate=suspected[position],
                        after_commit=notifications,
                    )
                    if result.get("status") == "error":
                        raise queries.DebtPaymentError(
                            result.get("message", "ошибка записи").removeprefix("⚠️ ")
                        )
                    if result.get("saved"):
                        saved += 1
                        if result.get("message"):
                            messages.append(result["message"])
    except queries.DebtPaymentError as exc:
        return 0, (
            f"⚠️ {exc}. Ничего из списка не записал. "
            "Проверь суммы и отправь список ещё раз."
        ), []
    except Exception:
        logger.exception("Не удалось сохранить пакет TMA %s", message_id)
        return -1, None, []
    for func, args in notifications:
        try:
            await func(*args)
        except Exception:
            logger.exception("Не удалось отправить уведомление бюджета")
    return saved, None, messages


async def _finish_capture_text(
    parsed: dict,
    *,
    text: str,
    raw_text: str,
    key: str,
    today: date,
    bot,
    chat_id: int,
    message_id: int,
    explicit_date,
) -> dict:
    """Общая запись текстовой операции: локальный парсер и ИИ идут сюда."""
    if parsed.get("intent") == "subscription":
        if explicit_date is not None:
            parsed["next_charge"] = explicit_date
        async with _transaction(get_pool()):
            result = await save_subscription(parsed)
            if result.get("saved"):
                await queries.save_idempotent_response(
                    f"subscription:capture:text:{key}", 200,
                    {"fingerprint": _fingerprint({"text": raw_text}), "result": result},
                )
            return result
    resolved_date = explicit_date or resolve_relative_date(text, today)
    if resolved_date is not None:
        parsed["date"], date_needs_review = validate_operation_date(
            resolved_date, today
        )
        parsed["needs_review"] = (
            bool(parsed.get("needs_review")) or date_needs_review
        )
    if (
        not parsed.get("needs_review")
        and not (
            parsed.get("card_effect") in {"purchase", "repayment"} and _parsed_tag(parsed)
        )
        and "#кредитка_" in text.casefold().replace("ё", "е")
    ):
        card_result = await _card_command(text, key=key, bot=bot)
        if card_result is not None:
            return card_result
    result = await _save_one(
        parsed, source=TMA_SOURCE, chat_id=chat_id, message_id=message_id,
        item_index=0, bot=bot, check_duplicate=True,
    )
    if result.get("status") == "unrecognized":
        amount_text = format_unrecognized_amount(parsed)
        result["message"] = (
            "⚠️ Не разобрал уверенно.\n"
            "Проверь сумму и категорию в ручной форме.\n"
            f"Понял так: {amount_text} / {(parsed.get('type') if isinstance(parsed, dict) else None) or '?'}"
        )
        draft = {
            key_: (str(value) if isinstance(value, (date, Decimal)) else value)
            for key_, value in (parsed.items() if isinstance(parsed, dict) else ())
        }
        draft["amount"] = None
        result["draft"] = draft
    return result


async def capture_text(
    text: str, *, key: str, bot=None, today: date | None = None
) -> dict:
    today = today or effective_today()
    raw_text = text
    text = (text or "").strip()
    chat_id, message_id = source_ids("text:" + key)
    if is_batch_text(text) and not is_explicit_correction(text):
        local_items = parse_local_batch(text, today)
        if local_items is not None:
            _, result = await _capture_items(
                local_items, chat_id=chat_id, message_id=message_id, bot=bot,
            )
            return result
        if not llm.is_available():
            return {"status": "llm_unavailable", "saved": False,
                    "message": "ИИ-захват не настроен. Запиши операции вручную."}
        try:
            items = await llm.extract_many_from_text(text, today)
        except llm.LLMUnavailable as error:
            return {"status": "llm_unavailable", "saved": False,
                    "message": _llm_unavailable_message(error)}
        _, result = await _capture_items(
            items, chat_id=chat_id, message_id=message_id, bot=bot,
        )
        return result
    if parse_quick_amount(text) is not None:
        parsed = {
            "intent": "operation",
            "date": today,
            "type": "расход",
            "amount": parse_quick_amount(text),
            "category": "Прочее",
            "comment": None,
            "account": None,
            "transfer_direction": None,
            "needs_review": True,
        }
        return await _save_one(
            parsed, source=TMA_SOURCE, chat_id=chat_id, message_id=message_id,
            item_index=0, bot=bot, check_duplicate=True,
        )
    intent = await dispatch_text_intent(text, key=key, bot=bot, today=today)
    if intent is not None:
        return intent
    explicit_date, text_for_llm = split_explicit_date_prefix(text, today)
    local_parsed = parse_local_single(text, today)
    if local_parsed is not None:
        return await _finish_capture_text(
            local_parsed, text=text, raw_text=raw_text, key=key, today=today,
            bot=bot, chat_id=chat_id, message_id=message_id,
            explicit_date=explicit_date,
        )
    if not llm.is_available():
        return await _card_or_unavailable(text, key=key, bot=bot)
    try:
        parsed = await llm.extract_from_text(text_for_llm or text, today)
    except llm.LLMUnavailable as error:
        return await _card_or_unavailable(text, key=key, bot=bot, llm_error=error)
    return await _finish_capture_text(
        parsed, text=text, raw_text=raw_text, key=key, today=today,
        bot=bot, chat_id=chat_id, message_id=message_id,
        explicit_date=explicit_date,
    )


async def _card_or_unavailable(
    text: str, *, key: str, bot, llm_error: llm.LLMUnavailable | None = None
) -> dict:
    card_result = await _card_command(text, key=key, bot=bot)
    if card_result is not None:
        return card_result
    if llm_error is None:
        message = "ИИ-захват не настроен. Запиши операцию вручную."
    else:
        message = _llm_unavailable_message(llm_error)
    return {
        "status": "llm_unavailable",
        "saved": False,
        "message": message,
        "draft": {"date": effective_today().isoformat(), "amount": None},
    }


async def _card_command(text: str, *, key: str, bot) -> dict | None:
    command = parse_credit_card_command(text)
    if command is None:
        return None
    if command["status"] == "clarify":
        return {
            "status": "error",
            "saved": False,
            "message": _CLARIFY[command["reason"]],
        }
    card = await queries.find_credit_card(command["tag"])
    if card is None:
        return {
            "status": "error",
            "saved": False,
            "message": _missing_card_text(command["tag"]),
        }
    chat_id, message_id = source_ids("text:" + key)
    try:
        operation, replayed = await queries.post_card_operation(
            debt_id=card["id"],
            effect=command["status"],
            amount=command["amount"],
            op_date=effective_today(),
            category=command.get("category"),
            comment=text.strip(),
            source="tma-карта",
            source_chat_id=chat_id,
            source_message_id=message_id,
            source_item_index=0,
        )
    except queries.DebtPaymentError as exc:
        return {"status": "error", "saved": False, "message": f"⚠️ {exc}"}
    if replayed:
        return {
            "status": "replayed",
            "saved": False,
            "operation": schemas.operation_json(operation),
            "message": "Операция уже записана.",
        }
    await budget_service.notify_after_new_expense(bot, effective_today())
    if command["status"] == "purchase":
        message = (
            f"✅ Покупка {command['amount']} · {command['category']} "
            f"по карте {card['creditor']}. Свои деньги не списал, "
            f"долг карты теперь увеличился."
        )
    else:
        message = (
            f"✅ Погашение {command['amount']} по карте {card['creditor']}. "
            "Расходы и собственные деньги уменьшились на эту сумму."
        )
    return {
        "status": "saved",
        "saved": True,
        "operation": schemas.operation_json(operation),
        "message": message,
    }


async def capture_file(
    data: bytes,
    mime: str,
    filename: str | None,
    *,
    file_unique_id: str,
    key: str,
    many: bool = False,
    force_repeat: bool = False,
    bot=None,
    today: date | None = None,
) -> tuple[int, dict]:
    """Возвращает HTTP-статус и полезную нагрузку результата."""
    today = today or effective_today()
    if not data:
        return 400, {"error": "Файл пустой", "status": "invalid"}
    if len(data) > MAX_TELEGRAM_FILE_BYTES:
        return 400, {"error": FILE_TOO_LARGE_TEXT, "status": "invalid"}
    text = None
    if mime == "text/plain" or (
        mime == "application/octet-stream" and (filename or "").lower().endswith(".txt")
    ):
        try:
            text = decode_text_file(data)
        except ValueError:
            return 400, {"error": INVALID_TEXT_FILE_TEXT, "status": "invalid"}
    elif mime == "application/pdf":
        if not has_pdf_structure(data):
            return 400, {"error": PDF_CORRUPT_TEXT, "status": "corrupt_pdf"}
    elif not mime.startswith("image/"):
        return 400, {"error": UNSUPPORTED_FILE_TEXT, "status": "unsupported"}
    if not llm.is_available():
        return 200, {
            "status": "llm_unavailable",
            "saved": False,
            "message": (
                "ИИ-захват не настроен. "
                "Запиши операцию вручную."
            ),
        }

    if not force_repeat:
        known = await queries.get_capture_file(file_unique_id)
        if known is not None:
            first_seen = str(known.get("first_seen_at") or "")[:10]
            return 200, {
                "status": "repeat_file",
                "saved": False,
                "first_seen": first_seen,
                "message": REPEAT_FILE_TEXT.format(first_seen=first_seen),
            }

    chat_id, message_id = source_ids("file:" + key)
    try:
        if text is not None:
            items = await llm.extract_many_from_text(text, today)
        elif mime == "application/pdf":
            items = await llm.extract_many_from_pdf(data, filename or "operations.pdf", today)
        else:
            items = await llm.extract_many_from_image(data, mime, today)
    except llm.LLMUnavailable as error:
        return 200, {
            "status": "llm_unavailable",
            "saved": False,
            "message": _llm_unavailable_message(error),
        }
    return await _capture_items(
        items, chat_id=chat_id, message_id=message_id, bot=bot,
        file_unique_id=file_unique_id, pdf=mime == "application/pdf", many=many,
    )


async def _capture_items(
    parsed_items: list[dict], *, chat_id: int, message_id: int, bot,
    file_unique_id: str | None = None, pdf: bool = False, many: bool = False,
) -> tuple[int, dict]:
    if pdf and len(parsed_items) > 20:
        return 200, {
            "status": "error",
            "saved": False,
            "message": (
                "⚠️ В PDF больше 20 операций. "
                "Раздели выписку на несколько файлов."
            ),
        }
    valid_items = [item for item in parsed_items if not _is_empty(item)]
    skipped = len(parsed_items) - len(valid_items)
    if not valid_items:
        raw_draft = (
            parsed_items[0]
            if len(parsed_items) == 1 and isinstance(parsed_items[0], dict)
            else {}
        )
        draft = {
            key: str(value) if isinstance(value, (date, Decimal)) else value
            for key, value in raw_draft.items()
        }
        if draft:
            draft["amount"] = None
        return 200, {
            "status": "empty",
            "saved": False,
            "message": "Не нашёл операций. Проверь данные или введи сумму вручную.",
            "draft": draft,
        }
    if len(valid_items) == 1 and skipped == 0 and not many:
        result = await _save_one(
            valid_items[0], source=TMA_FILE_SOURCE if file_unique_id else TMA_SOURCE,
            chat_id=chat_id, message_id=message_id, item_index=0,
            bot=bot, check_duplicate=True,
        )
        if result.get("saved") and file_unique_id:
            await queries.remember_capture_file(file_unique_id)
        return 200, result

    source = TMA_LIST_SOURCE
    suspected = [await _is_suspected(item) for item in valid_items]
    suspected_count = sum(suspected)
    if suspected_count and (not pdf or suspected_count * 2 >= len(valid_items)):
        token = secrets.token_urlsafe(12)
        _pending_batches[token] = {
            "items": valid_items,
            "suspected": suspected,
            "source": source,
            "chat_id": chat_id,
            "message_id": message_id,
            "file_unique_id": file_unique_id,
            "skipped": skipped,
            "bot": bot,
        }
        message = (
            f"⚠️ {suspected_count} из {len(valid_items)} операций похожи на уже "
            "записанные. Сохранить всё?"
        )
        if skipped:
            message += f"\nПропущу {skipped} строк с некорректной суммой или датой."
        payload = {
            "status": "needs_confirmation",
            "saved": False,
            "token": token,
            "suspected": suspected_count,
            "total": len(valid_items),
            "message": message,
        }
        if skipped:
            payload["skipped"] = skipped
        return 200, payload
    saved, error, messages = await _save_batch(
        valid_items, suspected, source=source, chat_id=chat_id,
        message_id=message_id, bot=bot,
    )
    if saved < 0:
        return 500, {
            "status": "error",
            "saved": 0,
            "message": "Не удалось записать операции. Отправь список ещё раз.",
        }
    if error:
        return 200, {"status": "error", "saved": 0, "message": error}
    if saved > 0 and file_unique_id:
        await queries.remember_capture_file(file_unique_id)
    summary = batch_result(saved)
    if skipped:
        summary += f"\n⚠️ Пропустил {skipped} строк с некорректной суммой или датой."
    payload = {
        "status": "saved",
        "saved": saved,
        "message": summary,
        "details": messages,
    }
    if skipped:
        payload["skipped"] = skipped
    return 200, payload


async def confirm_batch(token: str, action: str, *, bot=None) -> dict:
    batch = _pending_batches.pop(token, None)
    if batch is None:
        return {"status": "gone", "message": BATCH_GONE_TEXT}
    if action == "cancel":
        return {"status": "cancelled", "message": "Отменил — ничего не записал."}
    if action != "save":
        _pending_batches[token] = batch
        return {"status": "invalid", "message": "Неизвестное действие"}
    saved, error, messages = await _save_batch(
        batch["items"], batch["suspected"], source=batch["source"],
        chat_id=batch["chat_id"], message_id=batch["message_id"],
        bot=batch.get("bot") or bot,
    )
    if saved < 0:
        _pending_batches[token] = batch
        return {
            "status": "retry",
            "message": "Запись не удалась. Нажми «Сохранить всё» ещё раз.",
        }
    if error:
        return {"status": "error", "message": error}
    if saved > 0 and batch.get("file_unique_id"):
        await queries.remember_capture_file(batch["file_unique_id"])
    skipped = int(batch.get("skipped") or 0)
    summary = batch_result(saved)
    if skipped:
        summary += f"\n⚠️ Пропустил {skipped} строк с некорректной суммой или датой."
    payload = {
        "status": "saved",
        "saved": saved,
        "message": summary,
        "details": messages,
    }
    if skipped:
        payload["skipped"] = skipped
    return payload
