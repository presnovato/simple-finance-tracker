"""Сервисные действия владельца из TMA: справка, напоминание, выгрузка, копия."""

from __future__ import annotations

import logging
from datetime import date

from aiogram.types import BufferedInputFile, FSInputFile
from aiohttp import web

from finance_bot.api.context import BUDGET_BOT_KEY
from finance_bot.api.routes._common import _error
from finance_bot.config import ALLOWED_USER_ID
from finance_bot.core.dates import effective_today, resolve_relative_date
from finance_bot.core.help import BOT_COMMANDS, HELP_TEXT
from finance_bot.services import backup as backup_service
from finance_bot.services import capture_intake
from finance_bot.services import export_files
from finance_bot.services import scheduler

logger = logging.getLogger(__name__)


def _optional_idempotency_key(request: web.Request) -> str | None:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key:
        return None
    if len(key) > 200:
        return ""
    return key


async def help_page(_: web.Request) -> web.Response:
    return web.json_response({
        "text": HELP_TEXT,
        "commands": [
            {"name": name, "description": description}
            for name, description in BOT_COMMANDS
        ],
    })


async def get_reminder(_: web.Request) -> web.Response:
    return web.json_response({"time": await scheduler.get_reminder_time()})


async def update_reminder(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except (web.HTTPBadRequest, ValueError, TypeError):
        return _error("некорректный JSON")
    if not isinstance(data, dict) or set(data) != {"time"}:
        return _error("ожидается поле time")
    value = data.get("time")
    if not isinstance(value, str):
        return _error("укажи время в формате ЧЧ:ММ")
    saved = await scheduler.update_reminder_time(value)
    if saved is None:
        return _error("укажи время в формате ЧЧ:ММ")
    return web.json_response({"time": saved})


def _bot_of(request: web.Request):
    return request.app.get(BUDGET_BOT_KEY)


async def send_export(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except (web.HTTPBadRequest, ValueError, TypeError):
        return _error("некорректный JSON")
    if not isinstance(data, dict) or set(data) != {"period", "format"}:
        return _error("ожидаются period и format")
    period, fmt = data.get("period"), data.get("format")
    if not isinstance(period, str) or not isinstance(fmt, str):
        return _error("некорректные параметры выгрузки")
    if period not in export_files.PERIODS or fmt not in export_files.FORMATS:
        return _error("некорректные параметры выгрузки")
    key = _optional_idempotency_key(request)
    if key == "":
        return _error("нужен корректный Idempotency-Key")
    bot = _bot_of(request)

    async def action():
        if bot is None:
            return 503, {
                "status": "bot_unavailable",
                "error": "бот недоступен — не могу отправить файл в чат",
            }
        try:
            export = await export_files.build_export(
                period, fmt, effective_today()
            )
            await bot.send_document(
                ALLOWED_USER_ID,
                BufferedInputFile(export["content"], filename=export["filename"]),
                caption=export["caption"],
            )
        except Exception:
            logger.exception("Не удалось отправить выгрузку в чат владельца")
            return 502, {
                "status": "failed",
                "error": "Не удалось отправить файл в чат. Попробуй ещё раз.",
            }
        return 200, {
            "status": "sent",
            "period": export["period"],
            "format": export["format"],
            "label": export["label"],
            "filename": export["filename"],
            "operations_count": export["operations_count"],
            "caption": export["caption"],
            "message": (
                f"Файл отправлен в чат с ботом: {export['filename']} "
                f"({export['operations_count']} шт.)."
            ),
        }

    if key is None:
        status, payload = await action()
        return web.json_response(payload, status=status)
    status, payload = await capture_intake.run_idempotent(
        "service:export", key, data, action
    )
    return web.json_response(payload, status=status)


async def list_backups(_: web.Request) -> web.Response:
    backups = backup_service.list_backups()
    return web.json_response({
        "today": effective_today().isoformat(),
        "items": [backup_service.backup_json(item) for item in backups],
    })


async def send_backup(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except (web.HTTPBadRequest, ValueError, TypeError):
        return _error("некорректный JSON")
    if not isinstance(data, dict) or not set(data) <= {"now", "date"}:
        return _error("ожидаются now или date")
    now = data.get("now", False)
    if not isinstance(now, bool):
        return _error("now должен быть булевым значением")
    raw_date = data.get("date")
    if raw_date is not None and not isinstance(raw_date, str):
        return _error("дата должна быть строкой")
    if not now and raw_date is None:
        requested = effective_today()
    elif raw_date:
        raw_date = raw_date.strip()
        try:
            requested = date.fromisoformat(raw_date)
        except ValueError:
            requested = resolve_relative_date(raw_date, effective_today())
        if requested is None:
            return _error("не понял дату копии")
    else:
        requested = effective_today()
    key = _optional_idempotency_key(request)
    if key == "":
        return _error("нужен корректный Idempotency-Key")
    bot = _bot_of(request)

    async def action():
        if bot is None:
            return 503, {
                "status": "bot_unavailable",
                "error": "бот недоступен — не могу отправить копию в чат",
            }
        if now:
            stored = await backup_service.store_daily_backup(bot)
            if stored is None:
                return 200, {
                    "status": "failed",
                    "message": "⚠️ Не смог создать копию — попробуй позже.",
                }
            requested_date = stored.date
            nearest = False
        else:
            stored, nearest = backup_service.select_backup(
                backup_service.list_backups(), requested
            )
            if stored is None:
                return 200, {
                    "status": "empty",
                    "message": backup_service.NO_BACKUPS_TEXT,
                }
            requested_date = requested
        if stored.size_bytes > backup_service.MAX_UPLOAD_BYTES:
            return 200, {
                "status": "too_large",
                "message": backup_service.oversize_text(stored),
                "backup": backup_service.backup_json(stored),
            }
        caption = backup_service.backup_caption(
            stored, requested_date, nearest=nearest
        )
        try:
            await bot.send_document(
                ALLOWED_USER_ID,
                FSInputFile(
                    stored.archive_path, filename=stored.archive_path.name
                ),
                caption=caption,
            )
        except Exception:
            logger.exception("Не удалось отправить копию базы в чат владельца")
            return 502, {
                "status": "failed",
                "error": "Не удалось отправить файл в чат. Попробуй ещё раз.",
            }
        message = (
            f"Бэкап за {backup_service.format_backup_date(stored.date)} "
            "отправлен в чат с ботом."
        )
        if nearest:
            message = (
                f"За {backup_service.format_backup_short(requested_date)} копии нет — "
                f"отправил ближайшую за "
                f"{backup_service.format_backup_short(stored.date)}."
            )
        return 200, {
            "status": "sent",
            "requested_date": requested_date.isoformat(),
            "nearest": nearest,
            "filename": stored.archive_path.name,
            "caption": caption,
            "backup": backup_service.backup_json(stored),
            "message": message,
        }

    if key is None:
        status, payload = await action()
        return web.json_response(payload, status=status)
    status, payload = await capture_intake.run_idempotent(
        "service:backup", key, data, action
    )
    return web.json_response(payload, status=status)


def register(app: web.Application) -> None:
    app.router.add_get("/api/service/help", help_page)
    app.router.add_get("/api/settings/reminder", get_reminder)
    app.router.add_put("/api/settings/reminder", update_reminder)
    app.router.add_post("/api/export/send", send_export)
    app.router.add_get("/api/backup", list_backups)
    app.router.add_post("/api/backup/send", send_backup)
