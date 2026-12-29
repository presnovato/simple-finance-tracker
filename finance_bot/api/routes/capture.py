"""Захват операций из TMA: текст, файл и подтверждение пакета."""

from __future__ import annotations

import hashlib
import logging
import mimetypes

from aiohttp import web

from finance_bot.api.context import BUDGET_BOT_KEY
from finance_bot.api.routes._common import _error
from finance_bot.core.dates import effective_today
from finance_bot.services import capture_intake

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 4000


def _idempotency_key(request: web.Request) -> str | None:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key or len(key) > 200:
        return None
    return key


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


async def capture_text(request: web.Request) -> web.Response:
    key = _idempotency_key(request)
    if key is None:
        return _error("нужен корректный Idempotency-Key")
    try:
        data = await request.json()
    except (web.HTTPBadRequest, ValueError, TypeError):
        return _error("некорректный JSON")
    if not isinstance(data, dict) or set(data) != {"text"}:
        return _error("ожидается поле text")
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return _error("текст операции пустой")
    if len(text) > MAX_TEXT_LENGTH:
        return _error("текст слишком длинный")

    bot = request.app.get(BUDGET_BOT_KEY)
    status, payload = await capture_intake.run_idempotent(
        "capture:text",
        key,
        data,
        lambda: _capture_text_result(text, key, bot),
    )
    return web.json_response(payload, status=status)


async def _capture_text_result(text: str, key: str, bot):
    result = await capture_intake.capture_text(
        text, key=key, bot=bot, today=effective_today()
    )
    return 200, result


async def _read_multipart(request: web.Request):
    file_data: bytes | None = None
    filename: str | None = None
    mime = ""
    fields: dict[str, str] = {}
    reader = await request.multipart()
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "file":
            if file_data is not None:
                return None, None, None, None, "ожидается один файл"
            filename = part.filename
            mime = (part.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            file_data = await part.read(decode=False)
        else:
            fields[part.name or ""] = (await part.text()).strip()
    return file_data, filename, mime, fields, None


async def capture_file(request: web.Request) -> web.Response:
    key = _idempotency_key(request)
    if key is None:
        return _error("нужен корректный Idempotency-Key")
    try:
        data, filename, mime, fields, problem = await _read_multipart(request)
    except (web.HTTPBadRequest, ValueError, AssertionError):
        return _error("ожидается multipart/form-data с файлом")
    if problem:
        return _error(problem)
    if data is None:
        return _error("файл не передан")
    if not mime and filename:
        mime = (mimetypes.guess_type(filename)[0] or "").lower()
    mime = mime or "application/octet-stream"
    many = _flag((fields or {}).get("many"))
    force = _flag((fields or {}).get("force"))
    file_id = "sha256:" + hashlib.sha256(data).hexdigest()
    bot = request.app.get(BUDGET_BOT_KEY)

    async def action():
        return await capture_intake.capture_file(
            data,
            mime,
            filename,
            file_unique_id=file_id,
            key=key,
            many=many,
            force_repeat=force,
            bot=bot,
            today=effective_today(),
        )

    status, payload = await capture_intake.run_idempotent(
        "capture:file", key,
        {"file": file_id, "mime": mime, "many": many, "force": force}, action,
    )
    return web.json_response(payload, status=status)


async def confirm_batch(request: web.Request) -> web.Response:
    key = _idempotency_key(request)
    if key is None:
        return _error("нужен корректный Idempotency-Key")
    token = (request.match_info.get("token") or "").strip()
    if not token:
        return _error("некорректный пакет")
    try:
        data = await request.json()
    except (web.HTTPBadRequest, ValueError, TypeError):
        return _error("некорректный JSON")
    if not isinstance(data, dict) or set(data) != {"action"}:
        return _error("ожидается поле action")
    action = data.get("action")
    if action not in ("save", "cancel"):
        return _error("действие должно быть save или cancel")
    bot = request.app.get(BUDGET_BOT_KEY)

    async def run():
        result = await capture_intake.confirm_batch(token, action, bot=bot)
        status_code = {"invalid": 400, "retry": 503}.get(result.get("status"), 200)
        return status_code, result

    status, payload = await capture_intake.run_idempotent(
        "capture:batch", key, {"token": token, "action": action}, run
    )
    return web.json_response(payload, status=status)


def register(app: web.Application) -> None:
    app.router.add_post("/api/capture/text", capture_text)
    app.router.add_post("/api/capture/file", capture_file)
    app.router.add_post("/api/capture/batch/{token}", confirm_batch)
