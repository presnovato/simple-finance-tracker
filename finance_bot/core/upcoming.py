"""Shared scheduled-payment windows for the API and Sunday report."""

from datetime import date, timedelta

UPCOMING_WINDOW_DAYS = 7
CONTEXT_WINDOW_DAYS = 30


def upcoming_window(today: date) -> tuple[date, date]:
    """Closed seven-day window [today, today + 6]."""
    return today, today + timedelta(days=UPCOMING_WINDOW_DAYS - 1)


def scheduled_payments(
    start: date | None,
    end: date,
    subscriptions: list[dict],
    debts: list[dict],
    personal_debts: list[dict] | None = None,
) -> list[dict]:
    """Return one scheduled row per source, ID and date in the closed window."""
    items: list[dict] = []

    def add(kind: str, row_id: int, name: str, amount, due: date | None) -> None:
        if due is not None and (start is None or start <= due) and due <= end:
            items.append({
                "kind": kind, "id": row_id, "name": name,
                "amount": amount, "date": due,
            })

    for subscription in subscriptions:
        if subscription.get("status") == "active":
            add(
                "subscription", subscription["id"], subscription["title"],
                subscription.get("amount"), subscription.get("next_charge"),
            )

    for debt in debts:
        if debt.get("archived") or debt.get("status") not in (None, "active"):
            continue
        add(
            "debt", debt["id"],
            debt.get("loan_name") or debt.get("creditor") or f"Долг #{debt['id']}",
            debt.get("next_payment_amount"), debt.get("next_payment_date"),
        )

    for debt in personal_debts or []:
        if debt.get("archived") or debt.get("status") != "open" \
                or debt.get("direction") != "i_owe":
            continue
        add("personal_debt", debt["id"], debt["person"], None, debt.get("due_date"))

    unique = {(item["kind"], item["id"], item["date"]): item for item in items}
    return sorted(unique.values(), key=lambda item: (item["date"], item["name"].casefold()))


def upcoming_payments(
    today: date,
    subscriptions: list[dict],
    debts: list[dict],
    personal_debts: list[dict] | None = None,
) -> list[dict]:
    """Return the seven-day window used by the legacy API and Sunday report."""
    _, end = upcoming_window(today)
    return scheduled_payments(today, end, subscriptions, debts, personal_debts)


def payment_context(
    today: date,
    subscriptions: list[dict],
    debts: list[dict],
    personal_debts: list[dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return overdue items and a separate inclusive 30-day future window."""
    context = scheduled_payments(
        None, today + timedelta(days=CONTEXT_WINDOW_DAYS),
        subscriptions, debts, personal_debts,
    )
    return (
        [item for item in context if item["date"] < today],
        [item for item in context if today <= item["date"] <= today + timedelta(days=CONTEXT_WINDOW_DAYS)],
    )
