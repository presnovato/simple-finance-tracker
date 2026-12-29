"""Миграции схемы SQLite.

Выделено из ``connection.py`` при разбиении oversized-модуля; код перенесён
без изменений.
"""

import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from .schema import SCHEDULE_TRIGGER

logger = logging.getLogger(__name__)


async def _ensure_column(
    conn: aiosqlite.Connection, table: str, column: str, ddl: str
) -> None:
    cursor = await conn.execute(f"PRAGMA table_info({table})")
    try:
        names = {row[1] for row in await cursor.fetchall()}
    finally:
        await cursor.close()
    if column not in names:
        await conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


_LEGACY_COLUMNS = (
    ("operations", "transfer_direction", "transfer_direction TEXT"),
    (
        "operations",
        "subscription_id",
        "subscription_id INTEGER REFERENCES subscriptions(id)",
    ),
    ("debts", "archived", "archived INTEGER NOT NULL DEFAULT 0"),
    ("debts", "loan_name", "loan_name TEXT"),
    ("debts", "contract_ref", "contract_ref TEXT"),
    ("debts", "opened_at", "opened_at TEXT"),
    ("debts", "next_payment_amount", "next_payment_amount INTEGER"),
    ("debts", "next_payment_date", "next_payment_date TEXT"),
    ("debts", "payment_day", "payment_day INTEGER"),
    (
        "debt_payments",
        "idempotency_key",
        "idempotency_key TEXT",
    ),
    (
        "debt_payments",
        "payment_type",
        "payment_type TEXT NOT NULL DEFAULT 'regular'",
    ),
    ("debt_payments", "reason", "reason TEXT"),
    ("personal_debts", "archived", "archived INTEGER NOT NULL DEFAULT 0"),
    (
        "personal_debt_payments",
        "idempotency_key",
        "idempotency_key TEXT",
    ),
)

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_operations_op_date "
    "ON operations (op_date)",
    "CREATE INDEX IF NOT EXISTS idx_operations_category "
    "ON operations (category)",
    "CREATE INDEX IF NOT EXISTS idx_operations_tg_msg "
    "ON operations (tg_message_id)",
    "CREATE INDEX IF NOT EXISTS idx_operations_active_date "
    "ON operations (op_date DESC, id DESC) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_debt_payments_debt_id "
    "ON debt_payments (debt_id)",
    "CREATE INDEX IF NOT EXISTS idx_personal_debts_status "
    "ON personal_debts (status)",
    "CREATE INDEX IF NOT EXISTS idx_personal_debt_payments_debt_id "
    "ON personal_debt_payments (personal_debt_id)",
    "CREATE INDEX IF NOT EXISTS idx_subscriptions_status_next_charge "
    "ON subscriptions (status, next_charge)",
    "CREATE INDEX IF NOT EXISTS idx_operations_subscription_id "
    "ON operations (subscription_id)",
    "CREATE INDEX IF NOT EXISTS idx_debts_archived ON debts (archived)",
    "CREATE INDEX IF NOT EXISTS idx_personal_debts_archived "
    "ON personal_debts (archived)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_debt_payments_idempotency "
    "ON debt_payments (idempotency_key) WHERE idempotency_key IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS "
    "idx_personal_debt_payments_idempotency "
    "ON personal_debt_payments (idempotency_key) "
    "WHERE idempotency_key IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_weekly_budget_week_categories "
    "ON weekly_budget_week_categories (week_start)",
    "CREATE INDEX IF NOT EXISTS idx_weekly_budget_weeks_start "
    "ON weekly_budget_weeks (week_start)",
)


async def _migrate_legacy_columns(conn: aiosqlite.Connection) -> None:
    for table, column, ddl in _LEGACY_COLUMNS:
        await _ensure_column(conn, table, column, ddl)


async def _migrate_indexes(conn: aiosqlite.Connection) -> None:
    for statement in _INDEXES:
        await conn.execute(statement)


async def _migrate_pending_captures(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_captures (
          id            INTEGER PRIMARY KEY AUTOINCREMENT,
          tg_message_id INTEGER NOT NULL UNIQUE,
          source        TEXT NOT NULL,
          context       TEXT,
          draft_json    TEXT NOT NULL,
          created_at    TEXT NOT NULL
                      DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )


async def _migrate_manual_capture_sessions(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS manual_capture_sessions (
          tg_user_id INTEGER PRIMARY KEY,
          step       TEXT NOT NULL,
          draft_json TEXT NOT NULL,
          updated_at TEXT NOT NULL
                     DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )


async def _migrate_payment_cash_effect(conn: aiosqlite.Connection) -> None:
    for table in ("debt_payments", "personal_debt_payments"):
        await _ensure_column(
            conn,
            table,
            "cash_effect",
            "cash_effect TEXT NOT NULL DEFAULT 'movement'",
        )


async def _migrate_debt_payment_principal_amount(
    conn: aiosqlite.Connection,
) -> None:
    await _ensure_column(
        conn,
        "debt_payments",
        "principal_amount",
        "principal_amount INTEGER",
    )


async def _migrate_weekly_budget(conn: aiosqlite.Connection) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS weekly_budget_template (
          id            INTEGER PRIMARY KEY CHECK (id = 1),
          overall_limit INTEGER CHECK (overall_limit IS NULL OR overall_limit > 0),
          updated_at    TEXT NOT NULL
                        DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS weekly_budget_template_categories (
          category      TEXT PRIMARY KEY,
          weekly_limit  INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS weekly_budget_weeks (
          week_start    TEXT PRIMARY KEY,
          week_end      TEXT NOT NULL,
          overall_limit INTEGER CHECK (overall_limit IS NULL OR overall_limit > 0),
          created_at    TEXT NOT NULL
                        DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS weekly_budget_week_categories (
          week_start    TEXT NOT NULL REFERENCES weekly_budget_weeks(week_start)
                        ON DELETE CASCADE,
          category      TEXT NOT NULL,
          weekly_limit  INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0),
          PRIMARY KEY (week_start, category)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS weekly_budget_notifications (
          week_start TEXT NOT NULL REFERENCES weekly_budget_weeks(week_start)
                     ON DELETE CASCADE,
          kind       TEXT NOT NULL CHECK (
                       kind IN ('threshold_80', 'threshold_100', 'saving_1000')
                     ),
          claimed_at TEXT NOT NULL
                     DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
          PRIMARY KEY (week_start, kind)
        )
        """,
    )
    for statement in statements:
        await conn.execute(statement)
    for statement in _INDEXES[-2:]:
        await conn.execute(statement)


async def _migrate_nullable_weekly_budget_limits(
    conn: aiosqlite.Connection,
) -> None:
    """Разрешает выбранным категориям обходиться без отдельного лимита."""
    await conn.execute(
        "ALTER TABLE weekly_budget_template_categories "
        "RENAME TO weekly_budget_template_categories_legacy"
    )
    await conn.execute(
        """
        CREATE TABLE weekly_budget_template_categories (
          category      TEXT PRIMARY KEY,
          weekly_limit  INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0)
        )
        """
    )
    await conn.execute(
        """
        INSERT INTO weekly_budget_template_categories (category, weekly_limit)
        SELECT category, weekly_limit
        FROM weekly_budget_template_categories_legacy
        """
    )
    await conn.execute("DROP TABLE weekly_budget_template_categories_legacy")

    await conn.execute(
        "ALTER TABLE weekly_budget_week_categories "
        "RENAME TO weekly_budget_week_categories_legacy"
    )
    await conn.execute(
        """
        CREATE TABLE weekly_budget_week_categories (
          week_start    TEXT NOT NULL REFERENCES weekly_budget_weeks(week_start)
                        ON DELETE CASCADE,
          category      TEXT NOT NULL,
          weekly_limit  INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0),
          PRIMARY KEY (week_start, category)
        )
        """
    )
    await conn.execute(
        """
        INSERT INTO weekly_budget_week_categories
          (week_start, category, weekly_limit)
        SELECT week_start, category, weekly_limit
        FROM weekly_budget_week_categories_legacy
        """
    )
    await conn.execute("DROP TABLE weekly_budget_week_categories_legacy")
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_weekly_budget_week_categories "
        "ON weekly_budget_week_categories (week_start)"
    )


async def _migrate_cash_forecast(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cash_reserve (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          amount INTEGER NOT NULL CHECK (amount >= 0),
          included_in_balance INTEGER NOT NULL CHECK (included_in_balance IN (0, 1)),
          as_of_date TEXT NOT NULL,
          updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cash_forecast_income (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          expected_date TEXT NOT NULL,
          idempotency_key TEXT UNIQUE,
          amount INTEGER NOT NULL CHECK (amount > 0),
          title TEXT NOT NULL,
          operation_id INTEGER UNIQUE REFERENCES operations(id),
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cash_forecast_income_date "
        "ON cash_forecast_income (expected_date)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cash_reserve_transfers (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          idempotency_key TEXT NOT NULL UNIQUE,
          op_date TEXT NOT NULL,
          direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
          amount INTEGER NOT NULL CHECK (amount > 0),
          operation_id INTEGER NOT NULL UNIQUE REFERENCES operations(id),
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )


async def _migrate_source_idempotency(conn: aiosqlite.Connection) -> None:
    """Идемпотентность источника: колонки, уникальный индекс и новые таблицы."""
    for column, ddl in (
        ("source_chat_id", "source_chat_id INTEGER"),
        ("source_message_id", "source_message_id INTEGER"),
        ("source_item_index", "source_item_index INTEGER"),
    ):
        await _ensure_column(conn, "operations", column, ddl)
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_operations_source "
        "ON operations (source_chat_id, source_message_id, source_item_index)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS capture_files (
          file_unique_id TEXT PRIMARY KEY,
          first_seen_at  TEXT NOT NULL
                         DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
          operation_ids  TEXT
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_idempotency (
          key           TEXT PRIMARY KEY,
          created_at    TEXT NOT NULL
                        DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
          status        INTEGER,
          response_json TEXT
        )
        """
    )


async def _migrate_balance_snapshots(conn: aiosqlite.Connection) -> None:
    """Таблица дневных снимков «денег на руках» (spec 06)."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS balance_snapshots (
          snapshot_date TEXT PRIMARY KEY,
          amount        INTEGER NOT NULL,
          created_at    TEXT NOT NULL
                        DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )


async def _migrate_subscription_billing_day(conn: aiosqlite.Connection) -> None:
    """Исходный день списания, чтобы дата не съезжала после коротких месяцев."""
    await _ensure_column(
        conn,
        "subscriptions",
        "billing_day",
        "billing_day INTEGER CHECK (billing_day BETWEEN 1 AND 31)",
    )
    await conn.execute(
        """
        UPDATE subscriptions
        SET billing_day = CAST(strftime('%d', next_charge) AS INTEGER)
        WHERE billing_day IS NULL
        """
    )


async def _migrate_credit_cards(conn: aiosqlite.Connection) -> None:
    await _ensure_column(conn, "debts", "kind", "kind TEXT NOT NULL DEFAULT 'loan'")
    await _ensure_column(conn, "debts", "card_tag", "card_tag TEXT")
    await _ensure_column(
        conn, "debt_payments", "voided", "voided INTEGER NOT NULL DEFAULT 0"
    )
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_debts_card_tag "
        "ON debts (card_tag) WHERE card_tag IS NOT NULL"
    )
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS card_movements ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "debt_id INTEGER NOT NULL REFERENCES debts(id), "
        "operation_id INTEGER NOT NULL UNIQUE REFERENCES operations(id), "
        "effect TEXT NOT NULL CHECK (effect IN ('purchase','repayment')), "
        "amount INTEGER NOT NULL CHECK (amount > 0), "
        "voided INTEGER NOT NULL DEFAULT 0)"
    )


async def _migrate_loan_payment_schedule(conn: aiosqlite.Connection) -> None:
    """Состояние расписания для пересчёта после правок связанных платежей."""
    await _ensure_column(conn, "debts", "schedule_base_date", "schedule_base_date TEXT")
    await _ensure_column(
        conn, "debts", "schedule_base_payment_id",
        "schedule_base_payment_id INTEGER",
    )
    await _ensure_column(
        conn, "debts", "schedule_manual",
        "schedule_manual INTEGER NOT NULL DEFAULT 0",
    )
    await _ensure_column(
        conn, "debts", "schedule_token",
        "schedule_token INTEGER NOT NULL DEFAULT 0",
    )
    await conn.execute(SCHEDULE_TRIGGER)


async def _migrate_card_repayment_expenses(conn: aiosqlite.Connection) -> None:
    """Reclassify linked repayments without changing their amount or card link."""
    await conn.execute(
        """
        UPDATE operations
        SET type = 'расход',
            category = coalesce(category, 'Финансовые обязательства'),
            transfer_direction = NULL
        WHERE id IN (
          SELECT operation_id FROM card_movements
          WHERE effect = 'repayment'
        )
        """
    )


async def _migrate_credit_card_minimums(conn: aiosqlite.Connection) -> None:
    await _ensure_column(
        conn, "debts", "minimum_payment_percent", "minimum_payment_percent INTEGER"
    )


async def _migrate_credit_card_limits(conn: aiosqlite.Connection) -> None:
    """Необязательный лимит кредитной карты в копейках."""
    await _ensure_column(
        conn,
        "debts",
        "credit_limit",
        "credit_limit INTEGER CHECK (credit_limit IS NULL OR credit_limit > 0)",
    )


async def _migrate_personal_debt_ledger(conn: aiosqlite.Connection) -> None:
    """Журнал личного долга: выдачи и возвраты с направлением и отменой."""
    await _ensure_column(
        conn,
        "personal_debt_payments",
        "kind",
        "kind TEXT NOT NULL DEFAULT 'payment' "
        "CHECK (kind IN ('advance','payment'))",
    )
    await _ensure_column(
        conn,
        "personal_debt_payments",
        "direction",
        "direction TEXT NOT NULL DEFAULT 'in' CHECK (direction IN ('in','out'))",
    )
    await _ensure_column(
        conn,
        "personal_debt_payments",
        "voided",
        "voided INTEGER NOT NULL DEFAULT 0",
    )
    await conn.execute(
        """
        UPDATE personal_debt_payments
        SET direction = CASE
          WHEN EXISTS (
            SELECT 1 FROM personal_debts d
            WHERE d.id = personal_debt_payments.personal_debt_id
              AND d.direction = 'owed_to_me'
          ) THEN 'in'
          ELSE 'out'
        END
        WHERE kind = 'payment'
        """
    )
    await conn.execute(
        """
        INSERT INTO personal_debt_payments (
          personal_debt_id, operation_id, pay_date, amount, cash_effect,
          idempotency_key, kind, direction, voided
        )
        SELECT d.id,
               CASE
                 WHEN d.operation_id IS NOT NULL AND NOT EXISTS (
                   SELECT 1 FROM personal_debt_payments p2
                   WHERE p2.operation_id = d.operation_id
                 ) THEN d.operation_id
                 ELSE NULL
               END,
               d.opened_at,
               d.principal,
               CASE
                 WHEN d.operation_id IS NOT NULL AND NOT EXISTS (
                   SELECT 1 FROM personal_debt_payments p2
                   WHERE p2.operation_id = d.operation_id
                 ) THEN 'movement'
                 ELSE 'already_in_balance'
               END,
               NULL,
               'advance',
               CASE WHEN d.direction = 'owed_to_me' THEN 'out' ELSE 'in' END,
               0
        FROM personal_debts d
        WHERE d.principal > 0
          AND NOT EXISTS (
            SELECT 1 FROM personal_debt_payments p
            WHERE p.personal_debt_id = d.id AND p.kind = 'advance'
          )
        """
    )
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "idx_personal_debt_payments_operation "
        "ON personal_debt_payments (operation_id) "
        "WHERE operation_id IS NOT NULL"
    )


async def _migrate_remove_crypto(conn: aiosqlite.Connection) -> None:
    """Remove crypto data and explicitly linked ruble operations."""
    holdings = await conn.execute_fetchall("PRAGMA table_info(crypto_holdings)")
    trades = await conn.execute_fetchall("PRAGMA table_info(crypto_transactions)")
    if holdings and {row[1] for row in holdings} != {"id", "asset", "quantity", "updated_at"}:
        raise RuntimeError("Unexpected crypto_holdings schema")
    if trades:
        if {row[1] for row in trades} != {
            "id", "asset", "quantity_delta", "rub_amount", "op_date", "operation_id", "comment",
        }:
            raise RuntimeError("Unexpected crypto_transactions schema")
        async with conn.execute(
            "SELECT quantity_delta FROM crypto_transactions WHERE operation_id IS NOT NULL"
        ) as cursor:
            async for (delta,) in cursor:
                if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", delta) or not delta.strip("-0."):
                    raise RuntimeError("Ambiguous crypto operation link: invalid quantity")
        invalid = await conn.execute_fetchall("""
            SELECT t.operation_id FROM crypto_transactions t
            LEFT JOIN operations o ON o.id = t.operation_id
            WHERE t.operation_id IS NOT NULL AND (
                o.source IS NOT 'tma-крипта' OR o.type != 'перевод'
                OR o.amount != t.rub_amount OR o.op_date != t.op_date
                OR o.transfer_direction IS NOT CASE
                    WHEN t.quantity_delta LIKE '-%' THEN 'in' ELSE 'out' END
            )
            UNION ALL
            SELECT operation_id FROM crypto_transactions WHERE operation_id IS NOT NULL
            GROUP BY operation_id HAVING COUNT(*) > 1
            UNION ALL
            SELECT id FROM operations WHERE source = 'tma-крипта' AND deleted_at IS NULL
              AND id NOT IN (SELECT operation_id FROM crypto_transactions WHERE operation_id IS NOT NULL)
            LIMIT 1
        """)
        if invalid:
            raise RuntimeError(f"Ambiguous crypto operation link: {invalid[0][0]}")
    elif await conn.execute_fetchall("SELECT 1 FROM operations WHERE source='tma-крипта' LIMIT 1"):
        raise RuntimeError("Ambiguous crypto operation link: missing transactions table")

    # Legacy delete removed the trade but left its soft-deleted transfer.
    if await conn.execute_fetchall("SELECT 1 FROM operations WHERE source='tma-крипта' LIMIT 1"):
        if await conn.execute_fetchall("""
            SELECT 1 FROM operations WHERE source='tma-крипта'
            AND (type != 'перевод' OR COALESCE(transfer_direction, '') NOT IN ('in', 'out')
                 OR subscription_id IS NOT NULL OR source_chat_id IS NOT NULL)
            LIMIT 1
        """):
            raise RuntimeError("Ambiguous crypto operation link: shared operation")
        tables = await conn.execute_fetchall("SELECT name FROM sqlite_master WHERE type='table'")
        for (table,) in tables:
            if table == "crypto_transactions":
                continue
            escaped_table = table.replace('"', '""')
            for fk in await conn.execute_fetchall(f'PRAGMA foreign_key_list("{escaped_table}")'):
                if fk[2].lower() != "operations" or (fk[4] or "id").lower() != "id":
                    continue
                column = fk[3].replace('"', '""')
                if await conn.execute_fetchall(
                    f'SELECT 1 FROM "{escaped_table}" WHERE "{column}" IN '
                    "(SELECT id FROM operations WHERE source='tma-крипта') LIMIT 1"
                ):
                    raise RuntimeError(f"Ambiguous crypto operation link: referenced by {table}")
    await conn.execute("DROP TABLE IF EXISTS crypto_transactions")
    await conn.execute("DELETE FROM operations WHERE source='tma-крипта'")
    await conn.execute("DROP TABLE IF EXISTS crypto_holdings")
    await conn.execute("DELETE FROM settings WHERE key = 'crypto_overview_visible'")


async def _migrate_monthly_income(conn: aiosqlite.Connection) -> None:
    await conn.execute("ALTER TABLE cash_forecast_income ADD COLUMN monthly INTEGER NOT NULL DEFAULT 0")
    await conn.execute("ALTER TABLE cash_forecast_income ADD COLUMN series_id INTEGER REFERENCES cash_forecast_income(id)")
    await conn.execute("CREATE UNIQUE INDEX idx_income_occurrence ON cash_forecast_income(series_id, expected_date)")


async def _migrate_expected_expenses(conn: aiosqlite.Connection) -> None:
    await _ensure_column(
        conn,
        "cash_forecast_income",
        "kind",
        "kind TEXT NOT NULL DEFAULT 'income' "
        "CHECK (kind IN ('income', 'expected_expense'))",
    )


_MIGRATIONS = (
    (1, "legacy_columns", _migrate_legacy_columns),
    (2, "indexes_after_columns", _migrate_indexes),
    (3, "pending_captures", _migrate_pending_captures),
    (4, "payment_cash_effect", _migrate_payment_cash_effect),
    (5, "debt_payment_principal_amount", _migrate_debt_payment_principal_amount),
    (6, "weekly_budget", _migrate_weekly_budget),
    (7, "nullable_weekly_budget_limits", _migrate_nullable_weekly_budget_limits),
    (8, "manual_capture_sessions", _migrate_manual_capture_sessions),
    (9, "source_idempotency", _migrate_source_idempotency),
    (10, "balance_snapshots", _migrate_balance_snapshots),
    (11, "subscription_billing_day", _migrate_subscription_billing_day),
    (12, "credit_cards", _migrate_credit_cards),
    (13, "loan_payment_schedule", _migrate_loan_payment_schedule),
    (14, "card_repayment_expenses", _migrate_card_repayment_expenses),
    (15, "credit_card_minimums", _migrate_credit_card_minimums),
    (16, "personal_debt_ledger", _migrate_personal_debt_ledger),
    (17, "remove_crypto", _migrate_remove_crypto),
    (18, "cash_forecast", _migrate_cash_forecast),
    (19, "monthly_income", _migrate_monthly_income),
    (20, "credit_card_limits", _migrate_credit_card_limits),
    (21, "expected_expenses", _migrate_expected_expenses),
)


def _prune_pre_migration_snapshots(backups_dir: Path, *, keep: int) -> None:
    snapshots = sorted(
        backups_dir.glob("pre-migration-*.db"),
        key=lambda path: path.stat().st_mtime,
    )
    for stale in snapshots[:-keep]:
        stale.unlink(missing_ok=True)


async def _snapshot_before_migration(
    conn: aiosqlite.Connection, db_path: Path, version: int
) -> None:
    """Локальный снимок БД перед применением первой ожидающей миграции."""
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backups_dir / f"pre-migration-v{version}-{timestamp}.db"
    destination = sqlite3.connect(target)
    try:
        await conn.backup(destination)
    finally:
        destination.close()
    logger.info("Снимок перед миграцией %d: %s", version, target)
    _prune_pre_migration_snapshots(backups_dir, keep=3)


async def _run_migrations(
    conn: aiosqlite.Connection,
    db_path: Path | None = None,
    had_data: bool = False,
) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version    INTEGER PRIMARY KEY,
          name       TEXT NOT NULL,
          applied_at TEXT NOT NULL
                     DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
        )
        """
    )
    await conn.commit()

    cursor = await conn.execute("SELECT version FROM schema_migrations")
    try:
        applied = {row[0] for row in await cursor.fetchall()}
    finally:
        await cursor.close()

    latest_version = _MIGRATIONS[-1][0]
    unknown_versions = sorted(version for version in applied if version > latest_version)
    if unknown_versions:
        raise RuntimeError(
            "База данных требует более новой версии приложения: "
            f"миграции {unknown_versions}"
        )

    pending = [entry for entry in _MIGRATIONS if entry[0] not in applied]
    if pending and had_data and db_path is not None:
        # Снимок до первой ожидающей миграции: сбойную миграцию можно
        # откатить вручную из <db_dir>/backups.
        await _snapshot_before_migration(conn, db_path, pending[0][0])

    for version, name, migration in _MIGRATIONS:
        if version in applied:
            continue
        if any(applied_version > version for applied_version in applied):
            raise RuntimeError(
                "История миграций БД повреждена: пропущена "
                f"миграция {version} перед уже применёнными"
            )

        logger.info("Применяю миграцию БД: version=%d name=%s", version, name)
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await migration(conn)
            await conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                (version, name),
            )
        except BaseException:
            await conn.rollback()
            raise
        else:
            await conn.commit()
        applied.add(version)
