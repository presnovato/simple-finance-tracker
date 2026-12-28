"""Общие помощники API-роутов."""

from datetime import date, datetime

from aiohttp import web

from finance_bot.api import schemas
from finance_bot.services import balance


async def overview_start_ts(request: web.Request, start: date | None) -> datetime | None:
    if not schemas.query_bool(request.query.get("since_anchor")) or not start:
        return None
    snapshot = await balance.get_snapshot()
    if snapshot and snapshot["anchor_date"] == start:
        return snapshot["anchor_ts"]
    return None


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)
