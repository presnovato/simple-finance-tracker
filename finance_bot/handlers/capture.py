"""Захват операций: текст / PDF-чек / фото. Ядро frictionless capture."""

import logging
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)
from aiogram.utils.chat_action import ChatActionSender

from finance_bot.config import plural_ru
from finance_bot.core.dates import (effective_today, format_day_month,
                                    resolve_relative_date,
                                    split_explicit_date_prefix)
from finance_bot.core.parsing import parse_quick_amount, validate_operation_date
from finance_bot.core.subscriptions import (
    format_subscription_amount,
    next_charge_after,
)
from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.handlers import credit_cards, debts
from finance_bot.handlers import manual
from finance_bot.services import budget as budget_service
from finance_bot.services import llm
from finance_bot.webapp import web_app_markup

logger = logging.getLogger(__name__)

router = Router()

SCREENSHOT_BATCH_SIZE = 20
# Bot API не отдаёт getFile для файлов больше 20 МБ.
MAX_TELEGRAM_FILE_BYTES = 20 * 1024 * 1024
OPENROUTER_ALERT_SETTING = "openrouter_alert_at"
OPENROUTER_ALERT_INTERVAL = timedelta(hours=6)
LLM_UNAVAILABLE_TEXT = (
    "ИИ сейчас недоступен ({reason}). Сохранил черновик — ответь на это "
    "сообщение суммой/категорией или используй /manual."
)
EMPTY_SCREENSHOT_TEXT = (
    "🤷 Ничего не распознал на скриншоте — ни одной операции, ничего не записал.\n"
    "Пришли другой скриншот (чётче и целиком) или ответь на это сообщение "
    "суммой и категорией — например: «450 еда вне дома»."
)
EMPTY_SCREENSHOT_LIST_TEXT = (
    "🤷 Ничего не распознал на скриншоте — ни одной операции, ничего не записал.\n"
    "Пришли другой скриншот (чётче, целиком, без обрезки списка) или введи "
    "траты текстом — например: «450 еда вне дома»."
)
_awaiting_many_shot = False


def fmt_saved_amount(value: Decimal | int | float) -> str:
    """Сумма сохранённой операции с копейками: 1250.50 → «1 250,50₽».

    В отличие от ``core.dashboard.fmt_amount`` копейки не теряются: именно
    эту сумму пользователь только что записал. Целые рубли идут без «,00».
    """
    amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    if formatted.endswith(",00"):
        formatted = formatted[:-3]
    return f"{formatted}₽"


def is_many_caption(caption: str | None) -> bool:
    normalized = (caption or "").strip().lower().replace("ё", "е")
    return "список" in normalized or "за день" in normalized


async def _alert_openrouter_once(message: Message, error: llm.LLMUnavailable) -> None:
    """Одно предупреждение о 401/402 за 6 часов, без спама."""
    now = datetime.now(timezone.utc)
    last_raw = await queries.get_setting(OPENROUTER_ALERT_SETTING)
    if last_raw:
        try:
            last_at = datetime.fromisoformat(last_raw)
        except ValueError:
            last_at = None
        if last_at is not None and now - last_at < OPENROUTER_ALERT_INTERVAL:
            return
    await queries.set_setting(
        OPENROUTER_ALERT_SETTING, now.replace(microsecond=0).isoformat()
    )
    await message.answer("OpenRouter: ключ недействителен / закончились кредиты.")


async def handle_llm_unavailable(
    message: Message, error: llm.LLMUnavailable, *, source: str
) -> None:
    """Недоступность ИИ: черновик в pending_captures и понятный ответ."""
    draft = dict(llm.FALLBACK, date=effective_today())
    sent = await message.reply(LLM_UNAVAILABLE_TEXT.format(reason=error.reason))
    await queries.create_pending_capture(
        tg_message_id=sent.message_id,
        source=source,
        draft=draft,
        context=message.text or message.caption,
    )
    if error.status in (401, 402):
        await _alert_openrouter_once(message, error)


def confirmation_text(op: dict, duplicate: bool = False) -> str:
    amount = fmt_saved_amount(op["amount"])
    if op["type"] == "перевод" and op.get("transfer_direction") == "in":
        amount = f"+{amount}"
    parts = [f"✅ Записал: {op['type']} {amount}"]
    if op["type"] != "перевод" and op["category"]:
        parts[0] += f" · {op['category']}"
    if op.get("date") and op["date"] != effective_today():
        parts[0] += f" · за {format_day_month(op['date'])}"
    if op.get("comment"):
        parts.append(op["comment"])
    if op.get("needs_review"):
        parts.append("⚠️ Не уверен в разборе — проверь (reply, если что не так).")
    if duplicate:
        parts.append("❗Похоже на дубль — сегодня уже есть операция "
                     "с такой суммой.")
    return "\n".join(parts)


async def save_and_confirm(
    message: Message,
    parsed: dict,
    source: str,
    *,
    check_duplicate: bool = True,
    after_commit: list | None = None,
    context: str | None = None,
    source_item_index: int = 0,
    suspected_duplicate: bool = False,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
) -> int | None:
    if parsed.get("intent") == "subscription":
        await save_subscription_and_confirm(message, parsed)
        return None
    if parsed["amount"] is None or parsed["amount"] <= 0:
        amount = fmt_saved_amount(parsed["amount"]) if parsed["amount"] else "?"
        sent = await message.reply(
            "⚠️ Не разобрал уверенно.\n"
            "Ответь на это сообщение: сумма и категория.\n"
            f"Понял так: {amount} / {parsed['type'] or '?'}"
        )
        await queries.create_pending_capture(
            tg_message_id=sent.message_id,
            source=source,
            draft=parsed,
            context=context or message.text or message.caption,
        )
        return None

    # тип вне трёх допустимых → записываем как расход с флагом уточнения
    type_ = parsed["type"] if parsed["type"] in ("расход", "доход", "перевод") \
        else "расход"
    transfer_direction = None
    if type_ == "перевод":
        transfer_direction = parsed.get("transfer_direction") or "out"

    duplicate = suspected_duplicate
    if check_duplicate:
        duplicate = await queries.find_possible_duplicates(
            parsed["date"], parsed["amount"], type_, parsed["category"]
        ) is not None

    chat_id = source_chat_id if source_chat_id is not None else message.chat.id
    message_id = (
        source_message_id
        if source_message_id is not None
        else message.message_id
    )
    op_id, replayed = await queries.insert_operation_once(
        op_date=parsed["date"], type_=type_, amount=parsed["amount"],
        category=parsed["category"], comment=parsed["comment"],
        account=parsed["account"], source=source,
        needs_review=parsed["needs_review"],
        transfer_direction=transfer_direction,
        source_chat_id=chat_id,
        source_message_id=message_id,
        source_item_index=source_item_index,
    )
    if replayed:
        # Апдейт доставлен повторно: операция уже записана. Молчим, чтобы не
        # отправить подтверждение дважды и не задвоить уведомления бюджета.
        logger.info("Повтор апдейта: операция %s уже записана", op_id)
        return op_id if check_duplicate else None

    op = dict(parsed, type=type_, transfer_direction=transfer_direction)
    markup = None
    if duplicate:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="❌ Это дубль, удалить",
                                 callback_data=f"del:{op_id}"),
            InlineKeyboardButton(text="Оставить",
                                 callback_data=f"keep:{op_id}"),
        ]])
    async def confirm():
        sent = await message.reply(
            confirmation_text(op, duplicate=duplicate),
            reply_markup=markup,
        )
        await queries.set_tg_message_id(op_id, sent.message_id)
        if type_ == "расход":
            await budget_service.notify_after_new_expense(
                getattr(message, "bot", None), parsed["date"]
            )

    if after_commit is None:
        await confirm()
    else:
        after_commit.append(confirm)
    return op_id


async def save_subscription_and_confirm(message: Message, parsed: dict) -> None:
    amount = parsed.get("amount")
    title = parsed.get("title")
    if amount is None or amount <= 0 or not title:
        await message.reply("⚠️ Не разобрал платёж — укажи название и сумму.")
        return

    period = parsed.get("period") if parsed.get("period") in {"monthly", "yearly"} \
        else "monthly"
    next_charge = parsed.get("next_charge")
    if next_charge is None:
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
    rows = [[InlineKeyboardButton(
        text="❌ Удалить",
        callback_data=f"subdel:{subscription['id']}",
    )]]
    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    web_markup = web_app_markup("Открыть платежи", tab="subs")
    if web_markup is not None:
        markup = InlineKeyboardMarkup(
            inline_keyboard=list(markup.inline_keyboard)
            + [list(row) for row in web_markup.inline_keyboard]
        )
    await message.reply(text, reply_markup=markup)


_pending_batches: dict[int, tuple[list[dict], list[bool], int, int]] = {}


def _normalized_type(parsed: dict) -> str:
    return parsed["type"] if parsed["type"] in ("расход", "доход", "перевод") \
        else "расход"


async def _is_suspected(parsed: dict) -> bool:
    if parsed.get("amount") is None or parsed["amount"] <= 0:
        return False
    candidate = await queries.find_possible_duplicates(
        parsed["date"], parsed["amount"], _normalized_type(parsed),
        parsed["category"],
    )
    return candidate is not None


async def save_many_and_confirm(
    message: Message, parsed_items: list[dict], source: str, *,
    pdf: bool = False, source_message_id: int | None = None,
) -> bool:
    """True — если что-то сохранили; False — ждём подтверждения или отказ."""
    if not any(not is_empty_parsed(item) for item in parsed_items):
        await reply_empty_screenshot(message, source, many=True)
        return False
    if pdf and len(parsed_items) > 20:
        await message.reply(
            "⚠️ На скриншоте больше 20 операций. "
            "Раздели список на несколько снимков."
        )
        return False

    suspected_items = []
    for parsed in parsed_items:
        suspected_items.append(await _is_suspected(parsed))
    suspected = sum(suspected_items)

    original_id = source_message_id if source_message_id is not None else message.message_id
    if suspected and (not pdf or suspected * 2 >= len(parsed_items)):
        # Список держим в памяти до ответа: подтверждение живёт минуты.
        _pending_batches[message.message_id] = (
            parsed_items, suspected_items, message.chat.id, original_id
        )
        await message.reply(
            f"⚠️ {suspected} из {len(parsed_items)} операций похожи на уже "
            "записанные. Сохранить всё?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(
                    text="Сохранить всё",
                    callback_data=f"many:save:{message.message_id}",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data=f"many:cancel:{message.message_id}",
                ),
            ]]),
        )
        return False

    saved = await _save_batch(
        message, parsed_items, suspected_items, source, message.chat.id, original_id
    )
    if saved is None:
        await message.reply("Не удалось записать операции. Пришли снимок ещё раз.")
        return False
    await message.reply(_batch_result(saved))
    return saved > 0


def _batch_result(saved: int) -> str:
    if not saved:
        return "Новых операций нет."
    noun = plural_ru(saved, ("операцию", "операции", "операций"))
    return f"Сохранил {saved} {noun}."


async def _save_batch(
    message: Message, items: list[dict], suspected: list[bool],
    source: str, chat_id: int, message_id: int,
) -> int | None:
    saved = 0
    after_commit = []
    try:
        async with get_pool().transaction():
            for offset in range(0, len(items), SCREENSHOT_BATCH_SIZE):
                for position, parsed in enumerate(
                    items[offset:offset + SCREENSHOT_BATCH_SIZE], start=offset
                ):
                    if is_empty_parsed(parsed):
                        continue
                    if await _save_parsed_or_card(
                        message, parsed, source, check_duplicate=False,
                        source_item_index=position, suspected_duplicate=suspected[position],
                        source_chat_id=chat_id, source_message_id=message_id,
                        after_commit=after_commit,
                    ):
                        saved += 1
    except queries.DebtPaymentError as exc:
        await message.reply(f"⚠️ {exc}. Ничего из списка не записал. Проверь суммы и пришли снимок ещё раз.")
        return 0
    except Exception:
        logger.exception("Не удалось сохранить пакет %s", message_id)
        return None

    for notify in after_commit:
        try:
            await notify()
        except Exception:
            logger.exception("Не удалось отправить подтверждение пакета %s", message_id)
    return saved


_BATCH_GONE_TEXT = "Этого списка уже нет. Пришли скриншот ещё раз."
_EMPTY_KEYBOARD = InlineKeyboardMarkup(inline_keyboard=[])


_CARD_POST_KEYS = ("source_chat_id", "source_message_id", "source_item_index", "after_commit")


async def _try_post_parsed_card(
    message: Message, parsed: dict, source: str, **kwargs
) -> str:
    card_kwargs = {
        key: kwargs[key] for key in _CARD_POST_KEYS if key in kwargs
    }
    return await credit_cards.try_post_parsed_card(message, parsed, source=source, **card_kwargs)


async def _save_parsed_or_card(
    message: Message, parsed: dict, source: str, **kwargs
) -> bool:
    status = await _try_post_parsed_card(message, parsed, source, **kwargs)
    if status != "skip":
        return status == "posted"
    op_id = await save_and_confirm(message, parsed, source, **kwargs)
    if op_id is not None:
        return True
    return parsed.get("intent") == "subscription"


@router.callback_query(F.data.startswith("many:save:"))
async def on_many_save(callback: CallbackQuery) -> None:
    token = int(callback.data.split(":")[2])
    batch = _pending_batches.get(token)
    if batch is None or callback.message is None:
        if batch is None:
            if callback.message is not None:
                await callback.message.edit_text(
                    _BATCH_GONE_TEXT, reply_markup=_EMPTY_KEYBOARD
                )
            await callback.answer(_BATCH_GONE_TEXT, show_alert=True)
        return
    _pending_batches.pop(token, None)
    parsed_items, suspected_items, chat_id, message_id = batch
    saved = await _save_batch(
        callback.message, parsed_items, suspected_items, "бот-список", chat_id, message_id
    )
    if saved is None:
        _pending_batches[token] = batch
        await callback.answer("Запись не удалась. Нажми «Сохранить всё» ещё раз.", show_alert=True)
        return
    await callback.message.edit_text(
        _batch_result(saved),
        reply_markup=_EMPTY_KEYBOARD,
    )
    await callback.answer(_batch_result(saved))


@router.callback_query(F.data.startswith("many:cancel:"))
async def on_many_cancel(callback: CallbackQuery) -> None:
    token = int(callback.data.split(":")[2])
    batch = _pending_batches.pop(token, None)
    if batch is None:
        if callback.message is not None:
            await callback.message.edit_text(
                _BATCH_GONE_TEXT, reply_markup=_EMPTY_KEYBOARD
            )
        await callback.answer(_BATCH_GONE_TEXT, show_alert=True)
        return
    if callback.message is not None:
        await callback.message.edit_text(
            "Отменил — ничего не записал.",
            reply_markup=_EMPTY_KEYBOARD,
        )
    await callback.answer()


_REVERSED_LINKS = (
    "платёж по кредиту", "операция кредитной карты", "личный долг",
    "возврат личного долга",
)
_UNREVERSED_LINKS = ("крипто-операция",)


def undo_markup(op_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Вернуть", callback_data=f"undo:{op_id}"),
    ]])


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


async def delete_operation_from_bot(op_id: int, what: str = "") -> tuple[str, bool]:
    """Мягко удаляет операцию и возвращает текст ответа и флаг успеха.

    Жёсткий DELETE падал на операциях, на которые ссылаются долги или крипта
    (foreign keys включены). Какие остатки пересчитались, решает soft_delete:
    здесь только называем уже известные связи.
    """
    links = await queries.operation_links(op_id)
    try:
        await queries.soft_delete_operation(op_id)
    except queries.DebtPaymentError as exc:
        return f"⚠️ Не удалил операцию: {exc}", False
    head = f"🗑 Удалил: {what}." if what else "🗑 Удалил."
    lines = [
        head,
        "Вернуть — кнопка под этим сообщением или История → фильтр «Удалённые».",
    ]
    reversed_labels = [label for label in links if label in _REVERSED_LINKS]
    kept_labels = [label for label in links if label in _UNREVERSED_LINKS]
    if reversed_labels:
        lines.append("Пересчитал остатки: " + ", ".join(reversed_labels) + ".")
    if kept_labels:
        lines.append("Не пересчитал остатки: " + ", ".join(kept_labels) + ".")
    return "\n".join(lines), True


@router.callback_query(F.data.startswith("del:"))
async def on_delete(callback: CallbackQuery) -> None:
    op_id = int(callback.data.split(":")[1])
    text, deleted = await delete_operation_from_bot(op_id)
    if callback.message is not None:
        markup = undo_markup(op_id) if deleted else None
        await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("keep:"))
async def on_keep(callback: CallbackQuery) -> None:
    op_id = int(callback.data.split(":")[1])
    op = await queries.get_operation(op_id)
    if op is None:
        await callback.answer("Операция уже удалена", show_alert=True)
        return
    if callback.message is not None:
        await callback.message.edit_text(
            confirmation_text(_operation_view(op), duplicate=False),
            reply_markup=_EMPTY_KEYBOARD,
        )
    await callback.answer("Оставил")


@router.callback_query(F.data.startswith("undo:"))
async def on_undo(callback: CallbackQuery) -> None:
    op_id = int(callback.data.split(":")[1])
    try:
        restored = await queries.restore_operation(op_id)
    except queries.DebtPaymentError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    if restored is None:
        await callback.answer("Не нашёл удалённую операцию", show_alert=True)
        return
    view = _operation_view(restored)
    text = f"✅ Вернул: {view['type']} {fmt_saved_amount(view['amount'])}"
    if view["type"] != "перевод" and view.get("category"):
        text += f" · {view['category']}"
    if callback.message is not None:
        await callback.message.edit_text(text, reply_markup=_EMPTY_KEYBOARD)
        await queries.set_tg_message_id(op_id, callback.message.message_id)
    await callback.answer("Вернул")


@router.message(Command("список", "list"))
async def cmd_many_shot(message: Message) -> None:
    if not llm.is_available():
        await message.answer(
            "ИИ-захват не настроен. Для ручного ввода используй /manual."
        )
        return
    global _awaiting_many_shot
    _awaiting_many_shot = True
    await message.answer(
        "Пришли следующим сообщением скриншот — разберу все траты за день."
    )


def _consume_many_mode(caption: str | None) -> bool:
    global _awaiting_many_shot
    if is_many_caption(caption):
        _awaiting_many_shot = False
        return True
    if _awaiting_many_shot:
        _awaiting_many_shot = False
        return True
    return False


def clear_list_mode() -> None:
    """Снимает ожидание скриншота-списка после /list.

    Режим живёт ровно одно следующее сообщение: фото/документ его
    используют, любой другой текст или отмена — сбрасывают.
    """
    global _awaiting_many_shot
    _awaiting_many_shot = False


_pending_files: dict[int, dict] = {}


async def _confirm_repeat_file(
    message: Message, file_unique_id: str | None, payload: dict
) -> bool:
    """True, если файл уже присылали и мы ждём подтверждения «Записать»."""
    if not file_unique_id:
        return False
    known = await queries.get_capture_file(file_unique_id)
    if known is None:
        return False
    first_seen = str(known.get("first_seen_at") or "")[:10]
    _pending_files[message.message_id] = payload
    await message.reply(
        f"Этот чек/скриншот уже присылали {first_seen}. Записать ещё раз?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Записать",
                callback_data=f"file:save:{message.message_id}",
            ),
            InlineKeyboardButton(
                text="Не нужно",
                callback_data=f"file:skip:{message.message_id}",
            ),
        ]]),
    )
    return True


def is_empty_parsed(parsed: dict | None) -> bool:
    """Пустой разбор: суммы нет — значит, операций на снимке не распознали."""
    if not parsed:
        return True
    amount = parsed.get("amount")
    return amount is None or amount <= 0


async def reply_empty_screenshot(
    message: Message, source: str, *, many: bool = False,
    parsed: dict | None = None,
) -> None:
    """Пустой скриншот: честно говорим, что не распознали, и что делать дальше.

    Для одиночного снимка оставляем черновик на своё сообщение: пользователь
    может ответить суммой и категорией, и операция запишется без нового фото.
    Частично распознанные дата, категория и комментарий в черновик сохраняем.
    """
    if many:
        await message.reply(EMPTY_SCREENSHOT_LIST_TEXT)
        return
    sent = await message.reply(EMPTY_SCREENSHOT_TEXT)
    draft = dict(llm.FALLBACK)
    draft.update(parsed or {})
    draft["amount"] = None
    draft["date"] = draft.get("date") or effective_today()
    await queries.create_pending_capture(
        tg_message_id=sent.message_id,
        source=source,
        draft=draft,
        context=message.caption,
    )


async def _process_file(
    message: Message,
    bot: Bot,
    data: bytes,
    mime: str,
    filename: str | None,
    many: bool,
    source: str,
    *,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
) -> bool:
    """Разбирает файл; True — если сохранили хотя бы одну операцию."""
    action = (
        ChatActionSender.upload_document
        if mime == "application/pdf"
        else ChatActionSender.upload_photo
    )
    try:
        async with action(bot=bot, chat_id=message.chat.id):
            if mime == "application/pdf":
                if many:
                    parsed_items = await llm.extract_many_from_pdf(
                        data, filename or "operations.pdf", effective_today()
                    )
                else:
                    parsed = await llm.extract_from_pdf(
                        data, filename or "receipt.pdf", effective_today()
                    )
            else:
                if many:
                    parsed_items = await llm.extract_many_from_image(
                        data, mime, effective_today()
                    )
                else:
                    parsed = await llm.extract_from_image(
                        data, mime, effective_today()
                    )
    except llm.LLMUnavailable as error:
        await handle_llm_unavailable(message, error, source=source)
        return False
    if many:
        if not parsed_items:
            # Пустой список: не уходим в «не смог разобрать список», а
            # объясняем, что на снимке ничего нет, и как быть.
            await reply_empty_screenshot(message, source, many=True)
            return False
        return await save_many_and_confirm(
            message, parsed_items, source, pdf=mime == "application/pdf",
            source_message_id=source_message_id,
        )
    if is_empty_parsed(parsed):
        await reply_empty_screenshot(message, source, parsed=parsed)
        return False
    return await _save_parsed_or_card(
        message, parsed, source,
        source_chat_id=source_chat_id,
        source_message_id=source_message_id,
    )


@router.message(F.photo)
async def on_photo(message: Message, bot: Bot) -> None:
    many = _consume_many_mode(message.caption)
    if not llm.is_available():
        await message.reply(
            "Для разбора чека нужен OPENROUTER_API_KEY. "
            "Для ручного ввода используй /manual."
        )
        return
    photo = message.photo[-1]
    if photo.file_size and photo.file_size > MAX_TELEGRAM_FILE_BYTES:
        await message.reply(
            "⚠️ Файл больше 20 МБ — Telegram не отдаёт такие файлы боту. "
            "Пришли чек меньшего размера."
        )
        return
    source = "бот-список" if many else "бот-чек"
    repeat = await _confirm_repeat_file(message, photo.file_unique_id, {
        "file_id": photo.file_id,
        "mime": "image/jpeg",
        "filename": None,
        "many": many,
        "source": source,
    })
    if repeat:
        return
    file = await bot.download(photo)
    recognized = await _process_file(
        message, bot, file.read(), "image/jpeg", None, many, source
    )
    if recognized:
        # Пустой снимок не запоминаем: пусть его можно прислать ещё раз
        # без вопроса «уже присылали».
        await queries.remember_capture_file(photo.file_unique_id)


UNSUPPORTED_FILE_TEXT = (
    "⚠️ Такой файл не разберу — принимаю только PDF-чеки и картинки.\n\n"
    "Что подойдёт:\n"
    "• PDF-чек из банка (Сбер, Т-Банк, Альфа): открой чек в приложении "
    "банка, сохрани файлом и пришли сюда;\n"
    "• фото или скриншот чека — подойдёт и для ВТБ.\n\n"
    "Word, Excel, архивы и другие документы не открываю. "
    "Если чека нет — напиши трату текстом: «такси 450» или используй /manual."
)


@router.message(F.document)
async def on_document(message: Message, bot: Bot) -> None:
    many = _consume_many_mode(message.caption)
    if not llm.is_available():
        await message.reply(
            "Для разбора чека нужен OPENROUTER_API_KEY. "
            "Для ручного ввода используй /manual."
        )
        return
    doc = message.document
    mime = doc.mime_type or ""
    if mime != "application/pdf" and not mime.startswith("image/"):
        await message.reply(UNSUPPORTED_FILE_TEXT)
        return
    if doc.file_size and doc.file_size > MAX_TELEGRAM_FILE_BYTES:
        await message.reply(
            "⚠️ Файл больше 20 МБ — Telegram не отдаёт такие файлы боту. "
            "Пришли чек меньшего размера."
        )
        return
    source = "бот-список" if many else "бот-чек"
    repeat = await _confirm_repeat_file(message, doc.file_unique_id, {
        "file_id": doc.file_id,
        "mime": mime,
        "filename": doc.file_name,
        "many": many,
        "source": source,
    })
    if repeat:
        return
    file = await bot.download(doc)
    recognized = await _process_file(
        message, bot, file.read(), mime, doc.file_name, many, source
    )
    if recognized:
        await queries.remember_capture_file(doc.file_unique_id)


@router.callback_query(F.data.startswith("file:save:"))
async def on_file_save(callback: CallbackQuery) -> None:
    token = int(callback.data.split(":")[2])
    payload = _pending_files.pop(token, None)
    if payload is None or callback.message is None:
        await callback.answer("Уже обработано", show_alert=True)
        return
    bot = callback.bot
    file = await bot.download(payload["file_id"])
    recognized = await _process_file(
        callback.message, bot, file.read(), payload["mime"],
        payload.get("filename"), payload["many"], payload["source"],
        source_chat_id=callback.message.chat.id,
        source_message_id=token,
    )
    await callback.answer("Записал" if recognized else "Не записал")


@router.callback_query(F.data.startswith("file:skip:"))
async def on_file_skip(callback: CallbackQuery) -> None:
    token = int(callback.data.split(":")[2])
    _pending_files.pop(token, None)
    if callback.message is not None:
        await callback.message.edit_text("Хорошо, повторно не записываю.")
    await callback.answer()


def _has_card_tag(text: str | None) -> bool:
    folded = (text or "").casefold().replace("ё", "е")
    return "#кредитка_" in folded


@router.message(F.text)
async def on_text(message: Message) -> None:
    # Любой текст снимает ожидание скриншота-списка после /list: режим
    # живёт ровно одно сообщение. Скриншот ловится раньше, в photo/document.
    clear_list_mode()
    if await manual.handle_text(message):
        return
    from finance_bot.handlers import edit as edit_handler
    if edit_handler.is_explicit_correction(message.text):
        await edit_handler.offer_correction_targets(message)
        return
    today = effective_today()
    quick_amount = parse_quick_amount(message.text)
    if quick_amount is not None:
        await save_and_confirm(
            message,
            {
                "intent": "operation",
                "date": today,
                "type": "расход",
                "amount": quick_amount,
                "category": "Прочее",
                "comment": None,
                "account": None,
                "transfer_direction": None,
                "needs_review": True,
            },
            source="бот-быстрый-ввод",
        )
        return
    if not llm.is_available():
        if await credit_cards.try_handle_credit_card(message):
            return
        await message.reply(
            "ИИ-захват не настроен. Для пошагового ввода без ИИ используй /manual."
        )
        return
    # «кредитка» содержит маркер «кредит», поэтому тег карты не отдаём
    # долговому классификатору — его должен увидеть разбор операции.
    if not _has_card_tag(message.text) \
            and await debts.try_handle_debt_message(message, today):
        return
    explicit_date, text_for_llm = split_explicit_date_prefix(message.text, today)
    try:
        parsed = await llm.extract_from_text(text_for_llm or message.text, today)
    except llm.LLMUnavailable as error:
        if await credit_cards.try_handle_credit_card(message):
            return
        await handle_llm_unavailable(message, error, source="бот-текст")
        return
    if parsed.get("intent") == "subscription":
        if explicit_date is not None:
            parsed["next_charge"] = explicit_date
    else:
        resolved_date = explicit_date or resolve_relative_date(message.text, today)
        if resolved_date is not None:
            parsed["date"], date_needs_review = validate_operation_date(
                resolved_date, today
            )
            parsed["needs_review"] = parsed["needs_review"] or date_needs_review
    if await _try_post_parsed_card(message, parsed, "бот-текст") != "skip":
        return
    # Явный тег не должен обходить проверку неоднозначного разбора.
    if (
        not parsed.get("needs_review") and _has_card_tag(message.text)
        and await credit_cards.try_handle_credit_card(message)
    ):
        return
    if parsed.get("intent") == "subscription":
        await save_subscription_and_confirm(message, parsed)
        return
    await save_and_confirm(message, parsed, source="бот-текст")


@router.message()
async def on_other_message(message: Message) -> None:
    """Голос, стикер, видео и прочее — не скриншот: режим /list снимаем."""
    clear_list_mode()

