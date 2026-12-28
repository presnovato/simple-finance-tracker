"""Правка операции сообщением: reply на подтверждение и выбор цели.

Роутер подключается ДО capture — reply на сообщения бота и явная просьба
исправить без адресата не должны создавать новую операцию.
"""

import logging
import re
import secrets
from datetime import date

from aiogram import F, Router
from aiogram.filters import Filter
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from finance_bot.core.dashboard import fmt_amount
from finance_bot.core.dates import effective_today, format_day_month
from finance_bot.database import queries
from finance_bot.handlers import capture
from finance_bot.services import llm

logger = logging.getLogger(__name__)

router = Router()

DELETE_WORDS = {"удали", "удалить", "убери", "delete", "del"}
LLM_CORRECTION_UNAVAILABLE_TEXT = (
    "Операцию не изменил: ИИ сейчас недоступен. "
    "Ответь ещё раз на исходное подтверждение или используй /manual."
)
INVALID_CORRECTION_TEXT = (
    "⚠️ Не понял правку — запись не изменил. "
    "Ответь ещё раз на подтверждение операции или сформулируй иначе."
)
NO_OPERATIONS_TEXT = (
    "Пока нет операций — исправлять нечего. "
    "Напиши новую трату, например «такси 450»."
)
STALE_TARGET_TEXT = "⌛ Выбор устарел — пришли просьбу ещё раз."
MISSING_TARGET_TEXT = "⚠️ Операция не найдена."
_EMPTY_KEYBOARD = InlineKeyboardMarkup(inline_keyboard=[])

# Явная просьба исправить без reply на подтверждение. Обычная покупка
# («такси 540») под шаблон не попадает и остаётся новым вводом.
_EXPLICIT_CORRECTION_RE = re.compile(
    r"(?<![а-яёa-z])(?:"
    r"исправь|исправить|исправьте|"
    r"поправь|поправить|поправьте|"
    r"измени|изменить|измените|"
    r"поменяй|поменять|поменяйте|"
    r"замени|заменить|замените|"
    r"переправь|переправить"
    r")(?![а-яёa-z])",
    re.IGNORECASE,
)

# Выбранная цель для явной просьбы без reply. Ключ — короткий токен из
# callback_data; после выбора токен удаляется.
_pending_targets: dict[str, dict] = {}


def is_explicit_correction(text: str | None) -> bool:
    return bool(text and _EXPLICIT_CORRECTION_RE.search(text))


class ExplicitCorrectionFilter(Filter):
    async def __call__(self, message: Message) -> bool:
        return is_explicit_correction(message.text)


def _short(text: str, limit: int = 40) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _operation_line(index: int, op: dict) -> str:
    amount = capture.fmt_saved_amount(op["amount"])
    line = f"{index}. {format_day_month(op['op_date'])} · {op['type']} {amount}"
    if op["type"] != "перевод" and op.get("category"):
        line += f" · {op['category']}"
    comment = op.get("comment")
    if comment:
        comment = str(comment)
        if len(comment) > 60:
            comment = comment[:59] + "…"
        line += f" — {comment}"
    return line


def _operation_button_label(index: int, op: dict) -> str:
    amount = capture.fmt_saved_amount(op["amount"])
    label = f"{index}. {format_day_month(op['op_date'])} · {op['type']} {amount}"
    if op["type"] != "перевод" and op.get("category"):
        label += f" · {op['category']}"
    return _short(label)


def _targets_markup(token: str, operations: list[dict]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=_operation_button_label(index, op),
            callback_data=f"edit:pick:{token}:{op['id']}",
        )]
        for index, op in enumerate(operations, start=1)
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def offer_correction_targets(message: Message) -> None:
    """Показать последние пять операций и не записывать ничего до выбора."""
    operations = await queries.list_operations(limit=5)
    if not operations:
        await message.reply(NO_OPERATIONS_TEXT)
        return
    token = secrets.token_urlsafe(12)
    header = (
        "Последние 5 операций:"
        if len(operations) == 5
        else "Последние операции:"
    )
    lines = "\n".join(
        _operation_line(index, op)
        for index, op in enumerate(operations, start=1)
    )
    text = (
        "Уточни, какую операцию исправить. Пока ничего не записал.\n\n"
        f"{header}\n{lines}\n\n"
        "Выбери операцию кнопкой ниже или ответь на подтверждение "
        "нужной операции."
    )
    sent = await message.reply(text, reply_markup=_targets_markup(token, operations))
    _pending_targets[token] = {
        "instruction": (message.text or "").strip(),
        "op_ids": [op["id"] for op in operations],
        "chat_id": message.chat.id,
        "message_id": sent.message_id,
    }


async def _correct(message: Message, record: dict, context: str | None):
    """Правка через LLM. Черновик при этом не создаём."""
    try:
        return await llm.correct_operation(
            record, message.text, effective_today(), context=context
        )
    except llm.LLMUnavailable:
        await message.reply(LLM_CORRECTION_UNAVAILABLE_TEXT)
        return None


def _valid_correction(corrected: dict, today: date) -> bool:
    amount = corrected.get("amount")
    if amount is None or amount <= 0:
        return False
    if corrected.get("type") not in ("расход", "доход", "перевод"):
        return False
    op_date = corrected.get("date")
    if not isinstance(op_date, date) or op_date > today:
        return False
    return True


def _confirmation_text(corrected: dict) -> str:
    text = (
        f"✏️ Исправил: {corrected['type']} "
        f"{capture.fmt_saved_amount(corrected['amount'])}"
    )
    if corrected["type"] != "перевод" and corrected.get("category"):
        text += f" · {corrected['category']}"
    if corrected.get("comment"):
        text += f"\n{corrected['comment']}"
    return text


async def _correct_existing(
    record: dict, instruction: str | None, context: str | None
) -> tuple[str | None, str | None]:
    """Правка существующей записи: вернуть (текст подтверждения, ошибка)."""
    today = effective_today()
    try:
        corrected = await llm.correct_operation(
            record,
            (instruction or "").strip(),
            today,
            context=context,
        )
    except llm.LLMUnavailable:
        return None, LLM_CORRECTION_UNAVAILABLE_TEXT
    if not _valid_correction(corrected, today):
        return None, INVALID_CORRECTION_TEXT

    transfer_direction = (
        corrected.get("transfer_direction") or "out"
        if corrected["type"] == "перевод"
        else None
    )
    try:
        await queries.update_operation(record["id"], {
            "op_date": corrected["date"],
            "type": corrected["type"],
            "amount": corrected["amount"],
            "category": corrected["category"],
            "comment": corrected["comment"],
            "account": corrected["account"],
            "transfer_direction": transfer_direction,
            "needs_review": False,  # раз пользователь поправил — запись выверена
        }, expected=record)
    except queries.DebtPaymentError as exc:
        return None, f"⚠️ Не изменил операцию: {exc}"
    return _confirmation_text(corrected), None


@router.message(F.text, F.reply_to_message, F.reply_to_message.from_user.is_bot)
async def on_correction(message: Message) -> None:
    # Правка reply-ем — тоже текстовое сообщение: снимает режим списка.
    capture.clear_list_mode()
    reply = message.reply_to_message
    if reply is None:
        if is_explicit_correction(message.text):
            await offer_correction_targets(message)
        else:
            await capture.on_text(message)
        return
    op = await queries.get_by_tg_message_id(reply.message_id)
    if op is None:
        pending = await queries.get_pending_capture(reply.message_id)
        if pending is None:
            if is_explicit_correction(message.text):
                await offer_correction_targets(message)
                return
            await capture.on_text(message)
            return
        if message.text.strip().lower() in DELETE_WORDS:
            await queries.delete_pending_capture(reply.message_id)
            await message.reply("🗑 Черновик удалил, операция не записана.")
            return

        corrected = await _correct(
            message,
            pending["draft"],
            pending.get("context") or reply.text or reply.caption,
        )
        if corrected is None:
            return
        if corrected["amount"] is None or corrected["amount"] <= 0 \
                or corrected["type"] not in ("расход", "доход", "перевод"):
            await message.reply(
                "⚠️ Не понял правку — укажи сумму и тип операции ещё раз."
            )
            return

        for key in ("card_tag", "card_effect"):
            if key not in corrected and pending["draft"].get(key):
                corrected[key] = pending["draft"][key]
        await capture._save_parsed_or_card(message, corrected, pending["source"])
        await queries.delete_pending_capture(reply.message_id)
        return

    if message.text.strip().lower() in DELETE_WORDS:
        text, deleted = await capture.delete_operation_from_bot(
            op["id"], f"{op['type']} {fmt_amount(op['amount'])}"
        )
        await message.reply(
            text,
            reply_markup=capture.undo_markup(op["id"]) if deleted else None,
        )
        return

    text, error = await _correct_existing(
        op, message.text, reply.text or reply.caption
    )
    if error:
        # Цель остаётся на исходном подтверждении — можно ответить ещё раз.
        await message.reply(error)
        return
    sent = await message.reply(text)
    # правки можно продолжать reply-ем уже на новое подтверждение
    await queries.set_tg_message_id(op["id"], sent.message_id)


@router.message(F.text, ExplicitCorrectionFilter())
async def on_unaddressed_correction(message: Message) -> None:
    """Явная просьба исправить без reply: предложить выбор из пяти записей."""
    capture.clear_list_mode()
    await offer_correction_targets(message)


@router.callback_query(F.data.startswith("edit:pick:"))
async def on_pick_correction_target(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4:
        await callback.answer(STALE_TARGET_TEXT, show_alert=True)
        return
    _, _, token, op_text = parts
    pending = _pending_targets.get(token)
    if (
        pending is None or callback.message is None
        or callback.message.chat.id != pending["chat_id"]
        or callback.message.message_id != pending["message_id"]
    ):
        await callback.answer(STALE_TARGET_TEXT, show_alert=True)
        return
    try:
        op_id = int(op_text)
    except ValueError:
        await callback.answer(STALE_TARGET_TEXT, show_alert=True)
        return
    if op_id not in pending["op_ids"]:
        await callback.answer(STALE_TARGET_TEXT, show_alert=True)
        return
    del _pending_targets[token]
    op = await queries.get_operation(op_id)
    if op is None:
        await callback.answer(MISSING_TARGET_TEXT, show_alert=True)
        return

    text, error = await _correct_existing(op, pending["instruction"], None)
    if error:
        await callback.message.edit_text(error, reply_markup=_EMPTY_KEYBOARD)
        await callback.answer("Не изменил", show_alert=True)
        return
    await callback.message.edit_text(text, reply_markup=_EMPTY_KEYBOARD)
    await queries.set_tg_message_id(op["id"], callback.message.message_id)
    await callback.answer("Исправил")
