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
    {
        "name": "finance_list_personal_debts",
        "description": (
            "List personal debts (person-to-person, not credits or credit cards) "
            "with money as strings and dates in YYYY-MM-DD. By default returns "
            "non-archived debts; archived true returns archived debts. status "
            "optionally filters open or closed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "closed"],
                    "description": "Optional debt status filter.",
                },
                "archived": {
                    "type": "boolean",
                    "description": "Return archived personal debts when true; defaults to false.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_personal_debt",
        "description": (
            "Read one personal debt by id including its ledger history in "
            "payments: advances and returns with date, amount, kind, direction "
            "and cash_effect. Archived personal debts remain readable. Unknown "
            "ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Personal debt id.",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_debts",
        "description": (
            "List credits/loans and credit cards with money as strings and dates "
            "in YYYY-MM-DD, including forecast and progress like GET /api/debts. "
            "By default returns non-archived debts; archived true returns archived "
            "debts. status optionally filters active or closed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["active", "closed"],
                    "description": "Optional debt status filter.",
                },
                "archived": {
                    "type": "boolean",
                    "description": "Return archived debts when true; defaults to false.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_debt",
        "description": (
            "Read one credit/loan or credit card by id with forecast and its full "
            "history in history (payments, adjustments and credit card movements). "
            "Archived debts remain readable. Unknown ids return not_found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Debt id.",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_debts_summary",
        "description": (
            "Read credits and credit cards summary: totals, progress and monthly "
            "balance curve like GET /api/debts/summary."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_balance",
        "description": (
            "Read the current cash-on-hand balance calculated from the saved "
            "cash anchor, with amount, anchor_date, anchor_amount and has_anchor "
            "like GET /api/balance. Returns {\"has_anchor\": false} when no "
            "anchor is set. Does not write anything."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_balance_history",
        "description": (
            "Read daily cash-on-hand balance snapshots for a date range like GET "
            "/api/balance/history. date_from and date_to are required YYYY-MM-DD "
            "dates; date_from must not be after date_to and the range must be "
            "shorter than 366 days between the endpoints (at most 366 calendar "
            "days inclusive). Does not write anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {
                    "type": "string",
                    "format": "date",
                    "description": "Range start in YYYY-MM-DD format.",
                },
                "date_to": {
                    "type": "string",
                    "format": "date",
                    "description": "Range end in YYYY-MM-DD format.",
                },
            },
            "required": ["date_from", "date_to"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_budget",
        "description": (
            "Read the weekly budget report like GET /api/budget. week_start is an "
            "optional Monday in YYYY-MM-DD format and defaults to the current "
            "week; non-Monday dates and future weeks are rejected. Reading the "
            "current week may create the current weekly budget snapshot from the "
            "saved template, exactly as GET /api/budget does; no other data is "
            "written."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "week_start": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional Monday in YYYY-MM-DD format; defaults to the current finance week.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_budget_settings",
        "description": (
            "Read the saved weekly budget settings (overall_limit and category "
            "limits) like GET /api/budget/settings. Does not write anything."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_list_subscriptions",
        "description": (
            "List subscriptions like GET /api/subscriptions. status defaults to "
            "active; cancelled returns the archive with no summary. Active "
            "responses include per-item due flags, monthly_cost, yearly_cost, "
            "month_expenses, share_percent and upcoming charges. Does not write "
            "anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["active", "cancelled"],
                    "description": "Optional subscription status filter; defaults to active.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_upcoming",
        "description": (
            "Read upcoming subscription and debt payments for the next 7 days "
            "like GET /api/upcoming, with date_from, date_to, items (kind, id, "
            "name, amount, date) and errors for unavailable sources. Does not "
            "write anything."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_summary",
        "description": (
            "Read the period summary like GET /api/summary: totals, average "
            "daily, review_count, chart days and categories. When a balance "
            "anchor is set the anchor period is used and month is ignored; "
            "otherwise month (YYYY-MM) is used and defaults to the current "
            "month. Does not write anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "month": {
                    "type": "string",
                    "description": "Optional month in YYYY-MM format.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_category_comparison",
        "description": (
            "Compare expense categories for one month against the previous "
            "period like GET /api/analytics/categories, returning current, "
            "previous, change, percent and appeared. month is YYYY-MM and "
            "defaults to the current month. Does not write anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "month": {
                    "type": "string",
                    "description": "Optional month in YYYY-MM format.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_search_operations",
        "description": (
            "Search operations like GET /api/operations with up to 40 items per "
            "page, next_cursor, totals and credit card annotations. All filters "
            "are optional: date_from and date_to allow up to 3660 calendar days "
            "inclusive (no 31-day limit), date is one exact day, type is "
            "расход/доход/перевод, category filters by exact name including "
            "archived categories, category_null filters operations without a "
            "category, q searches comments up to 100 characters, needs_review "
            "and deleted filter by flags, and cursor continues paging. Does not "
            "write anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "format": "date"},
                "date_to": {"type": "string", "format": "date"},
                "date": {"type": "string", "format": "date"},
                "type": {"type": "string", "enum": ["расход", "доход", "перевод"]},
                "category": {"type": "string"},
                "category_null": {"type": "boolean"},
                "q": {"type": "string", "maxLength": 100},
                "needs_review": {"type": "boolean"},
                "deleted": {"type": "boolean"},
                "cursor": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "finance_get_crypto",
        "description": (
            "Read crypto holdings, recent transactions and overview visibility "
            "like GET /api/crypto. Does not write anything."
        ),
        "inputSchema": {"type": "object", "additionalProperties": False},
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

_DEBT_PATCH_PROPERTIES = {
    "creditor": {
        "type": "string",
        "description": "Bank or creditor name, up to 120 characters.",
    },
    "loan_name": {
        "type": ["string", "null"],
        "description": "Optional loan name, up to 160 characters.",
    },
    "contract_ref": {
        "type": ["string", "null"],
        "description": "Optional contract reference, up to 80 characters.",
    },
    "principal": {
        "type": "string",
        "description": "Original principal as a money string; cannot be less than the current balance.",
    },
    "rate": {
        "type": ["string", "null"],
        "description": "Annual interest rate as a string, e.g. \"12.50\", or null.",
    },
    "minimum_payment_percent": {
        "type": ["string", "null"],
        "description": "Credit cards only. Percent of current debt (0.01 to 100), rounded up to whole rubles. Null restores the manual minimum.",
    },
    "min_payment": {
        "type": ["string", "null"],
        "description": "Minimum payment as a money string, or null.",
    },
    "next_payment_amount": {
        "type": ["string", "null"],
        "description": "Next payment amount as a money string, or null.",
    },
    "opened_at": {
        "type": ["string", "null"],
        "format": "date",
        "description": "Open date in YYYY-MM-DD format, or null.",
    },
    "next_payment_date": {
        "type": ["string", "null"],
        "format": "date",
        "description": "Next payment date in YYYY-MM-DD format, or null.",
    },
    "priority": {
        "type": ["integer", "string", "null"],
        "description": "Priority from 1 to 999, or null.",
    },
    "due_date": {
        "type": ["string", "null"],
        "format": "date",
        "description": "Maturity date in YYYY-MM-DD format, or null; must match maturity_date when both are given.",
    },
    "maturity_date": {
        "type": ["string", "null"],
        "format": "date",
        "description": "Maturity date in YYYY-MM-DD format, or null; must match due_date when both are given.",
    },
    "status": {
        "type": "string",
        "enum": ["active", "closed"],
    },
}

_SUBSCRIPTION_PATCH_PROPERTIES = {
    "title": {
        "type": "string",
        "description": "Subscription title, up to 160 characters.",
    },
    "amount": {
        "type": "string",
        "description": "Non-negative money amount as a string, e.g. \"899.00\".",
    },
    "period": {
        "type": "string",
        "enum": ["monthly", "yearly"],
    },
    "next_charge": {
        "type": "string",
        "format": "date",
        "description": "Next charge date in YYYY-MM-DD format.",
    },
    "category": {
        "type": ["string", "null"],
        "description": "Optional category, up to 120 characters.",
    },
    "comment": {
        "type": ["string", "null"],
        "description": "Optional free text up to 500 characters.",
    },
    "status": {
        "type": "string",
        "enum": ["active", "cancelled"],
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
            "credit-card path: purchases increase debt without spending own money; "
            "repayments are expenses that reduce own money and card debt. Unknown card "
            "returns card_not_found; an invalid card rule returns debt_rule_violation. dry_run "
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
            "operation and links when any exist. Linked credit and personal debt "
            "balances are recalculated with the operation; crypto records may need "
            "separate edits. Deleting an already deleted operation is safe "
            "(already_deleted true). Unknown ids return not_found."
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
    {
        "name": "finance_create_personal_debt",
        "description": (
            "Create a personal debt (money owed to you or by you). Requires "
            "idempotency_key. Does not create any operation and does not change "
            "the cash balance. dry_run true validates and previews without "
            "writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "person": {
                    "type": "string",
                    "description": "Person name, up to 120 characters.",
                },
                "direction": {
                    "type": "string",
                    "enum": ["owed_to_me", "i_owe"],
                },
                "principal": {
                    "type": "string",
                    "description": "Positive money amount as a string, e.g. \"1500.00\".",
                },
                "opened_at": {
                    "type": "string",
                    "format": "date",
                    "description": "Date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "due_date": {
                    "type": ["string", "null"],
                    "format": "date",
                    "description": "Optional due date in YYYY-MM-DD format.",
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Free text up to 500 characters.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "person", "direction", "principal"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_personal_debt",
        "description": (
            "Update a personal debt by id. Requires idempotency_key and at least "
            "one change among person, direction, principal, balance, opened_at, "
            "due_date, comment, status. principal cannot be less than balance. If "
            "expected is given, every listed field must match the current value "
            "or conflict is returned without changes. Does not create operations "
            "or change the cash balance. To close a debt that was already repaid "
            "without touching the cash balance, set status to closed (optionally "
            "balance 0.00) or archive it; finance_pay_personal_debt is not needed "
            "for that. dry_run true shows the current state and the state after "
            "the change without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Personal debt id.",
                },
                "changes": {
                    "type": "object",
                    "properties": {
                        "person": {"type": "string"},
                        "direction": {
                            "type": "string",
                            "enum": ["owed_to_me", "i_owe"],
                        },
                        "principal": {"type": "string"},
                        "balance": {"type": "string"},
                        "opened_at": {"type": "string", "format": "date"},
                        "due_date": {"type": ["string", "null"], "format": "date"},
                        "comment": {"type": ["string", "null"]},
                        "status": {
                            "type": "string",
                            "enum": ["open", "closed"],
                        },
                    },
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "expected": {
                    "type": ["object", "null"],
                    "properties": {
                        "person": {"type": "string"},
                        "direction": {
                            "type": "string",
                            "enum": ["owed_to_me", "i_owe"],
                        },
                        "principal": {"type": "string"},
                        "balance": {"type": "string"},
                        "opened_at": {"type": "string", "format": "date"},
                        "due_date": {"type": ["string", "null"], "format": "date"},
                        "comment": {"type": ["string", "null"]},
                        "status": {
                            "type": "string",
                            "enum": ["open", "closed"],
                        },
                    },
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
        "name": "finance_set_personal_debt_archived",
        "description": (
            "Hide or restore a personal debt by setting archived true or false. "
            "Requires idempotency_key. Archiving hides the debt from open lists "
            "and the snapshot without changing its status, balance or payment "
            "history; it creates no operations and does not change the cash "
            "balance. Use archived true to remove a debt that was already repaid "
            "without touching the cash balance. Repeating the current state "
            "returns already_archived or already_active without error. dry_run "
            "true shows the current state and the state after the change without "
            "writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Personal debt id.",
                },
                "archived": {
                    "type": "boolean",
                    "description": "True hides the debt; false restores it.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "archived"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_pay_personal_debt",
        "description": (
            "Record a repayment on a personal debt by id. Requires "
            "idempotency_key. Defaults: date is the effective today, cash_effect "
            "is movement, payment_type is regular. With cash_effect movement a "
            "transfer operation \"Возврат долга: <person>\" is created and the "
            "cash balance changes; with already_in_balance no operation is "
            "created and the cash balance does not change while the debt balance "
            "still decreases. payment_type other than regular returns "
            "invalid_tool_request because early repayment is only for credits. "
            "Paying a closed or archived debt, or more than the remaining "
            "balance, returns debt_rule_violation. Repeating the same key replays "
            "the stored result without a second payment. dry_run true validates "
            "and shows the current state, the state after payment and "
            "operation_created without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Personal debt id.",
                },
                "amount": {
                    "type": "string",
                    "description": "Positive payment amount as a string, e.g. \"500.00\".",
                },
                "date": {
                    "type": "string",
                    "format": "date",
                    "description": "Payment date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "payment_type": {
                    "type": "string",
                    "enum": ["regular", "early"],
                    "description": "Only regular is allowed for personal debts.",
                },
                "cash_effect": {
                    "type": "string",
                    "enum": ["movement", "already_in_balance"],
                    "description": "movement creates a transfer and changes the cash balance; already_in_balance creates no operation.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "amount"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_create_debt",
        "description": (
            "Create a credit/loan (kind loan) or credit card (kind credit_card with "
            "card_tag) with the same validation as the Telegram Mini App. Requires "
            "idempotency_key. Does not create any operation and does not change the "
            "cash balance. A duplicate card tag returns conflict. dry_run true "
            "validates and previews without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "kind": {
                    "type": "string",
                    "enum": ["loan", "credit_card"],
                    "description": "Defaults to loan.",
                },
                "creditor": {
                    "type": "string",
                    "description": "Bank or creditor name, up to 120 characters.",
                },
                "loan_name": {
                    "type": ["string", "null"],
                    "description": "Optional loan name, up to 160 characters.",
                },
                "contract_ref": {
                    "type": ["string", "null"],
                    "description": "Optional contract reference, up to 80 characters.",
                },
                "principal": {
                    "type": "string",
                    "description": "Principal as a money string, e.g. \"100000.00\".",
                },
                "rate": {
                    "type": ["string", "null"],
                    "description": "Annual interest rate as a string, or null.",
                },
                "minimum_payment_percent": _DEBT_PATCH_PROPERTIES["minimum_payment_percent"],
                "min_payment": {
                    "type": ["string", "null"],
                    "description": "Minimum payment as a money string, or null.",
                },
                "next_payment_amount": {
                    "type": ["string", "null"],
                    "description": "Next payment amount as a money string, or null.",
                },
                "opened_at": {
                    "type": ["string", "null"],
                    "format": "date",
                    "description": "Open date in YYYY-MM-DD format, or null.",
                },
                "next_payment_date": {
                    "type": ["string", "null"],
                    "format": "date",
                    "description": "Next payment date in YYYY-MM-DD format, or null.",
                },
                "priority": {
                    "type": ["integer", "string", "null"],
                    "description": "Priority from 1 to 999, or null.",
                },
                "due_date": {
                    "type": ["string", "null"],
                    "format": "date",
                    "description": "Maturity date in YYYY-MM-DD format, or null.",
                },
                "maturity_date": {
                    "type": ["string", "null"],
                    "format": "date",
                    "description": "Maturity date in YYYY-MM-DD format, or null; must match due_date when both are given.",
                },
                "card_tag": {
                    "type": ["string", "null"],
                    "description": "Required for credit_card: tag used in #кредитка_<tag> comments.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "creditor", "principal"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_debt",
        "description": (
            "Update a credit/loan or credit card by id. Requires idempotency_key and "
            "changes with at least one debt_patch field. principal cannot be less than "
            "the current balance; different due_date and maturity_date return "
            "invalid_tool_request. If expected is given, every listed field must match "
            "the current value or conflict is returned without changes. It creates no "
            "operations and does not change the cash balance (balance changes only "
            "through finance_adjust_debt_balance). dry_run true shows the current state "
            "and the state after the change without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Debt id.",
                },
                "changes": {
                    "type": "object",
                    "properties": _DEBT_PATCH_PROPERTIES,
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "expected": {
                    "type": ["object", "null"],
                    "properties": _DEBT_PATCH_PROPERTIES,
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
        "name": "finance_adjust_debt_balance",
        "description": (
            "Reconcile a credit/loan or credit card balance with a bank statement by "
            "id. Requires idempotency_key, balance and reason. Writes one adjustment "
            "entry to the debt history, creates no operations and does not change the "
            "cash balance; a loan balance of 0.00 closes the loan. A loan balance above "
            "its principal returns invalid_tool_request; a credit card balance may "
            "exceed its principal. An archived debt returns debt_rule_violation. "
            "dry_run true shows before, after and difference without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Debt id.",
                },
                "balance": {
                    "type": "string",
                    "description": "New balance as a money string, e.g. \"1500.00\".",
                },
                "date": {
                    "type": "string",
                    "format": "date",
                    "description": "Adjustment date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "reason": {
                    "type": "string",
                    "description": "Required reason, up to 300 characters.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "balance", "reason"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_set_debt_archived",
        "description": (
            "Hide or restore a credit/loan or credit card by setting archived true or "
            "false. Requires idempotency_key. Archiving does not change the balance, "
            "status or history, creates no operations and does not change the cash "
            "balance. Repeating the current state returns already_archived or "
            "already_active without error. dry_run true shows the current state and "
            "the state after the change without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Debt id.",
                },
                "archived": {
                    "type": "boolean",
                    "description": "True hides the debt; false restores it.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "archived"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_pay_debt",
        "description": (
            "Record a loan payment by id. Requires idempotency_key. With "
            "cash_effect movement (the default) an expense operation in category "
            "Финансовые обязательства is created and the cash balance changes; with "
            "already_in_balance no operation is created and the cash balance does "
            "not change while the loan balance still decreases. payment_type early "
            "repays ahead of schedule as in the Mini App and shifts the next "
            "payment date; regular is the default. principal_amount optionally "
            "splits the payment into the principal part and cannot exceed amount or "
            "the remaining balance. Credit cards are paid through a purchase or "
            "repayment operation, so paying a credit card returns "
            "debt_rule_violation. Paying an archived or closed loan, or a "
            "principal_amount above the remaining balance, returns "
            "debt_rule_violation. Repeating the same key replays the stored result "
            "without a second payment or operation. dry_run true validates and "
            "shows the current state, the state after payment and operation_created "
            "without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Debt id.",
                },
                "amount": {
                    "type": "string",
                    "description": "Payment amount as a string, e.g. \"5000.00\".",
                },
                "principal_amount": {
                    "type": ["string", "null"],
                    "description": "Optional principal part of the payment as a string; cannot exceed amount or the remaining balance.",
                },
                "date": {
                    "type": "string",
                    "format": "date",
                    "description": "Payment date in YYYY-MM-DD format; defaults to the effective today.",
                },
                "payment_type": {
                    "type": "string",
                    "enum": ["regular", "early"],
                    "description": "regular is the default; early repays ahead of schedule.",
                },
                "cash_effect": {
                    "type": "string",
                    "enum": ["movement", "already_in_balance"],
                    "description": "movement creates an expense operation and changes the cash balance; already_in_balance creates no operation.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "amount"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_set_balance_anchor",
        "description": (
            "Set the cash balance anchor: the date, amount and moment from which "
            "cash on hand is counted. This changes the reference point for the "
            "current cash balance and moves the balance returned by subsequent "
            "reads; it does not create, edit or delete operations. Requires "
            "idempotency_key and amount as a money string; negative amounts are "
            "allowed. anchor_date in YYYY-MM-DD format defaults to the effective "
            "today and cannot be in the future. Repeating the same key with the "
            "same arguments replays the stored result without moving the anchor "
            "again. dry_run true shows the anchor and computed balance before and "
            "the new anchor with the calculated balance after without writing "
            "anything or storing the key."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "amount": {
                    "type": "string",
                    "description": "Anchor amount as a money string, e.g. \"1000.00\"; a leading minus sign is allowed.",
                },
                "anchor_date": {
                    "type": "string",
                    "format": "date",
                    "description": "Anchor date in YYYY-MM-DD format; defaults to the effective today and cannot be in the future.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "amount"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_budget_settings",
        "description": (
            "Update the weekly budget template and the current week's budget "
            "snapshot. Requires idempotency_key and overall_limit as a money "
            "string. categories is an optional list of {category, limit} objects "
            "with unique categories; a new limit can be set only for an active "
            "expense category or a category already present in the saved settings "
            "(existing archived category limits may be kept or removed). Unknown "
            "or archived categories not in the current settings return "
            "invalid_tool_request. Repeating the same key with the same arguments "
            "replays the stored result without a second write. dry_run true shows "
            "the settings before and after without writing anything or storing the "
            "key. Reading the current budget can create the current week's "
            "snapshot, as GET /api/budget does."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "overall_limit": {
                    "type": "string",
                    "description": "Weekly overall limit as a money string, e.g. \"50000.00\".",
                },
                "categories": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "description": "Expense category name.",
                            },
                            "limit": {
                                "type": ["string", "null"],
                                "description": "Weekly limit as a money string, or null for no limit.",
                            },
                        },
                        "required": ["category"],
                        "additionalProperties": False,
                    },
                    "description": "Optional list of category limits with unique category names.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "overall_limit"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_create_subscription",
        "description": (
            "Create a subscription with the same validation as the Telegram Mini "
            "App. Requires idempotency_key, title, amount as a money string, "
            "period monthly or yearly, and next_charge in YYYY-MM-DD format. "
            "Does not create any operation and does not change the cash balance; "
            "charging is a separate finance_charge_subscription call. dry_run "
            "true validates and previews without writing anything or storing the "
            "key."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "title": {
                    "type": "string",
                    "description": "Subscription title, up to 160 characters.",
                },
                "amount": {
                    "type": "string",
                    "description": "Non-negative money amount as a string, e.g. \"899.00\".",
                },
                "period": {
                    "type": "string",
                    "enum": ["monthly", "yearly"],
                },
                "next_charge": {
                    "type": "string",
                    "format": "date",
                    "description": "Next charge date in YYYY-MM-DD format.",
                },
                "category": {
                    "type": ["string", "null"],
                    "description": "Optional category, up to 120 characters.",
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Optional free text up to 500 characters.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": [
                "idempotency_key", "title", "amount", "period", "next_charge",
            ],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_update_subscription",
        "description": (
            "Update a subscription by id. Requires idempotency_key and changes "
            "with at least one of title, amount, period, next_charge, category, "
            "comment, status. Restoring a cancelled subscription to active shifts "
            "next_charge forward to a future date as in the Mini App. If expected "
            "is given, every listed field must match the current value or "
            "conflict is returned without changes. Does not create operations "
            "and does not change the cash balance. dry_run true shows the "
            "subscription before and after without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Subscription id.",
                },
                "changes": {
                    "type": "object",
                    "properties": _SUBSCRIPTION_PATCH_PROPERTIES,
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "expected": {
                    "type": ["object", "null"],
                    "properties": _SUBSCRIPTION_PATCH_PROPERTIES,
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
        "name": "finance_cancel_subscription",
        "description": (
            "Cancel a subscription by id by moving it to status cancelled; it is "
            "not physically deleted and can be restored with "
            "finance_update_subscription. Requires idempotency_key. Cancelling an "
            "already cancelled subscription succeeds with already_cancelled true; "
            "unknown ids return not_found. Does not create operations and does "
            "not change the cash balance. dry_run true shows before and after "
            "without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Subscription id.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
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
        "name": "finance_charge_subscription",
        "description": (
            "Confirm or skip the scheduled charge by subscription id and its "
            "expected_next_charge date. Requires idempotency_key, confirmed "
            "(boolean), and expected_next_charge in YYYY-MM-DD format. With "
            "confirmed true an expense is created in the subscription category "
            "and the cash balance changes, unless "
            "such an expense for that subscription and date already exists; the "
            "next_charge date shifts forward in both cases. With confirmed false "
            "no expense is created and the next_charge date shifts forward. The "
            "same idempotency_key with the same arguments replays the stored "
            "result without a second charge or date shift. dry_run true shows "
            "before, after and the expense preview without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Subscription id.",
                },
                "confirmed": {
                    "type": "boolean",
                    "description": "Required. True records the charge expense; false skips it without an expense.",
                },
                "expected_next_charge": {
                    "type": "string",
                    "format": "date",
                    "description": "The next_charge date shown when the user chose to confirm or skip.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "id", "confirmed", "expected_next_charge"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_create_crypto_transaction",
        "description": (
            "Create a crypto transaction and move money. Requires "
            "idempotency_key, asset (Latin ticker), quantity_delta and "
            "rub_amount as signed decimal strings; also op_date, comment and "
            "dry_run. Positive quantity_delta buys the asset and creates a "
            "ruble transfer out, negative sells and creates a transfer in; the "
            "asset holding changes and the cash balance is affected through the "
            "transfer operation. Selling more than the current holding is "
            "rejected. The same idempotency_key with the same arguments replays "
            "the stored result without a second transfer or holding change. "
            "dry_run validates and shows the transaction, transfer preview and "
            "projected holding without writing anything or storing the key."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "asset": {
                    "type": "string",
                    "description": "Crypto ticker in Latin letters and digits, e.g. BTC.",
                },
                "quantity_delta": {
                    "type": "string",
                    "description": "Non-zero signed decimal quantity as a string, e.g. \"0.001\".",
                },
                "rub_amount": {
                    "type": "string",
                    "description": "Positive ruble amount as a string, e.g. \"5000.00\".",
                },
                "op_date": {
                    "type": "string",
                    "format": "date",
                    "description": "Date in YYYY-MM-DD format; defaults to today.",
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Optional comment up to 500 characters.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": [
                "idempotency_key", "asset", "quantity_delta", "rub_amount",
            ],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_set_crypto_holding",
        "description": (
            "Set the quantity of a crypto asset holding by asset ticker. "
            "Requires idempotency_key, asset and quantity as a non-negative "
            "decimal string; zero is allowed. A missing asset is created as in "
            "the Mini App. Does not create operations and does not change the "
            "cash balance. dry_run shows the holding before and after without "
            "writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "asset": {
                    "type": "string",
                    "description": "Crypto ticker in Latin letters and digits, e.g. BTC.",
                },
                "quantity": {
                    "type": "string",
                    "description": "Non-negative decimal quantity as a string.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "asset", "quantity"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "finance_delete_crypto_transaction",
        "description": (
            "Delete a crypto transaction by id. Requires idempotency_key and id; "
            "confirm must be true to delete. Without confirm true nothing is "
            "deleted and confirmation_required is returned with the transaction "
            "and holding preview. With confirm true the asset balance is rolled "
            "back and the linked ruble transfer operation is soft-deleted as in "
            "the Mini App; repeating with a new key returns not_found. dry_run "
            "true previews the rollback without writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Crypto transaction id.",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true to delete the transaction.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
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
        "name": "finance_set_crypto_overview_visibility",
        "description": (
            "Show or hide the crypto overview block. Requires idempotency_key "
            "and visible (boolean). Does not create operations and does not "
            "change balances. dry_run shows the setting before and after without "
            "writing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": _IDEMPOTENCY_KEY_SCHEMA,
                "visible": {
                    "type": "boolean",
                    "description": "True to show the crypto overview, false to hide it.",
                },
                "dry_run": _DRY_RUN_SCHEMA,
            },
            "required": ["idempotency_key", "visible"],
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
