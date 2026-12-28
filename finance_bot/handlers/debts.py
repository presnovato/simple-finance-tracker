"""Кредитные и личные долги поверх обычного текстового захвата."""

import itertools
from decimal import ROUND_HALF_UP, Decimal

from aiogram import F, Router
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

from finance_bot.core.dates import (resolve_relative_date,
                                    split_explicit_date_prefix)
from finance_bot.core.debts import match_records, may_contain_debt_intent
from finance_bot.core.parsing import validate_operation_date
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import llm

router = Router()

# Ещё не записанные намерения: сначала спрашиваем кредит/человека, операцию
# создаём только после нажатия кнопки. Ключ — токен из callback_data.
_pending_choices: dict[str, dict] = {}
_pending_seq = itertools.count(1)


def _money(value) -> str:
    """1250.50 → «1 250,50₽»: в подтверждениях копейки не округляем."""
    amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted}₽"


def _personal_key(message: Message) -> str:
    return f"tg:personal:{message.chat.id}:{message.message_id}"


def _remember_pending(
    kind: str, intent: dict, message: Message, candidates: list[dict],
) -> str:
    token = f"p{next(_pending_seq)}"
    _pending_choices[token] = {
        "kind": kind,
        "intent": dict(intent),
        "key": _personal_key(message) if kind == "personal" else None,
        "message_id": getattr(message, "message_id", None),
        "candidates": [dict(row) for row in candidates],
    }
    return token


def _take_pending(ref: str, kind: str) -> dict | None:
    """Забирает ожидающий выбор нужного вида; чужой вид не трогает, числовые id — старые операции."""
    if not ref.startswith("p"):
        return None
    pending = _pending_choices.get(ref)
    if pending is None or pending["kind"] != kind:
        return None
    return _pending_choices.pop(ref)


def _bot_of(message: Message | None):
    return getattr(message, "bot", None)


def _credit_keyboard(ref: str, debts: list[dict]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text=_credit_label(row)[:48], callback_data=f"crd:{ref}:{row['id']}"
    )] for row in debts[:8]]
    rows.append([InlineKeyboardButton(
        text="Не долг", callback_data=f"crn:{ref}"
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _credit_label(row: dict) -> str:
    title = row.get("loan_name") or row["creditor"]
    if row.get("loan_name") and row.get("creditor"):
        title = f"{title} · {row['creditor']}"
    if row.get("contract_ref"):
        title = f"{title} · {row['contract_ref']}"
    return title


def _balance_note(debt: dict) -> str:
    if debt["status"] == "closed":
        return "🎉 кредит закрыт по оценке. Проверь в TMA."
    return (
        f"остаток тела ≈ {_money(debt['balance'])} (оценка по ставке). "
        "Если банк показывает другой остаток — скорректируй его в TMA."
    )


def _match_credits(query: str | None, records: list[dict]) -> list[dict]:
    if not query:
        return records
    matches = match_records(query, records, "creditor")
    for row in match_records(query, records, "loan_name"):
        if row not in matches:
            matches.append(row)
    return matches


def _personal_keyboard(ref: str, debts: list[dict]) -> InlineKeyboardMarkup:
    direction = {"owed_to_me": "мне должны", "i_owe": "я должен"}
    rows = [[InlineKeyboardButton(
        text=f"{row['person']} · {direction[row['direction']]}"[:48],
        callback_data=f"prd:{ref}:{row['id']}",
    )] for row in debts[:8]]
    rows.append([InlineKeyboardButton(
        text="Не долг", callback_data=f"prn:{ref}"
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _insert_operation(intent: dict, *, type_: str, category: str | None,
                            comment: str, needs_review: bool,
                            transfer_direction: str | None = None) -> int:
    return await queries.insert_operation(
        op_date=intent["date"], type_=type_, amount=intent["amount"],
        category=category, comment=comment, account=None, source="бот-долг",
        needs_review=needs_review,
        transfer_direction=transfer_direction,
    )


async def _reply_and_link(message: Message, operation_id: int, text: str,
                          markup: InlineKeyboardMarkup | None = None) -> None:
    sent = await message.reply(text, reply_markup=markup)
    await queries.set_tg_message_id(operation_id, sent.message_id)


async def _insert_pending_credit(intent: dict, message: Message | None,
                                 *, category: str) -> int:
    comment = intent["comment"] or f"Платёж по кредиту {intent['creditor'] or 'кредит'}"
    operation_id = await _insert_operation(
        intent, type_="расход", category=category, comment=comment,
        needs_review=True,
    )
    await budget_service.notify_after_new_expense(_bot_of(message), intent["date"])
    return operation_id


async def _insert_pending_personal(intent: dict) -> int:
    comment = intent["comment"] or f"Возврат долга: {intent['person'] or 'без имени'}"
    return await _insert_operation(
        intent, type_="перевод", category=None, comment=comment,
        needs_review=intent["needs_review"],
        transfer_direction="in" if intent.get("direction") == "owed_to_me" else "out",
    )


def _resolve_intent_date(intent: dict, text: str, today) -> None:
    explicit_date, _ = split_explicit_date_prefix(text, today)
    resolved = explicit_date or resolve_relative_date(text, today)
    if resolved is not None:
        intent["date"], date_review = validate_operation_date(resolved, today)
        intent["needs_review"] = intent["needs_review"] or date_review


async def _credit_payment(message: Message, intent: dict) -> None:
    if intent["amount"] is None or intent["amount"] <= 0:
        await message.reply("⚠️ Не нашёл сумму платежа по кредиту. Уточни её текстом.")
        return
    creditor = intent["creditor"] or "кредит"
    comment = intent["comment"] or f"Платёж по кредиту {creditor}"
    debts = await queries.list_debts("active")
    # Кредитные карты платят через покупку или погашение с тегом, не через этот путь.
    active = [row for row in debts if row.get("kind") != "credit_card"]
    matches = _match_credits(intent["creditor"], active)
    exact = len(matches) == 1
    if not exact:
        if not matches and _match_credits(
            intent["creditor"],
            [row for row in debts if row.get("kind") == "credit_card"],
        ):
            await message.reply(
                f"⚠️ «{intent['creditor']}» — кредитная карта. Покупку или погашение "
                "по ней запиши с тегом #кредитка_тег. Платёж "
                f"{_money(intent['amount'])} не записан."
            )
            return
        candidates = matches or active
        if not candidates:
            await message.reply(
                f"⚠️ Не нашёл активный кредит. Платёж {_money(intent['amount'])} "
                "не записан."
            )
            return
        # Сначала уточняем кредит, операцию создаём только по кнопке.
        token = _remember_pending("credit", intent, message, candidates)
        await message.reply(
            f"Нашёл платёж {_money(intent['amount'])}, но не понял кредит. "
            "Выбери его — пока ничего не записал.",
            reply_markup=_credit_keyboard(token, candidates),
        )
        return

    # Разбивка платежа на тело и проценты оценочная — всегда на проверку.
    operation_id = await _insert_operation(
        intent, type_="расход", category="Финансовые обязательства",
        comment=comment,
        needs_review=True,
    )
    await budget_service.notify_after_new_expense(_bot_of(message), intent["date"])

    debt = await queries.record_debt_payment(
        matches[0]["id"], operation_id, intent["date"], intent["amount"],
        estimate_principal=True,
    )
    if debt is None:
        await _reply_and_link(
            message, operation_id,
            "⚠️ Расход записан, но кредит не удалось обновить. Проверь TMA.",
        )
        return
    text = (
        f"✅ Записал: расход {_money(intent['amount'])} · Финансовые обязательства\n"
        f"{_credit_label(debt)}: {_balance_note(debt)}"
    )
    await _reply_and_link(message, operation_id, text)


async def _personal_new(message: Message, intent: dict) -> None:
    if intent["amount"] is None or intent["amount"] <= 0 \
            or not intent["person"] \
            or intent["direction"] not in {"owed_to_me", "i_owe"}:
        await message.reply(
            "⚠️ Не разобрал личный долг. Укажи имя, сумму и кто кому должен."
        )
        return
    direction_text = "мне должны" if intent["direction"] == "owed_to_me" \
        else "я должен"
    comment = intent["comment"] or f"Личный долг: {intent['person']}"
    try:
        debt = await queries.insert_personal_debt(
            person=intent["person"], direction=intent["direction"],
            principal=intent["amount"], opened_at=intent["date"],
            due_date=intent["due_date"], comment=comment, operation_id=None,
            cash_effect="movement", source="бот-долг", needs_review=intent["needs_review"],
            idempotency_key=_personal_key(message),
        )
    except queries.DebtPaymentError as exc:
        await message.reply(f"⚠️ Не записал долг: {exc}.")
        return
    await _reply_and_link(
        message,
        debt["operation_id"],
        f"✅ Записал личный долг: {intent['person']} · {direction_text} · "
        f"{_money(intent['amount'])}",
    )


async def _personal_repay(message: Message, intent: dict) -> None:
    if intent["amount"] is None or intent["amount"] <= 0:
        await message.reply("⚠️ Не нашёл сумму возврата долга. Уточни её текстом.")
        return
    active = await queries.list_personal_debts("open")
    if intent["direction"] in {"owed_to_me", "i_owe"}:
        active = [row for row in active if row["direction"] == intent["direction"]]
    matches = match_records(intent["person"], active, "person")
    exact = len(matches) == 1
    comment = intent["comment"] or f"Возврат долга: {intent['person'] or 'без имени'}"
    if not exact:
        candidates = matches or active
        if not candidates:
            await message.reply(
                f"⚠️ Не нашёл открытый личный долг. Возврат {_money(intent['amount'])} "
                "не записан."
            )
            return
        # Никакого перевода-расхода до выбора: только вопрос.
        token = _remember_pending("personal", intent, message, candidates)
        await message.reply(
            f"Нашёл возврат {_money(intent['amount'])}, но не понял долг. "
            "Выбери человека — пока ничего не записал.",
            reply_markup=_personal_keyboard(token, candidates),
        )
        return

    try:
        result = await queries.create_personal_debt_payment(
            matches[0]["id"], intent["date"], intent["amount"],
            idempotency_key=_personal_key(message),
            cash_effect="movement", comment=comment, source="бот-долг",
            needs_review=intent["needs_review"],
            return_operation_details=True,
        )
    except queries.DebtPaymentError as exc:
        await message.reply(
            f"⚠️ Возврат {_money(intent['amount'])} не записан: {exc}."
        )
        return
    if result is None:
        await message.reply("⚠️ Личный долг не найден.")
        return
    debt = result["debt"]
    text = (
        f"✅ Записал возврат: {_money(intent['amount'])}\n"
        f"{debt['person']}: осталось {_money(debt['balance'])}"
    )
    if debt["status"] == "closed":
        text += "\n🎉 Личный долг закрыт."
    await _reply_and_link(message, result["operation_id"], text)


async def try_handle_debt_message(message: Message, today) -> bool:
    """Возвращает True, только если сообщение распознано как долговое."""
    text = message.text or ""
    if not may_contain_debt_intent(text):
        return False
    intent = await llm.extract_debt_intent(text, today)
    if intent["intent"] == "expense":
        return False
    _resolve_intent_date(intent, text, today)
    if intent["intent"] == "debt_payment":
        await _credit_payment(message, intent)
    elif intent["intent"] == "personal_debt_new":
        await _personal_new(message, intent)
    else:
        await _personal_repay(message, intent)
    return True


@router.callback_query(F.data.startswith("crd:"))
async def choose_credit(callback: CallbackQuery) -> None:
    _, ref, debt_text = callback.data.split(":")
    pending = _take_pending(ref, "credit")
    if pending is not None:
        intent = pending["intent"]
        operation_id = await _insert_pending_credit(
            intent, callback.message, category="Финансовые обязательства"
        )
        try:
            debt = await queries.record_debt_payment(
                int(debt_text), operation_id, intent["date"], intent["amount"],
                estimate_principal=True,
            )
        except queries.DebtPaymentError:
            debt = None
        if debt is None:
            if callback.message is not None:
                await queries.set_tg_message_id(
                    operation_id, callback.message.message_id
                )
                await callback.message.edit_text(
                    "⚠️ Расход записан, но кредит не удалось обновить. Проверь TMA."
                )
            await callback.answer("Кредит не найден", show_alert=True)
            return
        if callback.message is not None:
            await queries.set_tg_message_id(
                operation_id, callback.message.message_id
            )
            await callback.message.edit_text(
                f"✅ Записал: расход {_money(intent['amount'])} · "
                f"Финансовые обязательства\n"
                f"{_credit_label(debt)}: {_balance_note(debt)}"
            )
        await callback.answer()
        return

    if not ref.isdigit():
        await callback.answer("Выбор устарел", show_alert=True)
        return
    operation = await queries.get_operation(int(ref))
    if operation is None:
        await callback.answer("Операция не найдена", show_alert=True)
        return
    debt = await queries.record_debt_payment(
        int(debt_text), operation["id"], operation["op_date"], operation["amount"],
        estimate_principal=True,
    )
    if debt is None:
        await callback.answer("Кредит не найден", show_alert=True)
        return
    if callback.message is not None:
        await callback.message.edit_text(
            f"✅ Платёж привязан к «{_credit_label(debt)}».\n"
            f"{_balance_note(debt).capitalize()}"
        )
    await callback.answer()


@router.callback_query(F.data.startswith("crn:"))
async def credit_is_not_debt(callback: CallbackQuery) -> None:
    ref = callback.data.split(":")[1]
    pending = _take_pending(ref, "credit")
    if pending is not None:
        intent = pending["intent"]
        operation_id = await _insert_pending_credit(
            intent, callback.message, category="Прочее"
        )
        await queries.confirm_operation(operation_id)
        if callback.message is not None:
            await queries.set_tg_message_id(
                operation_id, callback.message.message_id
            )
            await callback.message.edit_text(
                f"✅ Записал обычным расходом: {_money(intent['amount'])} · Прочее."
            )
        await callback.answer()
        return
    if not ref.isdigit():
        await callback.answer("Выбор устарел", show_alert=True)
        return
    operation_id = int(ref)
    operation = await queries.patch_operation(operation_id, {"category": "Прочее"})
    if operation is None:
        await callback.answer("Операция не найдена", show_alert=True)
        return
    await callback.message.edit_text("✅ Оставил обычным расходом · Прочее.")
    await callback.answer()


@router.callback_query(F.data.startswith("prd:"))
async def choose_personal_debt(callback: CallbackQuery) -> None:
    _, ref, debt_text = callback.data.split(":")
    pending = _take_pending(ref, "personal")
    if pending is not None:
        intent = dict(pending["intent"])
        chosen = next(
            (row for row in pending.get("candidates", [])
             if row["id"] == int(debt_text)),
            None,
        )
        if not chosen:
            await callback.answer("Выбор устарел", show_alert=True)
            return
        if chosen.get("direction") in {"owed_to_me", "i_owe"}:
            intent["direction"] = chosen["direction"]
        comment = intent["comment"] or (
            f"Возврат долга: {intent['person'] or 'без имени'}"
        )
        try:
            result = await queries.create_personal_debt_payment(
                int(debt_text), intent["date"], intent["amount"],
                idempotency_key=pending["key"],
                cash_effect="movement", comment=comment, source="бот-долг",
                needs_review=intent["needs_review"],
                return_operation_details=True,
            )
        except queries.DebtPaymentError as exc:
            if callback.message is not None:
                await callback.message.edit_text(
                    f"⚠️ Возврат {_money(intent['amount'])} не записан: {exc}."
                )
            await callback.answer(str(exc), show_alert=True)
            return
        if result is None:
            if callback.message is not None:
                await callback.message.edit_text("⚠️ Личный долг не найден.")
            await callback.answer("Личный долг не найден", show_alert=True)
            return
        debt = result["debt"]
        operation_id = result["operation_id"]
        await queries.confirm_operation(operation_id)
        if callback.message is not None:
            await queries.set_tg_message_id(
                operation_id, callback.message.message_id
            )
            suffix = "\n🎉 Долг закрыт." if debt["status"] == "closed" else ""
            await callback.message.edit_text(
                f"✅ Записал возврат: {_money(intent['amount'])}\n"
                f"{debt['person']}: осталось {_money(debt['balance'])}{suffix}"
            )
        await callback.answer()
        return

    if not ref.isdigit():
        await callback.answer("Выбор устарел", show_alert=True)
        return
    operation = await queries.get_operation(int(ref))
    if operation is None:
        await callback.answer("Операция не найдена", show_alert=True)
        return
    try:
        debt = await queries.record_personal_debt_payment(
            int(debt_text), operation["id"], operation["op_date"],
            operation["amount"],
        )
    except queries.DebtPaymentError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    if debt is None:
        await callback.answer("Личный долг не найден", show_alert=True)
        return
    await queries.confirm_operation(operation["id"])
    suffix = "\n🎉 Долг закрыт." if debt["status"] == "closed" else ""
    await callback.message.edit_text(
        f"✅ Возврат привязан к долгу «{debt['person']}».\n"
        f"Осталось {_money(debt['balance'])}{suffix}"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prn:"))
async def personal_is_not_debt(callback: CallbackQuery) -> None:
    ref = callback.data.split(":")[1]
    pending = _take_pending(ref, "personal")
    if pending is not None:
        intent = pending["intent"]
        operation_id = await _insert_pending_personal(intent)
        await queries.confirm_operation(operation_id)
        if callback.message is not None:
            await queries.set_tg_message_id(
                operation_id, callback.message.message_id
            )
            await callback.message.edit_text(
                f"✅ Записал обычным переводом: {_money(intent['amount'])}."
            )
        await callback.answer()
        return
    if not ref.isdigit():
        await callback.answer("Выбор устарел", show_alert=True)
        return
    operation_id = int(ref)
    operation = await queries.confirm_operation(operation_id)
    if operation is None:
        await callback.answer("Операция не найдена", show_alert=True)
        return
    await callback.message.edit_text("✅ Оставил обычным переводом.")
    await callback.answer()
