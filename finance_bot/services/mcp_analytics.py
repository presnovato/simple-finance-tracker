"""Сводка, аналитика и поиск операций через MCP."""

from datetime import date

from finance_bot.api import schemas
from finance_bot.api.routes.analytics import category_comparison_payload
from finance_bot.api.routes.operations import operations_payload
from finance_bot.api.routes.summary import summary_payload
from finance_bot.config import OPERATION_TYPES
from finance_bot.services import mcp_operations

MAX_SEARCH_DAYS = 3660


def effective_today():
    return mcp_operations.effective_today()


async def get_summary(month: object | None = None) -> dict:
    return await summary_payload(month, today=effective_today())


async def get_category_comparison(month: object | None = None) -> dict:
    return await category_comparison_payload(month, today=effective_today())


def _optional_bool(value: object, name: str) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise schemas.ValidationError(f"{name} must be a boolean")
    return value


def _search_date(value: object, name: str) -> date | None:
    if value is None:
        return None
    parsed = schemas.iso_date(value)
    if parsed.isoformat() != value:
        raise schemas.ValidationError(f"{name} должна быть в формате YYYY-MM-DD")
    return parsed


async def search_operations(
    *,
    date_from: object = None,
    date_to: object = None,
    date: object = None,
    type_: object = None,
    category: object = None,
    category_null: object = None,
    q: object = None,
    needs_review: object = None,
    deleted: object = None,
    cursor: object = None,
) -> dict:
    parsed_from = _search_date(date_from, "date_from")
    parsed_to = _search_date(date_to, "date_to")
    op_date = _search_date(date, "date")
    if parsed_from is not None and parsed_to is not None:
        if parsed_from > parsed_to:
            raise schemas.ValidationError(
                "начало периода не может быть позже конца"
            )
        if (parsed_to - parsed_from).days + 1 > MAX_SEARCH_DAYS:
            raise schemas.ValidationError(
                f"период поиска не может превышать {MAX_SEARCH_DAYS} дней"
            )
    if type_ is not None and type_ not in OPERATION_TYPES:
        raise schemas.ValidationError("неизвестный тип операции")
    if category is not None and (
        not isinstance(category, str) or not category.strip()
    ):
        raise schemas.ValidationError("category must be a non-empty string")
    if cursor is not None and (
        not isinstance(cursor, str) or not cursor.strip()
    ):
        raise schemas.ValidationError("cursor must be a non-empty string")
    parsed_cursor = schemas.decode_cursor(cursor) if cursor is not None else None
    category_null = _optional_bool(category_null, "category_null")
    needs_review = _optional_bool(needs_review, "needs_review")
    deleted = _optional_bool(deleted, "deleted")
    query = None
    if q is not None:
        if not isinstance(q, str):
            raise schemas.ValidationError("q должен быть строкой")
        query = q.strip()
        if len(query) > 100:
            raise schemas.ValidationError("q не может быть длиннее 100 символов")
        query = query or None
    return await operations_payload(
        before=parsed_cursor,
        category=category,
        category_null=category_null,
        type_=type_,
        q=query,
        needs_review=needs_review,
        op_date=op_date,
        date_from=parsed_from,
        date_to=parsed_to,
        deleted=deleted,
    )
