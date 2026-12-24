"""Shared MCP tool schemas for the remote endpoint and stdio fallback."""

from __future__ import annotations

READ_TOOLS = [
    {
        "name": "finance_get_week",
        "description": (
            "Read recorded Finance Tracker totals for one Monday-to-Sunday week. "
            "This does not confirm that every real-world transaction was recorded."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "week_start": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional Monday in YYYY-MM-DD format; defaults to the current finance week.",
                }
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_snapshot",
        "description": (
            "Read current dated cash-anchor and debt snapshot. Missing or untracked "
            "values remain null with an explanation."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_operations",
        "description": (
            "Read a page of recorded active operations for a date range of at most "
            "31 days. Use only when weekly aggregates need investigation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "format": "date"},
                "date_to": {"type": "string", "format": "date"},
                "type": {"type": "string", "enum": ["расход", "доход", "перевод"]},
                "category": {"type": "string"},
                "needs_review": {"type": "boolean"},
                "cursor": {"type": "string"},
            },
            "required": ["date_from", "date_to"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_categories",
        "description": (
            "List allowed expense and income categories, including archived "
            "expense categories that still appear in historical records."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_operation",
        "description": (
            "Read one recorded operation by id with its links and credit card "
            "annotations. Deleted operations require include_deleted true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Operation id.",
                },
                "include_deleted": {
                    "type": "boolean",
                    "description": "Return a soft-deleted operation when true; defaults to false.",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
]

_IDEMPOTENCY_KEY_SCHEMA = {
    "type": "string",
    "minLength": 8,
    "maxLength": 100,
    "pattern": "^[A-Za-z0-9._:-]{8,100}$",
    "description": (
        "Required idempotency key: 8-100 characters from A-Za-z0-9._:-. "
        "The same key with the same arguments replays the stored result; "
        "the same key with different arguments returns idempotency_conflict."
    ),
}
_OPERATION_ID_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "description": "Operation id.",
}
_DRY_RUN_SCHEMA = {
    "type": "boolean",
    "description": (
        "When true, validate and preview the result without writing anything "
        "or storing the idempotency key."
    ),
}
_PATCH_PROPERTIES = {
    "amount": {
        "type": "string",
        "description": "Positive money amount as a string, e.g. \"1500.00\".",
    },
    "category": {
        "type": ["string", "null"],
        "description": "Must be an active expense/income category when the final type is not перевод.",
    },
    "op_date": {
        "type": "string",
        "format": "date",
        "description": "Date in YYYY-MM-DD format.",
    },
    "type": {
        "type": "string",
        "enum": ["расход", "доход", "перевод"],
    },
    "comment": {
        "type": ["string", "null"],
        "description": "Free text up to 500 characters.",
    },
    "account": {
        "type": ["string", "null"],
        "description": "Account label up to 100 characters.",
    },
    "note": {
        "type": ["string", "null"],
        "description": "Internal note up to 1000 characters.",
    },
    "transfer_direction": {
        "type": ["string", "null"],
        "enum": ["in", "out", "self", None],
        "description": "Required for transfers, forbidden otherwise.",
    },
}

WRITE_TOOLS = [
    {
        "name": "finance_create_operation",
        "description": (
            "Create a Finance Tracker operation (расход, доход or перевод) with the "
            "same validation as the Telegram Mini App. Requires idempotency_key. If a "
            "likely duplicate is found, nothing is created and possible_duplicate is "
            "returned with duplicate_id and duplicate; retry with allow_duplicate true "
            "to create it anyway. A comment containing #кредитка_ goes through the "
            "credit-card path and moves that card's debt (unknown card returns "
            "card_not_found, invalid card rule returns debt_rule_violation). dry_run "
            "true validates and previews without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "type": {"type": "string", "enum": ["расход", "доход", "перевод"]},
                "amount": {
                    "type": "string",
                    "description": "Positive money amount as a string, e.g. \"1500.00\". Rounded to kopecks.",
                },
                "category": {
                    "type": ["string", "null"],
                    "description": "Required for расход/доход and must be an active category; omitted for перевод.",
                },
                "op_date": {
                    "type": "string",
                    "format": "date",
                    "description": "Date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Up to 500 characters. Containing #кредитка_ moves that credit card's debt.",
                },
                "account": {
                    "type": ["string", "null"],
                    "description": "Account label up to 100 characters.",
                },
                "transfer_direction": {
                    "type": ["string", "null"],
                    "enum": ["in", "out", "self", None],
                    "description": "Required for перевод, forbidden otherwise.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
                "allow_duplicate": {
                    "type": "boolean",
                    "description": "Set true to create even when a likely duplicate exists.",
                },
            },
            "required": ["idempotency_key", "type", "amount"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_operation",
        "description": (
            "Update an active operation by id. Requires idempotency_key and changes "
            "with at least one of amount, category, op_date, type, comment, account, "
            "note, transfer_direction. The final date must not be in the future and "
            "the final expense/income category must be active; an unknown category "
            "or an empty changes object returns invalid_tool_request. If expected is "
            "given, every listed field must match the current value or conflict is "
            "returned without changes. dry_run true validates and previews without "
            "writing anything. Missing or deleted operations return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
                "changes": {
                    "type": "object",
                    "properties": _PATCH_PROPERTIES,
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "expected": {
                    "type": ["object", "null"],
                    "properties": _PATCH_PROPERTIES,
                    "additionalProperties": False,
                    "description": "Optional current values that must match before updating.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "changes"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_confirm_operation",
        "description": (
            "Mark an operation as reviewed (needs_review false) by id. Requires "
            "idempotency_key; repeating the call is safe and replays the stored "
            "result for the same key. Missing or deleted operations return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_delete_operation",
        "description": (
            "Soft-delete an operation by id; it can be restored and is not physically "
            "removed. Requires idempotency_key. You must pass confirm true; without it "
            "nothing is deleted and confirmation_required is returned with a preview "
            "operation and links when any exist. Links warn that related debt or "
            "crypto records may need separate edits. Deleting an already deleted "
            "operation is safe (already_deleted true). Unknown ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true to delete; omitted or false returns confirmation_required preview.",
                },
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_restore_operation",
        "description": (
            "Restore a soft-deleted operation by id. Requires idempotency_key. If the "
            "operation is already active, nothing changes and restored false with "
            "already_active true is returned. Unknown ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": _OPERATION_ID_SCHEMA,
            },
            "required": ["idempotency_key", "id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
]

WRITE_TOOL_NAMES = {tool["name"] for tool in WRITE_TOOLS}
