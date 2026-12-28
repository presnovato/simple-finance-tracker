"""Текстовая команда кредитной карты без LLM и запись разобранной моделью."""

from datetime import date
from decimal import Decimal
from functools import partial

from aiogram.types import InlineKeyboardMarkup, Message

from finance_bot.core.credit_cards import (
    normalize_card_tag,
    parse_credit_card_command,
)
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.webapp import web_app_markup

_CLARIFY = {
    "дебетовая карта": "Указаны дебетовая карта и тег кредитки. Уточни карту и отправь ещё раз.",
    "сумма": "Не разобрал сумму карты. Напиши одну сумму больше нуля.",
    "направление": (
        "Тег карты не говорит, покупка это или погашение. "
        "Для покупки укажи категорию, для возврата долга — слово «погашение»."
    ),
    "несколько карт": "В одном сообщении можно указать только одну карту.",
}


def _missing_card_text(tag: str | None) -> str:
    name = f"#кредитка_{tag}" if tag else "с таким тегом"
    return (
        f"Нет активной карты {name}. "
        "Зарегистрируй её в разделе «Долги»: банк, тег и текущий долг. "
        "Проценты и комиссии сами не считаются."
    )


MISSING_CARD_BUTTON_TEXT = "К списку карт"


def _missing_card_markup() -> InlineKeyboardMarkup | None:
    """Выход из тупика: карты нет, но список карт в TMA открыть можно.

    При пустом ``TMA_URL`` helper вернёт ``None`` — сообщение останется текстом.
    """
    return web_app_markup(
        MISSING_CARD_BUTTON_TEXT, tab="debts", prefix="⬅️ "
    )


def _balance_with_kopecks(value: Decimal) -> str:
    quantized = Decimal(value).quantize(Decimal("0.01"))
    formatted = f"{quantized:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"


async def try_handle_credit_card(message: Message) -> bool:
    """True, если в тексте есть тег карты. LLM после этого не вызывается."""
    text = message.text or ""
    command = parse_credit_card_command(text)
    if command is None:
        return False
    if command["status"] == "clarify":
        await message.reply(_CLARIFY[command["reason"]])
        return True

    card = await queries.find_credit_card(command["tag"])
    if card is None:
        await message.reply(
            _missing_card_text(command["tag"]), reply_markup=_missing_card_markup()
        )
        return True

    try:
        _operation, replayed = await queries.post_card_operation(
            debt_id=card["id"],
            effect=command["status"],
            amount=command["amount"],
            op_date=effective_today(),
            category=command.get("category"),
            comment=text.strip(),
            source="бот-карта",
            source_chat_id=message.chat.id,
            source_message_id=message.message_id,
        )
    except queries.DebtPaymentError as exc:
        await message.reply(f"⚠️ {exc}")
        return True
    if replayed:
        return True
    await budget_service.notify_after_new_expense(
        getattr(message, "bot", None), effective_today()
    )
    if command["status"] == "purchase":
        await message.reply(
            f"✅ Покупка {command['amount']} · {command['category']} "
            f"по карте {card['creditor']}. Свои деньги не списал, "
            f"долг карты теперь увеличился."
        )
        return True
    await message.reply(
        f"✅ Погашение {command['amount']} по карте {card['creditor']}. "
        "Расходы и собственные деньги уменьшились на эту сумму."
    )
    return True


def _parsed_tag(parsed: dict) -> str | None:
    raw = parsed.get("card_tag")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return normalize_card_tag(raw)
    except ValueError:
        return raw.strip().casefold()


async def try_post_parsed_card(
    message: Message,
    parsed: dict,
    *,
    source: str,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
    source_item_index: int | None = None,
    after_commit: list | None = None,
) -> str:
    """Записывает покупку или погашение, которые уже разобрала модель.

    «skip» — эффекта карты нет или тег не назван, вызывающий пишет обычную операцию.
    «posted» — запись создана. «handled» — повтор или ошибка без новой записи.
    """
    async def reject(text, **kwargs):
        if after_commit is None:
            await message.reply(text, **kwargs)
        else:
            after_commit.append(partial(message.reply, text, **kwargs))
        return "handled"

    effect = parsed.get("card_effect")
    if parsed.get("needs_review") or effect not in {"purchase", "repayment"}:
        return "skip"

    tag = _parsed_tag(parsed)
    if tag is None:
        return "skip"
    card = await queries.find_credit_card(tag)
    if card is None:
        return await reject(_missing_card_text(tag), reply_markup=_missing_card_markup())

    amount = parsed.get("amount")
    op_date = parsed.get("date")
    if not isinstance(amount, Decimal) or amount <= 0 or not isinstance(op_date, date):
        return await reject("⚠️ Не разобрал сумму или дату операции по карте.")
    category = parsed.get("category")
    comment = parsed.get("comment")
    try:
        _operation, replayed = await queries.post_card_operation(
            debt_id=card["id"],
            effect=effect,
            amount=amount,
            op_date=op_date,
            category=category if isinstance(category, str) else None,
            comment=comment if isinstance(comment, str) else None,
            source=source,
            source_chat_id=(
                message.chat.id if source_chat_id is None else source_chat_id
            ),
            source_message_id=(
                message.message_id
                if source_message_id is None
                else source_message_id
            ),
            source_item_index=0 if source_item_index is None else source_item_index,
        )
    except queries.DebtPaymentError as exc:
        if after_commit is not None:
            raise  # Транзакцией пакета управляет вызывающий код.
        return await reject(f"⚠️ {exc}")
    if replayed:
        return "handled"

    stored = await queries.get_debt(card["id"])
    balance = stored["balance"] if stored is not None else card["balance"]
    balance_text = _balance_with_kopecks(balance)

    async def confirm():
        await budget_service.notify_after_new_expense(
            getattr(message, "bot", None), op_date
        )
        if effect == "purchase":
            category_part = f" · {category}" if isinstance(category, str) and category else ""
            await message.reply(
                f"✅ Покупка {amount}{category_part} по карте {card['creditor']}. "
                "Свои деньги не списал, долг карты теперь "
                f"{balance_text}."
            )
            return
        await message.reply(
            f"✅ Погашение {amount} по карте {card['creditor']}. "
            "Расходы и собственные деньги уменьшились на эту сумму. "
            f"Долг карты теперь {balance_text}."
        )

    if after_commit is None:
        await confirm()
    else:
        after_commit.append(confirm)
    return "posted"
