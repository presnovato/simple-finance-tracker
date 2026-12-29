import logging

from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, BotCommandScopeChat, Message

from finance_bot.config import ALLOWED_USER_ID
from finance_bot.core.help import BOT_COMMANDS, HELP_TEXT
from finance_bot.webapp import web_app_markup

logger = logging.getLogger(__name__)

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=web_app_markup("Открыть историю", tab="history"))


async def configure_commands(bot: Bot) -> None:
    """Регистрирует меню команд только в чате владельца."""
    try:
        await bot.set_my_commands(
            [BotCommand(command=name, description=text) for name, text in BOT_COMMANDS],
            scope=BotCommandScopeChat(chat_id=ALLOWED_USER_ID),
        )
    except Exception:
        logger.exception("Не удалось установить меню команд")
