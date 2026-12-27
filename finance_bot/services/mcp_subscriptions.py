"""Подписки и ближайшие платежи через MCP: чтение и запись."""

from datetime import date

from finance_bot.api import schemas
from finance_bot.api.routes.subscriptions import subscriptions_payload
from finance_bot.api.routes.upcoming import upcoming_payload
from finance_bot.core.subscriptions import next_charge_after
from finance_bot.database import queries
from finance_bot.services import budget as budget_service
from finance_bot.services import mcp_operations
from finance_bot.services.mcp_operations import (
    INPUT_ERRORS,
    _idempotent_write,
    _invalid,
    _not_found,
    _valid_id,
)

SUBSCRIPTION_PATCH_FIELDS = {
    "title", "amount", "period", "next_charge", "category", "comment", "status",
}


def effective_today():
    return mcp_operations.effective_today()


async def list_subscriptions(status: str = "active") -> dict:
    return await subscriptions_payload(status, effective_today())


async def get_upcoming() -> dict:
    return await upcoming_payload(effective_today())


async def create(
    payload: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    return await _idempotent_write(
        "finance_create_subscription",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _create(payload, dry_run=dry_run),
    )


async def _create(payload: object, *, dry_run: bool) -> dict:
    try:
        if not isinstance(payload, dict):
            raise schemas.ValidationError("ожидается JSON-объект")
        if "amount" in payload and not isinstance(payload["amount"], str):
            raise schemas.ValidationError("amount must be a string")
        fields = schemas.subscription_create(payload, effective_today())
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        return {
            "dry_run": True,
            "created": False,
            "subscription": {
                "title": fields["title"],
                "amount": schemas.money_string(fields["amount"]),
                "period": fields["period"],
                "next_charge": fields["next_charge"].isoformat(),
                "category": fields["category"],
                "comment": fields["comment"],
                "status": "active",
            },
        }
    subscription = await queries.insert_subscription(**fields)
    return {
        "created": True,
        "subscription": schemas.subscription_json(subscription),
        "replayed": False,
    }


def _expected_matches(current: dict, expected: object) -> bool:
    if expected is None:
        return True
    if not isinstance(expected, dict):
        raise schemas.ValidationError("expected должен быть объектом")
    unknown = set(expected) - SUBSCRIPTION_PATCH_FIELDS
    if unknown:
        raise schemas.ValidationError(
            f"неизвестные поля expected: {', '.join(sorted(unknown))}"
        )
    for field, value in expected.items():
        if field == "amount":
            if not isinstance(value, str):
                raise schemas.ValidationError("amount must be a string")
            expected_value = schemas.nonnegative_money(value, "amount")
        elif field == "next_charge":
            expected_value = schemas.iso_date(value)
        elif field == "period":
            if value not in {"monthly", "yearly"}:
                raise schemas.ValidationError("period должен быть monthly или yearly")
            expected_value = value
        elif field == "status":
            if value not in {"active", "cancelled"}:
                raise schemas.ValidationError("неизвестный статус подписки")
            expected_value = value
        else:
            if value is not None and not isinstance(value, str):
                raise schemas.ValidationError(
                    f"поле expected {field} должно быть строкой"
                )
            expected_value = (
                value.strip() or None if isinstance(value, str) else value
            )
        if expected_value != current.get(field):
            return False
    return True


def _apply_resume(current: dict, fields: dict) -> dict:
    if (
        fields.get("status") == "active"
        and current.get("status") == "cancelled"
    ):
        if "next_charge" not in fields and current.get("billing_day"):
            fields["billing_day"] = current["billing_day"]
        next_charge = fields.get("next_charge", current["next_charge"])
        while next_charge <= effective_today():
            next_charge = next_charge_after(
                next_charge, current["period"], current.get("billing_day")
            )
        fields["next_charge"] = next_charge
    return fields


async def update(
    subscription_id: object,
    changes: object,
    *,
    idempotency_key: object = None,
    expected: object = None,
    dry_run: bool = False,
) -> dict:
    arguments = {"id": subscription_id, "changes": changes}
    if expected is not None:
        arguments["expected"] = expected
    return await _idempotent_write(
        "finance_update_subscription",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _update(
            subscription_id, changes, expected=expected, dry_run=dry_run
        ),
    )


async def _update(
    subscription_id: object,
    changes: object,
    *,
    expected: object,
    dry_run: bool,
) -> dict:
    if not _valid_id(subscription_id):
        return _not_found()
    current = await queries.get_subscription(subscription_id)
    if current is None:
        return _not_found()
    try:
        if not isinstance(changes, dict):
            raise schemas.ValidationError("changes must be an object")
        if "amount" in changes and not isinstance(changes["amount"], str):
            raise schemas.ValidationError("amount must be a string")
        fields = schemas.subscription_patch(changes, current)
        if not _expected_matches(current, expected):
            return {"error": "conflict"}
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    fields = _apply_resume(current, fields)
    if dry_run:
        return {
            "dry_run": True,
            "updated": False,
            "before": schemas.subscription_json(current),
            "after": schemas.subscription_json({**current, **fields}),
        }
    updated = await queries.patch_subscription(subscription_id, fields)
    if updated is None:
        return _not_found()
    return {"updated": True, "subscription": schemas.subscription_json(updated)}


async def cancel(
    subscription_id: object,
    *,
    idempotency_key: object = None,
    dry_run: bool = False,
) -> dict:
    return await _idempotent_write(
        "finance_cancel_subscription",
        idempotency_key,
        {"id": subscription_id},
        dry_run=dry_run,
        action=lambda: _cancel(subscription_id, dry_run=dry_run),
    )


async def _cancel(subscription_id: object, *, dry_run: bool) -> dict:
    if not _valid_id(subscription_id):
        return _not_found()
    current = await queries.get_subscription(subscription_id)
    if current is None:
        return _not_found()
    already = current.get("status") == "cancelled"
    if dry_run:
        return {
            "dry_run": True,
            "cancelled": False,
            "already_cancelled": already,
            "before": schemas.subscription_json(current),
            "after": schemas.subscription_json({**current, "status": "cancelled"}),
        }
    if already:
        return {
            "cancelled": True,
            "already_cancelled": True,
            "subscription": schemas.subscription_json(current),
        }
    cancelled = await queries.cancel_subscription(subscription_id)
    if cancelled is None:
        return _not_found()
    return {
        "cancelled": True,
        "already_cancelled": False,
        "subscription": schemas.subscription_json(cancelled),
    }


def _charge_preview(subscription: dict, charge_date: date) -> dict:
    return schemas.operation_json({
        "op_date": charge_date,
        "type": "расход",
        "amount": subscription["amount"],
        "category": subscription.get("category") or "Подписки",
        "comment": subscription["title"],
        "account": None,
        "transfer_direction": None,
        "source": "бот-подписка",
        "needs_review": False,
        "subscription_id": subscription["id"],
    })


async def charge(
    subscription_id: object,
    *,
    confirmed: object = None,
    expected_next_charge: object = None,
    idempotency_key: object = None,
    dry_run: bool = False,
    bot=None,
) -> dict:
    arguments = {
        "id": subscription_id,
        "confirmed": confirmed,
        "expected_next_charge": expected_next_charge,
    }
    result = await _idempotent_write(
        "finance_charge_subscription",
        idempotency_key,
        arguments,
        dry_run=dry_run,
        action=lambda: _charge(
            subscription_id,
            {"confirmed": confirmed, "expected_next_charge": expected_next_charge},
            dry_run=dry_run,
        ),
    )
    if (
        result.get("charged") is True
        and result.get("operation_created") is True
        and result.get("replayed") is not True
    ):
        await budget_service.notify_after_new_expense(
            bot, date.fromisoformat(result["operation_date"])
        )
    return result


async def _charge(
    subscription_id: object,
    payload: object,
    *,
    dry_run: bool,
) -> dict:
    try:
        fields = schemas.charge_request(payload)
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if dry_run:
        if not _valid_id(subscription_id):
            return _not_found()
        current = await queries.get_subscription(subscription_id)
        if current is None or current.get("status") != "active":
            return _not_found()
        if fields["expected_next_charge"] != current["next_charge"]:
            return {"error": "conflict"}
        charge_date = current["next_charge"]
        operation_id = None
        operation_created = False
        if fields["confirmed"]:
            operation_id = await queries.find_subscription_charge_operation(
                subscription_id, charge_date
            )
            operation_created = operation_id is None
        new_next_charge = current["next_charge"]
        if current["next_charge"] <= charge_date:
            new_next_charge = next_charge_after(
                current["next_charge"],
                current["period"],
                current.get("billing_day"),
            )
        return {
            "dry_run": True,
            "charged": False,
            "confirmed": fields["confirmed"],
            "before": schemas.subscription_json(current, due=False),
            "after": schemas.subscription_json(
                {**current, "next_charge": new_next_charge}, due=False
            ),
            "operation_id": operation_id,
            "operation_created": operation_created,
            "operation": (
                _charge_preview(current, charge_date)
                if operation_created else None
            ),
        }
    if not _valid_id(subscription_id):
        return _not_found()
    try:
        result = await queries.charge_subscription(
            subscription_id,
            confirmed=fields["confirmed"],
            expected_next_charge=fields["expected_next_charge"],
        )
    except INPUT_ERRORS as exc:
        return _invalid(exc)
    if result is None:
        return _not_found()
    if result.get("stale"):
        return {"error": "conflict"}
    return {
        "charged": True,
        "subscription": schemas.subscription_json(
            result["subscription"], due=False
        ),
        "operation_id": result["operation_id"],
        "operation_created": result["operation_created"],
        "operation_date": (
            result["operation_date"].isoformat()
            if result.get("operation_date") else None
        ),
    }
