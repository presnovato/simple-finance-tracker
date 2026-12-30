"""Тексты и форматирование захвата операций — общие для бота и TMA."""

import re
from decimal import ROUND_HALF_UP, Decimal

from finance_bot.config import plural_ru

SCREENSHOT_BATCH_SIZE = 20
# Bot API не отдаёт getFile для файлов больше 20 МБ.
MAX_TELEGRAM_FILE_BYTES = 20 * 1024 * 1024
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
    "🤷 Ничего не распознал. Ничего не записал.\n"
    "Пришли другой скриншот без обрезки списка, загрузи файл или введи "
    "траты текстом — например: «450 еда вне дома»."
)
UNSUPPORTED_FILE_TEXT = (
    "⚠️ Принимаю PDF-чеки, выписки в PDF или TXT и картинки.\n\n"
    "Что подойдёт:\n"
    "• PDF-чек из банка (Сбер, Т-Банк, Альфа): открой чек в приложении "
    "банка, сохрани файлом и пришли сюда;\n"
    "• фото или скриншот чека — подойдёт и для ВТБ.\n\n"
    "Word, Excel, архивы и другие документы не открываю. "
    "Если чека нет — напиши трату текстом: «такси 450» или используй /manual."
)
BATCH_GONE_TEXT = "Этого списка уже нет. Пришли скриншот, файл или текст ещё раз."
INVALID_TEXT_FILE_TEXT = "Пришли непустой TXT в UTF-8 или Windows-1251 до 64 КБ."


def decode_text_file(data: bytes) -> str:
    if len(data) > 65536 or data.startswith((b"%PDF-", b"PK\x03\x04")):
        raise ValueError(INVALID_TEXT_FILE_TEXT)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1251")
        except UnicodeDecodeError as exc:
            raise ValueError(INVALID_TEXT_FILE_TEXT) from exc
    if not text.strip() or re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", text):
        raise ValueError(INVALID_TEXT_FILE_TEXT)
    return text.strip()


def is_batch_text(text: str) -> bool:
    rows = re.split(r"[;\r\n]+", text)
    return sum(bool(re.search(r"\d", row)) for row in rows) >= 2


FILE_TOO_LARGE_TEXT = (
    "⚠️ Файл больше 20 МБ — Telegram не отдаёт такие файлы боту. "
    "Пришли чек меньшего размера."
)
PDF_CORRUPT_TEXT = (
    "⚠️ PDF повреждён или не читается. Ничего не записал — пришли другой файл "
    "или введи трату вручную."
)
REPEAT_FILE_TEXT = "Этот файл уже присылали {first_seen}. Записать ещё раз?"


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


def has_pdf_structure(data: bytes) -> bool:
    return (
        data.startswith(b"%PDF-")
        and data.rstrip().endswith(b"%%EOF")
        and b"startxref" in data[-2048:]
    )


def confirmation_text(
    op: dict, duplicate: bool = False, *, review_hint: str = "проверь (reply, если что не так)."
) -> str:
    from finance_bot.core.dates import effective_today, format_day_month

    amount = fmt_saved_amount(op["amount"])
    if op["type"] == "перевод" and op.get("transfer_direction") == "in":
        amount = f"+{amount}"
    parts = [f"✅ Записал: {op['type']} {amount}"]
    if op["type"] != "перевод" and op.get("category"):
        parts[0] += f" · {op['category']}"
    if op.get("date") and op["date"] != effective_today():
        parts[0] += f" · за {format_day_month(op['date'])}"
    if op.get("comment"):
        parts.append(op["comment"])
    if op.get("needs_review"):
        parts.append(f"⚠️ Не уверен в разборе — {review_hint}")
    if duplicate:
        parts.append("❗Похоже на дубль — сегодня уже есть операция "
                     "с такой суммой.")
    return "\n".join(parts)


def batch_result(saved: int) -> str:
    if not saved:
        return "Новых операций нет."
    noun = plural_ru(saved, ("операцию", "операции", "операций"))
    return f"Сохранил {saved} {noun}."
