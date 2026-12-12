"""Глобальный обработчик ошибок: владелец видит сбой, а не тишину.

Логи не ограничиваются, а сообщения владельцу — не чаще одного раза в
``NOTIFY_INTERVAL_SECONDS``. Текст нейтральный: после частичного сохранения
нельзя утверждать, что «ничего не сохранено».

Лимит относится только к сообщениям в чат. Ответ на ``callback_query``
уходит всегда: без него Telegram оставляет «крутилку» на кнопке, и сбой
выглядит как зависший интерфейс.
"""

from __future__ import annotations

import logging
import time

from aiogram import Dispatcher
from aiogram.types import CallbackQuery, ErrorEvent, InlineKeyboardMarkup, Message

from finance_bot.webapp import web_app_markup

logger = logging.getLogger(__name__)

NOTIFY_INTERVAL_SECONDS = 60
MESSAGE_FAILURE_TEXT = (
    "⚠️ Ошибка при обработке — проверь последние операции в «Истории»."
)
CALLBACK_FAILURE_TEXT = "Ошибка, попробуй ещё раз"
HISTORY_BUTTON_TEXT = "Открыть историю"

_last_notified_at: float | None = None


def _should_notify(now: float) -> bool:
    global _last_notified_at
    if (
        _last_notified_at is not None
        and now - _last_notified_at < NOTIFY_INTERVAL_SECONDS
    ):
        return False
    _last_notified_at = now
    return True


def _history_markup() -> InlineKeyboardMarkup | None:
    """Кнопка «История»; при пустом ``TMA_URL`` helper вернёт ``None``."""
    return web_app_markup(HISTORY_BUTTON_TEXT, tab="history")


async def _notify_message(message: Message) -> None:
    await message.answer(MESSAGE_FAILURE_TEXT, reply_markup=_history_markup())


async def _answer_callback(callback: CallbackQuery) -> None:
    # Вне лимита: индикатор кнопки должен остановиться при каждом нажатии.
    await callback.answer(CALLBACK_FAILURE_TEXT, show_alert=True)


async def handle_error(event: ErrorEvent) -> None:
    try:
        logger.error(
            "Ошибка при обработке update: type=%s id=%s",
            event.update.event_type,
            event.update.update_id,
            exc_info=event.exception,
        )
    except Exception:
        logger.exception("Не удалось залогировать ошибку обработки")

    callback = event.update.callback_query
    if callback is not None:
        try:
            await _answer_callback(callback)
        except Exception:
            # Обработчик ошибок не должен падать сам.
            logger.exception("Не удалось ответить на callback_query")
        return

    message = event.update.message
    if message is None:
        return

    try:
        if not _should_notify(time.monotonic()):
            return
        await _notify_message(message)
    except Exception:
        # Обработчик ошибок не должен падать сам.
        logger.exception("Не удалось сообщить владельцу об ошибке")


def register(dispatcher: Dispatcher) -> None:
    """Подключает обработчик к диспетчеру (вызывается первым в main.py)."""
    dispatcher.errors.register(handle_error)
