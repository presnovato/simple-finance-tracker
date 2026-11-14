"""Текстовая команда кредитной карты без LLM."""

from aiogram.types import Message

from finance_bot.core.credit_cards import parse_credit_card_command
from finance_bot.core.dates import effective_today
from finance_bot.database import queries
from finance_bot.services import budget as budget_service

_CLARIFY = {
    "сумма": "Не разобрал сумму карты. Напиши одну сумму больше нуля.",
    "направление": (
        "Тег карты не говорит, покупка это или погашение. "
        "Для покупки укажи категорию, для возврата долга — слово «погашение»."
    ),
    "несколько карт": "В одном сообщении можно указать только одну карту.",
}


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
            f"Нет активной карты #кредитка_{command['tag']}. "
            "Зарегистрируй её в разделе «Долги»: банк, тег и текущий долг. "
            "Проценты и комиссии сами не считаются."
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
    if command["status"] == "purchase":
        await budget_service.notify_after_new_expense(
            getattr(message, "bot", None), effective_today()
        )
        await message.reply(
            f"✅ Покупка {command['amount']} · {command['category']} "
            f"по карте {card['creditor']}. Свои деньги не списал, "
            f"долг карты теперь увеличился."
        )
        return True
    await message.reply(
        f"✅ Погашение {command['amount']} по карте {card['creditor']}. "
        "Это не расход и не доход: уменьшил свои деньги и долг карты."
    )
    return True
