"""Пошаговый ручной ввод операции без обращения к LLM."""

import re
from datetime import date, timedelta
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from finance_bot.api import schemas
from finance_bot.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES, OPERATION_TYPES
from finance_bot.core.dates import effective_today, format_day_month, resolve_relative_date
from finance_bot.core.parsing import parse_amount
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import operations as operation_service

router = Router()

TYPE_STEP = "type"
AMOUNT_STEP = "amount"
CATEGORY_STEP = "category"
DIRECTION_STEP = "direction"
DATE_STEP = "date"
COMMENT_STEP = "comment"
CONFIRM_STEP = "confirm"
BRIEF_STEP = "brief"

STALE_SESSION_TEXT = "Сценарий устарел. Запусти /manual, чтобы начать заново."

# Что стереть в черновике при возврате на шаг: пользователь вводит поле заново.
_BACK_CLEAR_FIELDS = {
    TYPE_STEP: ("type", "category", "transfer_direction"),
    AMOUNT_STEP: ("amount",),
    CATEGORY_STEP: ("category",),
    DIRECTION_STEP: ("transfer_direction",),
    DATE_STEP: ("op_date",),
    COMMENT_STEP: ("comment",),
}


def _button(text: str, callback_data: str, style: str | None = None) -> InlineKeyboardButton:
    data = {"text": text, "callback_data": callback_data}
    if style is not None:
        data["style"] = style
    return InlineKeyboardButton(**data)


def _cancel_button() -> list[InlineKeyboardButton]:
    return [_button("❌ Отмена", "manual:cancel", "danger")]


def _back_button(step: str) -> list[InlineKeyboardButton]:
    return [_button("⬅️ Назад", f"manual:back:{step}")]


def _keyboard(
    rows: list[list[InlineKeyboardButton]],
    *,
    back: str | None = None,
) -> InlineKeyboardMarkup:
    extra = [_back_button(back)] if back is not None else []
    return InlineKeyboardMarkup(inline_keyboard=rows + extra + [_cancel_button()])


def _type_keyboard() -> InlineKeyboardMarkup:
    return _keyboard([
        [
            _button("💸 Расход", "manual:type:расход", "primary"),
            _button("💰 Доход", "manual:type:доход", "primary"),
        ],
        [_button("↔️ Перевод", "manual:type:перевод", "primary")],
    ])


def _category_keyboard(
    categories: tuple[str, ...], *, back: str | None = None
) -> InlineKeyboardMarkup:
    rows = [
        [_button(f"🧾 {category}", f"manual:category:{category}", "primary")]
        for category in categories
    ]
    return _keyboard(rows, back=back)


def _direction_keyboard(*, back: str | None = None) -> InlineKeyboardMarkup:
    return _keyboard([
        [
            _button("⬅️ Входящий", "manual:direction:in", "primary"),
            _button("➡️ Исходящий", "manual:direction:out", "primary"),
        ],
        [_button("🔁 Между своими", "manual:direction:self", "primary")],
    ], back=back)


def _date_keyboard(*, back: str | None = None) -> InlineKeyboardMarkup:
    return _keyboard([
        [
            _button("📅 Сегодня", "manual:date:today", "primary"),
            _button("◀️ Вчера", "manual:date:yesterday", "primary"),
        ],
        [_button("🗓 Другая дата", "manual:date:custom", "primary")],
    ], back=back)


def _optional_keyboard(
    field: str, *, back: str | None = None
) -> InlineKeyboardMarkup:
    return _keyboard([
        [_button("⏭ Пропустить", f"manual:skip:{field}", "primary")],
    ], back=back)


def _confirm_keyboard(*, back: str | None = None) -> InlineKeyboardMarkup:
    return _keyboard([
        [_button("✅ Записать", "manual:confirm", "success")],
    ], back=back)


def parse_manual_brief(text: str, today: date) -> dict:
    """Извлекает только однозначные поля из текстового ручного брифа.

    Это намеренно не LLM-парсер: распознаются известные типы, категории,
    суммы и даты. Всё нераспознанное остаётся для кнопочного шага или
    комментария.
    """
    normalized = text.strip().lower().replace("ё", "е")
    draft: dict = {}

    type_aliases = {
        "расход": "расход", "трата": "расход", "доход": "доход",
        "перевод": "перевод",
    }
    for alias, type_ in type_aliases.items():
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized):
            draft["type"] = type_
            break

    date_match = re.search(
        r"(?<!\d)(?:20\d{2}-\d{1,2}-\d{1,2}|\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)(?!\d)",
        normalized,
    )
    if date_match:
        candidate = parse_manual_date(date_match.group(), today)
        if candidate is not None:
            draft["op_date"] = candidate.isoformat()
    elif re.search(r"(?<!\w)сегодня(?!\w)", normalized):
        draft["op_date"] = today.isoformat()
    elif re.search(r"(?<!\w)вчера(?!\w)", normalized):
        draft["op_date"] = (today - timedelta(days=1)).isoformat()

    amount_source = normalized if date_match is None else (
        normalized[:date_match.start()] + normalized[date_match.end():]
    )
    amount_match = re.search(
        r"(?<![\d./-])\d[\d\s\u00a0]*(?:[.,]\d{1,2})?\s*(?:₽|р|руб(?:\.|лей|ля)?)?",
        amount_source,
        flags=re.IGNORECASE,
    )
    if amount_match:
        amount = parse_amount(amount_match.group())
        if amount is not None and amount > 0:
            draft["amount"] = str(amount)

    categories = EXPENSE_CATEGORIES + INCOME_CATEGORIES
    for category in sorted(categories, key=len, reverse=True):
        if category.lower().replace("ё", "е") in normalized:
            draft["category"] = category
            break

    direction_aliases = {
        "входящий": "in", "пришел": "in", "вернули": "in",
        "исходящий": "out", "отправил": "out",
        "между своими": "self", "себе": "self",
    }
    for alias, direction in direction_aliases.items():
        if alias in normalized:
            draft["transfer_direction"] = direction
            break

    if "карта" in normalized:
        draft["account"] = "карта"
    elif "наличные" in normalized or re.search(r"(?<!\w)нал(?!\w)", normalized):
        draft["account"] = "нал"

    comment_match = re.search(r"(?:комментарий|коммент|описание)\s*[:=-]\s*(.+)$", text, re.I)
    if comment_match:
        draft["comment"] = comment_match.group(1).strip()[:500] or None

    if draft.get("type") == "перевод":
        draft["category"] = None

    return draft


def _next_required_step(draft: dict) -> str | None:
    if not draft.get("type"):
        return TYPE_STEP
    if not draft.get("amount"):
        return AMOUNT_STEP
    if draft["type"] == "перевод":
        return DIRECTION_STEP if not draft.get("transfer_direction") else None
    if not draft.get("category"):
        return CATEGORY_STEP
    return DATE_STEP if not draft.get("op_date") else None


def _normalized_draft(draft: dict) -> dict:
    draft = dict(draft)
    if draft.get("type") == "перевод":
        draft["category"] = None
    elif draft.get("type") == "расход" and draft.get("category") not in EXPENSE_CATEGORIES:
        draft.pop("category", None)
    elif draft.get("type") == "доход" and draft.get("category") not in INCOME_CATEGORIES:
        draft.pop("category", None)
    return draft


def _previous_step(step: str, draft: dict) -> str | None:
    """Шаг, на который ведёт «Назад» с текущего шага."""
    if step == AMOUNT_STEP:
        return TYPE_STEP
    if step in (CATEGORY_STEP, DIRECTION_STEP):
        return AMOUNT_STEP
    if step == DATE_STEP:
        return DIRECTION_STEP if draft.get("type") == "перевод" else CATEGORY_STEP
    if step == COMMENT_STEP:
        return DATE_STEP
    if step == CONFIRM_STEP:
        return COMMENT_STEP
    return None


def _step_prompt(step: str, draft: dict) -> tuple[str, InlineKeyboardMarkup]:
    if step == TYPE_STEP:
        return "Шаг 1/5 · Выбери тип операции", _type_keyboard()
    if step == AMOUNT_STEP:
        return (
            "Шаг 2/5 · Введи сумму, например 1250,50",
            _keyboard([], back=TYPE_STEP),
        )
    if step == CATEGORY_STEP:
        categories = (
            EXPENSE_CATEGORIES
            if draft.get("type") == "расход"
            else INCOME_CATEGORIES
        )
        return (
            "Шаг 3/5 · Выбери категорию",
            _category_keyboard(categories, back=AMOUNT_STEP),
        )
    if step == DIRECTION_STEP:
        return (
            "Шаг 3/5 · Выбери направление перевода",
            _direction_keyboard(back=AMOUNT_STEP),
        )
    if step == DATE_STEP:
        return (
            "Шаг 4/5 · Выбери дату операции",
            _date_keyboard(back=_previous_step(DATE_STEP, draft)),
        )
    if step == COMMENT_STEP:
        return (
            "Шаг 5/5 · Добавь комментарий или нажми «Пропустить».",
            _optional_keyboard(COMMENT_STEP, back=DATE_STEP),
        )
    raise ValueError(f"Неизвестный шаг ручного ввода: {step}")


async def _show_step(
    event: Message | CallbackQuery,
    user_id: int,
    draft: dict,
    step: str,
) -> None:
    await _save(user_id, step, draft)
    text, markup = _step_prompt(step, draft)
    if isinstance(event, CallbackQuery):
        await _edit_callback(event, text, markup)
    else:
        await event.answer(text, reply_markup=markup)


async def _prompt_missing(event: Message | CallbackQuery, user_id: int, draft: dict) -> None:
    draft = _normalized_draft(draft)
    step = _next_required_step(draft)
    if step is None:
        await _show_confirmation(user_id, event, draft)
        return
    await _show_step(event, user_id, draft, step)


def parse_manual_date(value: str, today: date) -> date | None:
    """Разбирает явные даты и относительные слова, без LLM.

    «Завтра» принимаем: запись можно поставить на следующий день. Дальше
    одного дня вперёд не пускаем, чтобы не плодить далёкие будущие записи.
    """
    normalized = value.strip().lower().replace("ё", "е")
    if normalized in {"сегодня", "today"}:
        return today
    if normalized in {"вчера", "yesterday"}:
        return today - timedelta(days=1)

    resolved = resolve_relative_date(normalized, today)
    if resolved is None or resolved > today + timedelta(days=1):
        return None
    return resolved


def _user_id(message: Message | CallbackQuery) -> int | None:
    user = message.from_user
    return user.id if user is not None else None


async def _edit_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    message = callback.message
    if message is not None and hasattr(message, "edit_text"):
        await message.edit_text(text, reply_markup=reply_markup)


async def _session_for(
    event: Message | CallbackQuery,
) -> dict | None:
    user_id = _user_id(event)
    return await queries.get_manual_capture_session(user_id) if user_id else None


async def _save(user_id: int, step: str, draft: dict) -> None:
    await queries.save_manual_capture_session(user_id, step, draft)


def _confirmation_text(draft: dict) -> str:
    type_ = draft["type"]
    text = f"Проверь: {type_} {_fmt_saved_amount(Decimal(draft['amount']))}"
    if type_ != "перевод":
        text += f" · {draft['category']}"
    else:
        direction = {
            "in": "входящий",
            "out": "исходящий",
            "self": "между своими",
        }[draft["transfer_direction"]]
        text += f" · {direction}"
    text += f" · за {format_day_month(date.fromisoformat(draft['op_date']))}"
    if draft.get("comment"):
        text += f"\n{draft['comment']}"
    return text


def _fmt_saved_amount(value: Decimal) -> str:
    """Копейки в подтверждении; общий формат живёт в capture."""
    from finance_bot.handlers.capture import fmt_saved_amount

    return fmt_saved_amount(value)


async def _show_confirmation(user_id: int, event: Message | CallbackQuery, draft: dict) -> None:
    await _save(user_id, CONFIRM_STEP, draft)
    text = _confirmation_text(draft)
    if isinstance(event, CallbackQuery):
        await _edit_callback(event, text, _confirm_keyboard(back=COMMENT_STEP))
    else:
        await event.answer(text, reply_markup=_confirm_keyboard(back=COMMENT_STEP))


def _clear_list_mode() -> None:
    """Любая отмена/команда снимает ожидание скриншота-списка после /list."""
    from finance_bot.handlers import capture

    capture.clear_list_mode()


@router.message(Command("manual"))
async def cmd_manual(message: Message) -> None:
    user_id = _user_id(message)
    if user_id is None:
        return
    _clear_list_mode()
    await _save(user_id, BRIEF_STEP, {})
    await message.answer(
        "🧾 Ручная запись без ИИ\n\n"
        "Напиши одной фразой всё, что знаешь. Например:\n"
        "«расход 850 Еда дома сегодня, комментарий: ужин»\n"
        "или «перевод 5000 себе вчера»\n\n"
        "Понятные поля возьму из текста, для пропущенного покажу кнопки.",
        reply_markup=_keyboard([]),
    )


@router.message(Command("cancel"))
@router.message(Command("отмена"))
async def cmd_cancel(message: Message) -> None:
    user_id = _user_id(message)
    if user_id is None:
        return
    _clear_list_mode()
    existed = await queries.get_manual_capture_session(user_id)
    await queries.delete_manual_capture_session(user_id)
    await message.answer(
        "Ручной ввод отменён." if existed else "Активного ручного ввода нет."
    )


@router.callback_query(F.data == "manual:cancel")
async def on_cancel(callback: CallbackQuery) -> None:
    user_id = _user_id(callback)
    _clear_list_mode()
    if user_id is not None:
        await queries.delete_manual_capture_session(user_id)
    await _edit_callback(callback, "Ручной ввод отменён.")
    await callback.answer("Отменено")


@router.callback_query(F.data.startswith("manual:type:"))
async def on_type(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    type_ = (callback.data or "").split(":", 2)[-1]
    if not session or user_id is None or session["step"] != TYPE_STEP:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    if type_ not in OPERATION_TYPES:
        await callback.answer("Неизвестный тип", show_alert=True)
        return

    draft = {**session["draft"], "type": type_}
    await _prompt_missing(callback, user_id, draft)
    await callback.answer()


@router.callback_query(F.data.startswith("manual:category:"))
async def on_category(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    category = (callback.data or "").split(":", 2)[-1]
    if not session or user_id is None or session["step"] != CATEGORY_STEP:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    categories = (
        EXPENSE_CATEGORIES
        if session["draft"].get("type") == "расход"
        else INCOME_CATEGORIES
    )
    if category not in categories:
        await callback.answer("Неизвестная категория", show_alert=True)
        return
    draft = {**session["draft"], "category": category}
    await _prompt_missing(callback, user_id, draft)
    await callback.answer()


@router.callback_query(F.data.startswith("manual:direction:"))
async def on_direction(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    direction = (callback.data or "").split(":", 2)[-1]
    if not session or user_id is None or session["step"] != DIRECTION_STEP:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    if direction not in {"in", "out", "self"}:
        await callback.answer("Неизвестное направление", show_alert=True)
        return
    draft = {**session["draft"], "transfer_direction": direction}
    await _prompt_missing(callback, user_id, draft)
    await callback.answer()


@router.callback_query(F.data.startswith("manual:date:"))
async def on_date(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    choice = (callback.data or "").split(":", 2)[-1]
    if not session or user_id is None or session["step"] != DATE_STEP:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    if choice == "custom":
        _, markup = _step_prompt(DATE_STEP, session["draft"])
        await _edit_callback(
            callback,
            "Шаг 4/5 · Введи дату: 2026-09-01, 01.09 или «завтра».",
            markup,
        )
        await callback.answer()
        return

    today = effective_today()
    op_date = today if choice == "today" else today - timedelta(days=1)
    if choice not in {"today", "yesterday"}:
        await callback.answer("Неизвестная дата", show_alert=True)
        return
    draft = {**session["draft"], "op_date": op_date.isoformat()}
    # После даты спрашиваем комментарий (его можно пропустить), потом проверку.
    await _show_step(callback, user_id, draft, COMMENT_STEP)
    await callback.answer()


@router.callback_query(F.data.startswith("manual:back:"))
async def on_back(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    target = (callback.data or "").split(":", 2)[-1]
    if (
        not session
        or user_id is None
        or target not in _BACK_CLEAR_FIELDS
    ):
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    draft = dict(session["draft"])
    for field in _BACK_CLEAR_FIELDS[target]:
        draft.pop(field, None)
    await _show_step(callback, user_id, _normalized_draft(draft), target)
    await callback.answer()


@router.callback_query(F.data.startswith("manual:skip:"))
async def on_skip(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    field = (callback.data or "").split(":", 2)[-1]
    if not session or user_id is None or session["step"] != field:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return
    draft = {**session["draft"], field: None}
    await _show_confirmation(user_id, callback, draft)
    await callback.answer()


@router.callback_query(F.data == "manual:confirm")
async def on_confirm(callback: CallbackQuery) -> None:
    session = await _session_for(callback)
    user_id = _user_id(callback)
    if not session or user_id is None or session["step"] != CONFIRM_STEP:
        await callback.answer(STALE_SESSION_TEXT, show_alert=True)
        return

    draft = session["draft"]
    try:
        operation, duplicate_id = await operation_service.create_operation(
            op_date=date.fromisoformat(draft["op_date"]),
            type_=draft["type"],
            amount=Decimal(draft["amount"]),
            category=draft.get("category"),
            comment=draft.get("comment"),
            account=None,
            transfer_direction=draft.get("transfer_direction"),
            source="бот-ручной",
            check_duplicate=True,
        )
    except (ValueError, TypeError) as exc:
        await callback.answer("Не удалось записать операцию", show_alert=True)
        if callback.message is not None and hasattr(callback.message, "answer"):
            await callback.message.answer(f"Ошибка ручного ввода: {exc}")
        return

    await queries.delete_manual_capture_session(user_id)
    if operation["type"] == "расход":
        await budget_service.notify_after_new_expense(
            getattr(callback, "bot", None), operation["op_date"]
        )
    text = f"✅ Записал: {operation['type']} {_fmt_saved_amount(operation['amount'])}"
    if operation.get("category"):
        text += f" · {operation['category']}"
    if duplicate_id is not None:
        text += "\n❗Похоже на дубль — проверь историю."
    await _edit_callback(callback, text)
    await callback.answer("Записано")


async def handle_text(message: Message) -> bool:
    """Обрабатывает текст только при активной ручной сессии."""
    user_id = _user_id(message)
    if user_id is None or not message.text:
        return False
    session = await queries.get_manual_capture_session(user_id)
    if session is None:
        return False

    step = session["step"]
    draft = dict(session["draft"])
    text = message.text.strip()
    if step == BRIEF_STEP:
        parsed = parse_manual_brief(text, effective_today())
        await _prompt_missing(message, user_id, {**draft, **parsed})
        return True
    if step == AMOUNT_STEP:
        parsed = parse_amount(text)
        try:
            amount = schemas.money(str(parsed)) if parsed is not None and parsed.is_finite() else None
        except schemas.ValidationError:
            amount = None
        if amount is None:
            await message.answer("Не понял сумму. Введи положительное число, например 1250,50.")
            return True
        draft["amount"] = str(amount)
        await _prompt_missing(message, user_id, draft)
        return True

    if step == DATE_STEP:
        op_date = parse_manual_date(text, effective_today())
        if op_date is None:
            await message.answer(
                "Не понял дату. Используй сегодня, вчера, завтра "
                "или YYYY-MM-DD."
            )
            return True
        draft["op_date"] = op_date.isoformat()
        await _show_step(message, user_id, draft, COMMENT_STEP)
        return True

    if step == COMMENT_STEP:
        max_length = 500
        if len(text) > max_length:
            await message.answer(f"Текст слишком длинный: максимум {max_length} символов.")
            return True
        draft[step] = text or None
        await _show_confirmation(user_id, message, draft)
        return True

    await message.answer("Продолжи ручной ввод кнопкой из последнего сообщения или используй /cancel.")
    return True
