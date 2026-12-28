import logging

from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import BotCommand, BotCommandScopeChat, Message

from finance_bot.config import ALLOWED_USER_ID
from finance_bot.webapp import web_app_markup

logger = logging.getLogger(__name__)

router = Router()

# Меню «/» в Telegram. Имена команд — только латиница, цифры и «_».
BOT_COMMANDS = (
    ("manual", "Ручной ввод операции без ИИ"),
    ("dashboard", "Сводка расходов"),
    ("budget", "Недельный бюджет"),
    ("balance", "Текущий баланс или новое значение"),
    ("list", "Разобрать скриншот списка трат за день"),
    ("note", "Заметка к операции (ответом на подтверждение)"),
    ("export", "Выгрузить операции или копию базы"),
    ("backup", "Копия базы за нужный день"),
    ("remind", "Время вечернего напоминания"),
    ("cancel", "Отменить ручной ввод"),
    ("start", "Справка"),
)

HELP_TEXT = """💰 Как записать расход

Отправь «такси 450» или «кофе 200». Я запишу операцию и пришлю подтверждение.

Можно отправить PDF-чек из Сбера, Т-Банка или Альфы, фото или скриншот чека ВТБ.

Чтобы исправить запись, ответь на подтверждение «это продукты, 540» или напиши «исправь сумму на 540» — покажу последние операции. Чтобы удалить, ответь «удали».

✍️ Ввод операций
/manual — добавить без ИИ
/cancel — отменить ручной ввод
/list — разобрать скриншот трат за день
/note текст — добавить заметку в ответ на подтверждение

📊 Деньги
/dashboard — посмотреть расходы
/budget — проверить бюджет на неделю
/balance — узнать баланс
/balance 15000 — задать новый баланс

💳 Платежи
Открой «Платежи» в приложении, чтобы добавить регулярный расход, подтвердить оплату или отменить запись.

⚙️ Настройки и данные
/remind 21:30 — задать время напоминания
/export — выгрузить операции или копию базы
/backup — получить копию базы за нужный день
"""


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
