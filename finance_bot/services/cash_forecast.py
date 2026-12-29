"""Cash forecast inputs and reserve transfers."""

from datetime import date, timedelta
from decimal import Decimal

from finance_bot.api import schemas
from finance_bot.core.subscriptions import next_charge_after
from finance_bot.database import queries
from finance_bot.database.connection import get_pool
from finance_bot.database.queries._common import from_cents, to_cents
from finance_bot.services import balance as balance_service, budget as budget_service


async def get_forecast(today: date) -> dict:
    pool = get_pool()
    async with pool.transaction():
        reserve = await pool.fetchrow(
            "SELECT amount, included_in_balance, as_of_date FROM cash_reserve WHERE id = 1"
        )
        transfers = await pool.fetch(
            "SELECT op_date, direction, amount, id FROM cash_reserve_transfers ORDER BY op_date, id"
        )
        balance = await balance_service.get_snapshot()
        horizon = today + timedelta(days=90)
        series = await pool.fetch(
            """
            SELECT p.id, p.expected_date, p.amount, p.title, p.kind,
                   MAX(c.expected_date) AS last_date
            FROM cash_forecast_income p
            LEFT JOIN cash_forecast_income c ON c.series_id = p.id
            WHERE p.monthly = 1 AND p.series_id IS NULL
            GROUP BY p.id
            """
        )
        for plan in series:
            anchor = date.fromisoformat(plan["expected_date"])
            last = date.fromisoformat(plan["last_date"]) if plan["last_date"] else anchor
            while (last := next_charge_after(last, "monthly", anchor.day)) <= horizon:
                await pool.execute(
                    "INSERT INTO cash_forecast_income "
                    "(expected_date, amount, title, monthly, series_id, kind) "
                    "VALUES (?, ?, ?, 1, ?, ?) "
                    "ON CONFLICT(series_id, expected_date) DO NOTHING",
                    last.isoformat(), plan["amount"], plan["title"], plan["id"], plan["kind"],
                )
        incomes = await pool.fetch(
            """
            SELECT p.id, p.expected_date, p.amount, p.title, p.monthly, o.id AS operation_id
            FROM cash_forecast_income p
            LEFT JOIN operations o ON o.id = p.operation_id AND o.deleted_at IS NULL
                AND o.type = 'доход' AND o.amount = p.amount
            WHERE p.kind = 'income'
              AND p.expected_date <= ? AND (p.expected_date >= ? OR o.id IS NULL)
            ORDER BY p.expected_date, p.id
            """, horizon.isoformat(), today.isoformat(),
        )
    budget = await queries.get_weekly_budget_template()
    amount = None
    reserve_amount = from_cents(reserve["amount"]) if reserve else None
    daily_transfers = {}
    for transfer in transfers:
        day = date.fromisoformat(transfer["op_date"])
        delta = from_cents(transfer["amount"]) * (1 if transfer["direction"] == "in" else -1)
        daily_transfers[day] = daily_transfers.get(day, Decimal(0)) + delta
    start = date.fromisoformat(reserve["as_of_date"]) if reserve else None
    initial_external = Decimal(0)
    if reserve and not reserve["included_in_balance"]:
        initial_external = reserve_amount - sum(daily_transfers.values())
    if balance is not None:
        amount = balance["amount"] + initial_external - (reserve_amount or Decimal(0))
    daily = (
        (budget["overall_limit"] / Decimal(7)).quantize(Decimal("0.01"))
        if budget and budget["overall_limit"] is not None else None
    )
    expenses_today = Decimal("0.00")
    if daily is not None:
        report = await budget_service.get_budget(today=today)
        current_day = next((row for row in report.get("daily", [])
                            if row["date"] == today), None)
        prior_day = next((row for row in report.get("daily", [])
                          if row["date"] == today - timedelta(days=1)), None)
        if current_day is not None:
            expenses_today = current_day["spent"] - (prior_day["spent"] if prior_day else Decimal("0.00"))
    obligations = await _obligations(today)
    history_start = today - timedelta(days=90)
    snapshots = await queries.list_balance_snapshots(history_start, today - timedelta(days=1))
    snapshot_map = {row["snapshot_date"]: row["amount"] for row in snapshots}
    reserve_history = []
    value = reserve_amount
    for offset in range(1, 91):
        day = today - timedelta(days=offset)
        free = snapshot_map.get(day)
        if start is not None and day >= start:
            value -= daily_transfers.get(day + timedelta(days=1), Decimal(0))
            if free is not None:
                free += initial_external - value
        elif start is not None:
            value = free = None
        reserve_history.append({
            "date": day.isoformat(),
            "free": schemas.money_string(free) if free is not None else None,
            "reserve": schemas.money_string(value) if value is not None else None,
        })
    reserve_history.reverse()
    points = []
    ordinary = saving = amount if daily is not None else None
    for offset in range(91):
        day = today + timedelta(days=offset)
        if offset:
            if ordinary is not None and daily is not None:
                ordinary -= daily
            if saving is not None and daily is not None:
                saving -= daily * Decimal("0.8")
        elif daily is not None:
            if ordinary is not None:
                ordinary -= max(Decimal("0.00"), daily - expenses_today)
            if saving is not None:
                saving -= max(Decimal("0.00"), daily * Decimal("0.8") - expenses_today)
        received = sum(
            (from_cents(row["amount"]) for row in incomes
             if row["expected_date"] == day.isoformat() and row["operation_id"] is None),
            Decimal("0.00"),
        )
        if ordinary is not None:
            ordinary += received
        if saving is not None:
            saving += received
        obligation_total = sum(
            (item["amount"] for item in obligations if item["date"] == day.isoformat()),
            Decimal("0.00"),
        )
        if ordinary is not None:
            ordinary -= obligation_total
        if saving is not None:
            saving -= obligation_total
        points.append({
            "date": day.isoformat(),
            "ordinary": schemas.money_string(ordinary) if ordinary is not None else None,
            "saving": schemas.money_string(saving) if saving is not None else None,
        })
    return {
        "today": today.isoformat(),
        "history_days": 90,
        "forecast_days": 90,
        "free_balance": schemas.money_string(amount) if amount is not None else None,
        "reserve": schemas.money_string(reserve_amount) if reserve_amount is not None else None,
        "reserve_included_in_balance": bool(reserve and reserve["included_in_balance"]),
        "daily_norm": schemas.money_string(daily) if daily is not None else None,
        "points": points,
        "history": reserve_history,
        "obligations": [
            {**item, "amount": schemas.money_string(item["amount"])}
            for item in obligations
        ],
        "transfers": [
            {"id": row["id"], "date": row["op_date"], "direction": row["direction"],
             "amount": schemas.money_string(from_cents(row["amount"]))}
            for row in transfers
        ],
        "incomes": [
            {"id": row["id"], "date": row["expected_date"],
             "amount": schemas.money_string(from_cents(row["amount"])),
             "title": row["title"], "monthly": bool(row["monthly"]), "operation_id": row["operation_id"]}
            for row in incomes
        ],
    }


async def save_reserve(amount: Decimal, included_in_balance: bool, today: date) -> dict:
    row = await get_pool().fetchrow(
        "INSERT INTO cash_reserve (id, amount, included_in_balance, as_of_date) "
        "VALUES (1, ?, ?, ?) ON CONFLICT (id) DO NOTHING RETURNING id",
        to_cents(amount), int(included_in_balance), today.isoformat(),
    )
    if row is None:
        raise ValueError("Резерв уже настроен. Меняй его переводами.")
    return {"amount": schemas.money_string(amount), "included_in_balance": included_in_balance}


async def transfer_reserve(
    direction: str, amount: Decimal, key: str, today: date, *, expected: Decimal | None = None
) -> dict:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            previous = await conn.fetchrow(
                "SELECT direction, amount, operation_id FROM cash_reserve_transfers WHERE idempotency_key = ?", key
            )
            if previous:
                if previous["direction"] != direction or previous["amount"] != to_cents(amount):
                    raise ValueError("Ключ идемпотентности уже использован с другими данными")
                return {"replayed": True, "direction": previous["direction"],
                        "amount": schemas.money_string(from_cents(previous["amount"])),
                        "operation_id": previous["operation_id"]}
            reserve = await conn.fetchrow("SELECT amount FROM cash_reserve WHERE id = 1")
            if reserve is None:
                raise ValueError("Сначала укажи начальный остаток резерва")
            if expected is not None and reserve["amount"] != to_cents(expected):
                raise ValueError("Остаток изменился. Обнови прогноз и проверь сумму.")
            delta = to_cents(amount) * (1 if direction == "in" else -1)
            next_amount = reserve["amount"] + delta
            if next_amount < 0:
                raise ValueError("В резерве недостаточно денег для вывода")
            await conn.execute("UPDATE cash_reserve SET amount = ?, updated_at = "
                               "strftime('%Y-%m-%dT%H:%M:%S+00:00','now') WHERE id = 1", next_amount)
            operation = await conn.fetchrow(
                "INSERT INTO operations (op_date, type, amount, comment, "
                "transfer_direction, source, needs_review) "
                "VALUES (?, 'перевод', ?, ?, 'self', 'cash_reserve_transfer', 0) "
                "RETURNING id",
                today.isoformat(), to_cents(amount),
                "Пополнение резерва" if direction == "in" else "Вывод из резерва",
            )
            await conn.execute(
                "INSERT INTO cash_reserve_transfers "
                "(idempotency_key, op_date, direction, amount, operation_id) "
                "VALUES (?, ?, ?, ?, ?)",
                key, today.isoformat(), direction, to_cents(amount), operation["id"],
            )
    return {"replayed": False, "direction": direction, "amount": schemas.money_string(amount),
            "operation_id": operation["id"]}


async def _add_expected_plan(
    kind: str, amount: Decimal, expected_date: date, title: str,
    key: str | None = None, *, monthly: bool = False,
) -> dict:
    row = await get_pool().fetchrow(
        """
        INSERT INTO cash_forecast_income
          (expected_date, amount, title, idempotency_key, monthly, kind)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(idempotency_key) DO UPDATE SET title=excluded.title
        WHERE expected_date=excluded.expected_date AND amount=excluded.amount
          AND title=excluded.title AND monthly=excluded.monthly AND kind=excluded.kind
        RETURNING id, expected_date, amount, title, operation_id
        """,
        expected_date.isoformat(), to_cents(amount), title, key, monthly, kind,
    )
    if row is None:
        raise ValueError(
            "Этот запрос уже использован для другого поступления"
            if kind == "income"
            else "Этот запрос уже использован для другого ожидаемого расхода"
        )
    return {"id": row["id"], "date": row["expected_date"],
            "amount": schemas.money_string(from_cents(row["amount"])),
            "title": row["title"], "monthly": monthly, "operation_id": row["operation_id"]}


async def add_expected_income(
    amount: Decimal, expected_date: date, title: str, key: str | None = None, *, monthly: bool = False
) -> dict:
    return await _add_expected_plan(
        "income", amount, expected_date, title, key, monthly=monthly
    )


async def add_expected_expense(
    amount: Decimal, expected_date: date, title: str, key: str | None = None, *, monthly: bool = False
) -> dict:
    return await _add_expected_plan(
        "expected_expense", amount, expected_date, title, key, monthly=monthly
    )


async def link_expected_income(income_id: int, operation_id: int) -> bool:
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            plan = await conn.fetchrow(
                "SELECT kind FROM cash_forecast_income WHERE id = ?", income_id
            )
            if plan is not None and plan["kind"] != "income":
                raise ValueError("Нельзя связать ожидаемый расход с операцией дохода")
            operation = await queries.get_operation(operation_id)
            if operation is None or operation["type"] != "доход":
                raise ValueError("Можно связать только с существующей операцией дохода")
            linked = await conn.fetchrow(
                "SELECT id FROM cash_forecast_income WHERE operation_id = ? AND id != ?",
                operation_id, income_id,
            )
            if linked is not None:
                raise ValueError("Операция уже связана с другим планом")
            changed = await conn.fetchrow(
                "UPDATE cash_forecast_income SET operation_id = ? "
                "WHERE id = ? AND kind = 'income' AND NOT EXISTS (SELECT 1 FROM operations o "
                "WHERE o.id = cash_forecast_income.operation_id AND o.deleted_at IS NULL "
                "AND o.type = 'доход' AND o.amount = cash_forecast_income.amount) RETURNING id",
                operation_id, income_id,
            )
            if changed is None:
                current = await conn.fetchrow(
                    "SELECT operation_id FROM cash_forecast_income WHERE id = ?", income_id
                )
                if current is None:
                    raise ValueError("План поступления не найден")
                if current["operation_id"] != operation_id:
                    raise ValueError("План уже связан с другой операцией")
            expected = await conn.fetchrow(
                "SELECT amount FROM cash_forecast_income WHERE id = ?", income_id
            )
            if expected is None or expected["amount"] != to_cents(operation["amount"]):
                raise ValueError("Сумма фактической операции должна совпадать с планом")
    return True


async def _obligations(today: date) -> list[dict]:
    end = today + timedelta(days=90)
    result = []
    for item in await queries.list_subscriptions("active"):
        if not item.get("next_charge"):
            continue
        due = item["next_charge"]
        billing_day = item.get("billing_day") or due.day
        while due <= end:
            if due >= today:
                result.append({"date": due.isoformat(), "amount": item["amount"],
                               "title": item["title"], "kind": "subscription"})
            due = next_charge_after(due, item["period"], billing_day)
    for item in await queries.list_debts("active"):
        due = item.get("next_payment_date")
        amount = item.get("next_payment_amount") or item.get("min_payment")
        if due and amount is not None:
            payment_day = item.get("payment_day") or due.day
            if due < today:
                due = today
            while due <= end:
                result.append({"date": due.isoformat(), "amount": amount,
                               "title": item["creditor"], "kind": "debt"})
                due = next_charge_after(due, "monthly", payment_day)
    for item in await queries.list_personal_debts("open"):
        due = item.get("due_date")
        if item["direction"] == "i_owe" and due and today <= due <= end:
            result.append({"date": due.isoformat(), "amount": item["balance"],
                           "title": item["person"], "kind": "personal_debt"})
    expected_expenses = await get_pool().fetch(
        "SELECT expected_date, amount, title FROM cash_forecast_income "
        "WHERE kind = 'expected_expense' AND expected_date BETWEEN ? AND ? "
        "ORDER BY expected_date, id",
        today.isoformat(), end.isoformat(),
    )
    for item in expected_expenses:
        result.append({"date": item["expected_date"],
                       "amount": from_cents(item["amount"]),
                       "title": item["title"], "kind": "expected_expense"})
    return sorted(result, key=lambda item: item["date"])
