"""aiohttp-сервер API и собранной статики TMA."""

import asyncio
import html
import logging
import os
import re
import time
from pathlib import Path

from aiogram import Bot
from aiohttp import web

from finance_bot.api.auth import (AUTHENTICATOR_KEY, Authenticator,
                                  TelegramInitDataAuthenticator, auth_middleware,
                                  default_authenticator)
from finance_bot.api.context import BUDGET_BOT_KEY
from finance_bot.api.mcp import register as register_mcp
from finance_bot.api.routes import setup_routes
from finance_bot.config import RAILWAY_ENV_VARS
from finance_bot.database import connection
from finance_bot.services import bundle, scheduler, watchdog

logger = logging.getLogger(__name__)
TMA_DIST = Path(__file__).resolve().parents[2] / "tma" / "dist"
DB_CHECK_TIMEOUT_SECONDS = 2


def _has_railway_env() -> bool:
    return any(os.getenv(name) for name in RAILWAY_ENV_VARS)


async def _database_ok() -> bool:
    try:
        await asyncio.wait_for(
            connection.get_pool().fetchrow("SELECT 1"),
            timeout=DB_CHECK_TIMEOUT_SECONDS,
        )
    except Exception:
        return False
    return True


async def health(_: web.Request) -> web.Response:
    db_ok = await _database_ok()
    scheduler_ok = scheduler.is_running()
    healthy = db_ok and scheduler_ok
    return web.json_response(
        {
            "status": "ok" if healthy else "degraded",
            "db": db_ok,
            "scheduler": scheduler_ok,
            "polling_last_ok": watchdog.last_ok_iso(),
            "version": os.getenv("RAILWAY_GIT_COMMIT_SHA") or None,
            "tma_bundle_fresh": bundle.is_bundle_fresh(),
        },
        status=200 if healthy else 503,
    )


_NO_CACHE_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}

_HASHED_ASSET = re.compile(r"/assets/[^/]+-[A-Za-z0-9_-]{8}\.(?:js|css|svg)")

# Плашка стоит в потоке над приложением, а не поверх него: шапку не закрывает.
_STALE_BANNER_STYLE = (
    "padding:10px 14px;background:#3b2314;color:#ffd9b0;"
    "font:13px/1.35 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
    "text-align:center;"
)
# Короткий текст: полное объяснение с датой сборки бот присылает в чат при старте.
_STALE_BANNER_TEXT = (
    "⚠️ Открыта устаревшая сборка мини-приложения — "
    "правки из исходников ещё не собраны"
)
_STALE_CHECK_TTL_SECONDS = 60
_stale_check: tuple[float, bool] | None = None


async def _stale_bundle_banner() -> str:
    global _stale_check
    now = time.monotonic()
    if _stale_check is None or now - _stale_check[0] >= _STALE_CHECK_TTL_SECONDS:
        # Хеш читает 57 файлов: считаем вне event loop и не на каждый запрос.
        stale = await asyncio.to_thread(bundle.freshness_notice) is not None
        _stale_check = (now, stale)
    if not _stale_check[1]:
        return ""
    return (
        f'<div id="stale-bundle" style="{_STALE_BANNER_STYLE}">'
        f"{html.escape(_STALE_BANNER_TEXT)}</div>"
    )


@web.middleware
async def _compression_middleware(request: web.Request, handler):
    response = await handler(request)
    if request.method != "GET":
        return response
    static = isinstance(response, web.FileResponse) and (
        request.path.startswith("/assets/") or handler is index
    )
    # Bound synchronous compression work on the event loop.
    large_json = (
        request.path.startswith("/api/")
        and response.status == 200
        and response.content_type == "application/json"
        and 2048 <= (response.content_length or 0) <= 256 * 1024
        and "Content-Encoding" not in response.headers
    )
    if static or large_json:
        response.headers["Vary"] = "Accept-Encoding"
        # Keep partial and conditional file transfers on aiohttp's native path.
        if "Range" not in request.headers and not any(
            name.lower().startswith("if-") for name in request.headers
        ):
            encodings = request.headers.get("Accept-Encoding", "").lower().split(",")
            if any(token.strip() == "gzip" for token in encodings):
                response.enable_compression(force=web.ContentCoding.gzip)
    return response


async def _apply_delivery_cache_headers(
    request: web.Request, response: web.StreamResponse
) -> None:
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.path.startswith("/assets/") and response.status in (200, 206, 304):
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable"
            if _HASHED_ASSET.fullmatch(request.path) else "no-cache"
        )


async def index(request: web.Request) -> web.Response:
    if request.path.startswith("/api/"):
        raise web.HTTPNotFound()
    index_file = TMA_DIST / "index.html"
    if not await asyncio.to_thread(index_file.is_file):
        return web.json_response(
            {"error": "TMA не собрана: выполните npm run build в tma"}, status=503
        )
    # Имена ассетов хешированы и неизменяемы, а index.html — точка входа:
    # если WebView Telegram закеширует его, приложение навсегда останется
    # на старом бандле. Явно запрещаем кеширование.
    banner = await _stale_bundle_banner()
    if not banner:
        return web.FileResponse(index_file, headers=_NO_CACHE_HEADERS)
    # Сам dist не трогаем: плашку добавляем в отдаваемый HTML на лету.
    try:
        markup = await asyncio.to_thread(
            index_file.read_text, encoding="utf-8"
        )
    except (OSError, UnicodeDecodeError):
        return web.FileResponse(index_file, headers=_NO_CACHE_HEADERS)
    markup, inserted = re.subn(r"<body[^>]*>", lambda m: m.group(0) + banner, markup, count=1)
    if not inserted:
        logger.warning("В tma/dist/index.html не найден <body>: плашка не показана")
    return web.Response(
        text=markup, content_type="text/html", headers=_NO_CACHE_HEADERS
    )


def create_app(
    authenticator: Authenticator | None = None,
    bot: Bot | None = None,
) -> web.Application:
    resolved = authenticator or default_authenticator()
    if _has_railway_env() and not isinstance(
        resolved, TelegramInitDataAuthenticator
    ):
        # Mock-профиль и любой другой аутентификатор недопустимы в production.
        raise RuntimeError(
            "На Railway допустим только TelegramInitDataAuthenticator — "
            "mock-профиль запускать в production нельзя"
        )
    app = web.Application(
        middlewares=[auth_middleware, _compression_middleware],
        client_max_size=21 * 1024 * 1024,
    )
    app.on_response_prepare.append(_apply_delivery_cache_headers)
    app[AUTHENTICATOR_KEY] = resolved
    app[BUDGET_BOT_KEY] = bot
    app.router.add_get("/health", health)
    setup_routes(app)
    register_mcp(app)
    assets = TMA_DIST / "assets"
    if assets.exists():
        app.router.add_static("/assets", assets, append_version=False)
    app.router.add_get("/{path:.*}", index)
    return app


async def start_server(port: int, bot: Bot | None = None) -> web.AppRunner:
    runner = web.AppRunner(create_app(bot=bot))
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("TMA API слушает 0.0.0.0:%d", port)
    return runner
