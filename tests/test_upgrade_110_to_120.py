"""Regression test: a populated 1.1.0 database upgrades in place to 1.2.0.

The legacy DDL below is a frozen copy of origin/main (release 1.1.0) so the
test does not depend on git history at runtime. All rows are synthetic.
"""

import hashlib
import sqlite3
from collections import Counter
from decimal import Decimal

from finance_bot.database import connection, queries

MIGRATION_NAMES_110 = (
    (1, "legacy_columns"),
    (2, "indexes_after_columns"),
    (3, "pending_captures"),
    (4, "payment_cash_effect"),
    (5, "debt_payment_principal_amount"),
    (6, "weekly_budget"),
    (7, "nullable_weekly_budget_limits"),
    (8, "manual_capture_sessions"),
    (9, "source_idempotency"),
    (10, "balance_snapshots"),
    (11, "subscription_billing_day"),
)

# Frozen SCHEMA from origin/main (1.1.0). Do not update for newer releases:
# it intentionally describes the old on-disk shape being upgraded.
LEGACY_110_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at    TEXT    NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
  op_date       TEXT    NOT NULL,
  type          TEXT    NOT NULL
                CHECK (type IN ('расход','доход','перевод')),
  amount        INTEGER NOT NULL CHECK (amount >= 0),
  category      TEXT,
  comment       TEXT,
  note          TEXT,
  account       TEXT,
  transfer_direction TEXT CHECK (transfer_direction IN ('in','out','self')),
  source        TEXT,
  needs_review  INTEGER NOT NULL DEFAULT 0,
  tg_message_id INTEGER,
  subscription_id INTEGER REFERENCES subscriptions(id),
  source_chat_id    INTEGER,
  source_message_id INTEGER,
  source_item_index INTEGER,
  deleted_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_operations_op_date  ON operations (op_date);
CREATE INDEX IF NOT EXISTS idx_operations_category ON operations (category);
CREATE INDEX IF NOT EXISTS idx_operations_tg_msg   ON operations (tg_message_id);
CREATE INDEX IF NOT EXISTS idx_operations_active_date
  ON operations (op_date DESC, id DESC) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_operations_source
  ON operations (source_chat_id, source_message_id, source_item_index);

CREATE TABLE IF NOT EXISTS capture_files (
  file_unique_id TEXT PRIMARY KEY,
  first_seen_at  TEXT NOT NULL
                 DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
  operation_ids  TEXT
);

CREATE TABLE IF NOT EXISTS api_idempotency (
  key           TEXT PRIMARY KEY,
  created_at    TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
  status        INTEGER,
  response_json TEXT
);

CREATE TABLE IF NOT EXISTS debts (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  creditor    TEXT    NOT NULL,
  loan_name   TEXT,
  contract_ref TEXT,
  principal   INTEGER NOT NULL,
  balance     INTEGER NOT NULL,
  rate        INTEGER,
  min_payment INTEGER,
  next_payment_amount INTEGER,
  opened_at   TEXT,
  next_payment_date TEXT,
  payment_day INTEGER,
  priority    INTEGER,
  due_date    TEXT,
  status      TEXT    NOT NULL DEFAULT 'active',
  archived    INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT    NOT NULL
              DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS debt_payments (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  debt_id      INTEGER NOT NULL REFERENCES debts(id),
  operation_id INTEGER REFERENCES operations(id),
  pay_date     TEXT    NOT NULL,
  amount       INTEGER NOT NULL,
  principal_amount INTEGER,
  kind         TEXT    NOT NULL DEFAULT 'payment',
  payment_type TEXT    NOT NULL DEFAULT 'regular',
  cash_effect  TEXT    NOT NULL DEFAULT 'movement'
               CHECK (cash_effect IN ('movement','already_in_balance')),
  reason       TEXT,
  idempotency_key TEXT
);
CREATE INDEX IF NOT EXISTS idx_debt_payments_debt_id ON debt_payments (debt_id);

CREATE TABLE IF NOT EXISTS personal_debts (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  person       TEXT    NOT NULL,
  direction    TEXT    NOT NULL CHECK (direction IN ('owed_to_me','i_owe')),
  principal    INTEGER NOT NULL,
  balance      INTEGER NOT NULL,
  opened_at    TEXT    NOT NULL,
  due_date     TEXT,
  comment      TEXT,
  status       TEXT    NOT NULL DEFAULT 'open',
  operation_id INTEGER REFERENCES operations(id),
  archived     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_personal_debts_status ON personal_debts (status);

CREATE TABLE IF NOT EXISTS personal_debt_payments (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  personal_debt_id INTEGER NOT NULL REFERENCES personal_debts(id),
  operation_id     INTEGER REFERENCES operations(id),
  pay_date         TEXT    NOT NULL,
  amount           INTEGER NOT NULL,
  cash_effect      TEXT    NOT NULL DEFAULT 'movement'
                   CHECK (cash_effect IN ('movement','already_in_balance')),
  idempotency_key  TEXT
);
CREATE INDEX IF NOT EXISTS idx_personal_debt_payments_debt_id
  ON personal_debt_payments (personal_debt_id);

CREATE TABLE IF NOT EXISTS subscriptions (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  title        TEXT    NOT NULL,
  amount       INTEGER NOT NULL CHECK (amount >= 0),
  period       TEXT    NOT NULL CHECK (period IN ('monthly','yearly')),
  next_charge  TEXT    NOT NULL,
  billing_day  INTEGER CHECK (billing_day BETWEEN 1 AND 31),
  category     TEXT,
  comment      TEXT,
  status       TEXT    NOT NULL DEFAULT 'active'
               CHECK (status IN ('active','cancelled')),
  created_at   TEXT    NOT NULL
               DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_status_next_charge
  ON subscriptions (status, next_charge);

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schema_migrations (
  version    INTEGER PRIMARY KEY,
  name       TEXT NOT NULL,
  applied_at TEXT NOT NULL
             DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS pending_captures (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tg_message_id INTEGER NOT NULL UNIQUE,
  source        TEXT NOT NULL,
  context       TEXT,
  draft_json    TEXT NOT NULL,
  created_at    TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS manual_capture_sessions (
  tg_user_id INTEGER PRIMARY KEY,
  step       TEXT NOT NULL,
  draft_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
             DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS crypto_holdings (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  asset      TEXT NOT NULL UNIQUE,
  quantity   TEXT NOT NULL,
  updated_at TEXT NOT NULL
             DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS crypto_transactions (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  asset          TEXT NOT NULL,
  quantity_delta TEXT NOT NULL,
  rub_amount     INTEGER NOT NULL CHECK (rub_amount >= 0),
  op_date        TEXT NOT NULL,
  operation_id   INTEGER REFERENCES operations(id),
  comment        TEXT
);
CREATE INDEX IF NOT EXISTS idx_crypto_transactions_date
  ON crypto_transactions (op_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS weekly_budget_template (
  id           INTEGER PRIMARY KEY CHECK (id = 1),
  overall_limit INTEGER CHECK (overall_limit IS NULL OR overall_limit > 0),
  updated_at   TEXT NOT NULL
               DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS weekly_budget_template_categories (
  category     TEXT PRIMARY KEY,
  weekly_limit INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0)
);

CREATE TABLE IF NOT EXISTS weekly_budget_weeks (
  week_start   TEXT PRIMARY KEY,
  week_end     TEXT NOT NULL,
  overall_limit INTEGER CHECK (overall_limit IS NULL OR overall_limit > 0),
  created_at   TEXT NOT NULL
               DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);

CREATE TABLE IF NOT EXISTS weekly_budget_week_categories (
  week_start   TEXT NOT NULL REFERENCES weekly_budget_weeks(week_start)
               ON DELETE CASCADE,
  category     TEXT NOT NULL,
  weekly_limit INTEGER CHECK (weekly_limit IS NULL OR weekly_limit > 0),
  PRIMARY KEY (week_start, category)
);

CREATE TABLE IF NOT EXISTS weekly_budget_notifications (
  week_start TEXT NOT NULL REFERENCES weekly_budget_weeks(week_start)
             ON DELETE CASCADE,
  kind       TEXT NOT NULL CHECK (
               kind IN ('threshold_80', 'threshold_100', 'saving_1000')
             ),
  claimed_at TEXT NOT NULL
             DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')),
  PRIMARY KEY (week_start, kind)
);
CREATE INDEX IF NOT EXISTS idx_weekly_budget_week_categories
  ON weekly_budget_week_categories (week_start);
CREATE INDEX IF NOT EXISTS idx_weekly_budget_weeks_start
  ON weekly_budget_weeks (week_start);

CREATE TABLE IF NOT EXISTS balance_snapshots (
  snapshot_date TEXT PRIMARY KEY,
  amount        INTEGER NOT NULL,
  created_at    TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
);
"""


def _create_populated_110_database(path):
    legacy = sqlite3.connect(path)
    try:
        legacy.execute("PRAGMA foreign_keys = ON")
        legacy.execute("PRAGMA journal_mode = WAL")
        legacy.executescript(LEGACY_110_SCHEMA)

        legacy.executemany(
            "INSERT INTO schema_migrations (version, name, applied_at) "
            "VALUES (?, ?, ?)",
            [
                (version, name, f"2026-09-{version:02d}T00:00:00+00:00")
                for version, name in MIGRATION_NAMES_110
            ],
        )

        legacy.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?)",
            [
                ("synthetic_setting", "enabled"),
                ("crypto_overview_visible", "1"),
            ],
        )
        legacy.executemany(
            "INSERT INTO subscriptions ("
            "id, title, amount, period, next_charge, billing_day, category, "
            "comment, status, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, "Synthetic Subscription", 399, "monthly", "2026-10-05",
                    5, "подписки", "synthetic active", "active",
                    "2026-01-05T08:00:00+00:00",
                ),
                (
                    2, "Synthetic Yearly", 1990, "yearly", "2027-01-05",
                    5, "подписки", "synthetic cancelled", "cancelled",
                    "2026-01-05T08:00:00+00:00",
                ),
            ],
        )
        legacy.executemany(
            "INSERT INTO operations ("
            "id, created_at, op_date, type, amount, category, comment, note, "
            "account, transfer_direction, source, needs_review, "
            "tg_message_id, subscription_id, source_chat_id, source_message_id, "
            "source_item_index, deleted_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, "2026-09-01T10:00:00+00:00", "2026-09-01", "расход",
                    12500, "продукты", "synthetic lunch", "synthetic note",
                    "card", None, "manual", 0, 101, None, 1001, 201, 0, None,
                ),
                (
                    2, "2026-09-02T10:00:00+00:00", "2026-09-02", "доход",
                    150000, "зарплата", "synthetic salary", None,
                    "bank", None, "manual", 0, 102, None, 1001, 202, 0, None,
                ),
                (
                    3, "2026-09-03T10:00:00+00:00", "2026-09-03", "перевод",
                    30000, None, "synthetic transfer", None,
                    None, "out", "manual", 0, 103, None, 1001, 203, 0, None,
                ),
                (
                    4, "2026-09-04T10:00:00+00:00", "2026-09-04", "расход",
                    500, "кафе", "synthetic soft deleted", None,
                    None, None, "manual", 0, 104, None, None, None, None,
                    "2026-09-04T12:00:00+00:00",
                ),
                (
                    5, "2026-09-05T10:00:00+00:00", "2026-09-05", "расход",
                    399, "подписки", "synthetic subscription charge", None,
                    "card", None, "subscription", 1, 105, 1, None, None,
                    None, None,
                ),
            ],
        )
        legacy.execute(
            "INSERT INTO capture_files (file_unique_id, first_seen_at, operation_ids) "
            "VALUES (?, ?, ?)",
            ("synthetic-file-unique-id", "2026-09-01T11:00:00+00:00", "[1, 2]"),
        )
        legacy.execute(
            "INSERT INTO api_idempotency (key, created_at, status, response_json) "
            "VALUES (?, ?, ?, ?)",
            (
                "synthetic-idempotency-key", "2026-09-01T11:05:00+00:00",
                200, '{"status": "ok"}',
            ),
        )
        legacy.executemany(
            "INSERT INTO debts ("
            "id, creditor, loan_name, contract_ref, principal, balance, rate, "
            "min_payment, next_payment_amount, opened_at, next_payment_date, "
            "payment_day, priority, due_date, status, archived, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, "Synthetic Bank", "Synthetic Loan", "SYN-001",
                    100000, 75000, 1490, 5000, 5000, "2026-01-10",
                    "2026-10-10", 10, 1, "2028-01-10", "active", 0,
                    "2026-01-10T09:00:00+00:00",
                ),
                (
                    2, "Synthetic Credit", "Closed Loan", "SYN-002",
                    20000, 0, 0, 0, None, "2025-01-15",
                    "2026-01-15", 15, 2, "2026-01-15", "closed", 1,
                    "2025-01-15T09:00:00+00:00",
                ),
            ],
        )
        legacy.executemany(
            "INSERT INTO debt_payments ("
            "id, debt_id, operation_id, pay_date, amount, principal_amount, "
            "kind, payment_type, cash_effect, reason, idempotency_key"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, 1, 1, "2026-09-10", 25000, 20000, "payment",
                    "regular", "movement", None, "synthetic-debt-payment-1",
                ),
                (
                    2, 1, None, "2026-09-11", 5000, None, "adjustment",
                    "regular", "already_in_balance", "synthetic correction",
                    None,
                ),
            ],
        )
        legacy.executemany(
            "INSERT INTO personal_debts ("
            "id, person, direction, principal, balance, opened_at, due_date, "
            "comment, status, operation_id, archived"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, "Synthetic Friend", "owed_to_me", 50000, 30000,
                    "2026-08-01", "2026-12-01", "synthetic personal debt",
                    "open", None, 0,
                ),
                (
                    2, "Synthetic Relative", "i_owe", 10000, 0,
                    "2026-07-01", None, "closed synthetic", "closed", None, 1,
                ),
            ],
        )
        legacy.executemany(
            "INSERT INTO personal_debt_payments ("
            "id, personal_debt_id, operation_id, pay_date, amount, "
            "cash_effect, idempotency_key"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1, 1, None, "2026-09-01", 20000, "movement",
                    "synthetic-personal-payment-1",
                ),
                (
                    2, 2, None, "2026-08-01", 10000,
                    "already_in_balance", None,
                ),
            ],
        )
        legacy.execute(
            "INSERT INTO pending_captures ("
            "id, tg_message_id, source, context, draft_json, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (
                1, 501, "text", "synthetic pending context",
                '{"amount": 1234, "type": "расход"}',
                "2026-09-02T10:00:00+00:00",
            ),
        )
        legacy.execute(
            "INSERT INTO manual_capture_sessions ("
            "tg_user_id, step, draft_json, updated_at"
            ") VALUES (?, ?, ?, ?)",
            (
                9001, "amount", '{"type": "расход", "amount": "1234"}',
                "2026-09-02T10:05:00+00:00",
            ),
        )
        legacy.execute(
            "INSERT INTO crypto_holdings (id, asset, quantity, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (1, "BTC", "0.12500000", "2026-09-01T12:00:00+00:00"),
        )
        legacy.execute(
            "INSERT INTO crypto_transactions ("
            "id, asset, quantity_delta, rub_amount, op_date, operation_id, comment"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                1, "BTC", "0.12500000", 500000, "2026-09-01", None,
                "synthetic crypto buy",
            ),
        )
        legacy.execute(
            "INSERT INTO weekly_budget_template (id, overall_limit, updated_at) "
            "VALUES (?, ?, ?)",
            (1, 30000, "2026-09-07T00:00:00+00:00"),
        )
        legacy.executemany(
            "INSERT INTO weekly_budget_template_categories (category, weekly_limit) "
            "VALUES (?, ?)",
            [("продукты", 15000), ("кафе", None)],
        )
        legacy.executemany(
            "INSERT INTO weekly_budget_weeks ("
            "week_start, week_end, overall_limit, created_at"
            ") VALUES (?, ?, ?, ?)",
            [
                ("2026-09-07", "2026-09-13", 30000, "2026-09-07T00:00:00+00:00"),
                ("2026-09-14", "2026-09-20", 25000, "2026-09-14T00:00:00+00:00"),
            ],
        )
        legacy.executemany(
            "INSERT INTO weekly_budget_week_categories ("
            "week_start, category, weekly_limit"
            ") VALUES (?, ?, ?)",
            [("2026-09-07", "продукты", 15000), ("2026-09-07", "кафе", None)],
        )
        legacy.execute(
            "INSERT INTO weekly_budget_notifications (week_start, kind, claimed_at) "
            "VALUES (?, ?, ?)",
            ("2026-09-07", "threshold_80", "2026-09-10T09:00:00+00:00"),
        )
        legacy.executemany(
            "INSERT INTO balance_snapshots (snapshot_date, amount, created_at) "
            "VALUES (?, ?, ?)",
            [
                ("2026-09-01", 123456, "2026-09-01T23:59:59+00:00"),
                ("2026-09-02", 123456, "2026-09-02T23:59:59+00:00"),
            ],
        )
        legacy.commit()
    finally:
        legacy.close()


def _dump_database(path):
    con = sqlite3.connect(path)
    try:
        tables = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
        ]
        dump = {}
        for table in tables:
            columns = [
                row[1] for row in con.execute(f'PRAGMA table_info("{table}")')
            ]
            column_sql = ", ".join(f'"{column}"' for column in columns)
            rows = con.execute(
                f'SELECT {column_sql} FROM "{table}"'
            ).fetchall()
            dump[table] = {"columns": columns, "rows": Counter(rows)}
        return dump
    finally:
        con.close()


def _schema_objects(path):
    con = sqlite3.connect(path)
    try:
        return con.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
    finally:
        con.close()


def _sequences(path):
    con = sqlite3.connect(path)
    try:
        has_sequence = con.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'table' AND name = 'sqlite_sequence'"
        ).fetchone()
        if not has_sequence:
            return {}
        return dict(con.execute("SELECT name, seq FROM sqlite_sequence"))
    finally:
        con.close()


def _integrity(path):
    con = sqlite3.connect(path)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchall()
        foreign_keys = con.execute("PRAGMA foreign_key_check").fetchall()
        return integrity, foreign_keys
    finally:
        con.close()


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def _pool_legacy_rows(legacy_dump):
    pool = connection.get_pool()
    rows_by_table = {}
    for table, info in legacy_dump.items():
        columns = ", ".join(f'"{column}"' for column in info["columns"])
        fetched = await pool.fetch(f'SELECT {columns} FROM "{table}"')
        rows_by_table[table] = Counter(
            tuple(row[column] for column in info["columns"]) for row in fetched
        )
    return rows_by_table


async def test_populated_110_database_upgrades_to_120_and_reopens_cleanly(
    tmp_path, monkeypatch
):
    await connection.close_pool()
    database_path = tmp_path / "finance.db"
    _create_populated_110_database(database_path)

    legacy_dump = _dump_database(database_path)
    legacy_data_dump = {
        table: {
            **info,
            "rows": Counter({
                row: count
                for row, count in info["rows"].items()
                if table != "settings" or row[0] != "crypto_overview_visible"
            }),
        }
        for table, info in legacy_dump.items()
        if table not in {"schema_migrations", "crypto_holdings", "crypto_transactions"}
    }
    legacy_rows = {
        table: info["rows"] for table, info in legacy_data_dump.items()
    }
    legacy_schema = _schema_objects(database_path)
    legacy_object_names = {
        row[1] for row in legacy_schema
        if not row[1].startswith("crypto_")
        and row[1] != "idx_crypto_transactions_date"
    }
    legacy_sequences = {
        table: sequence for table, sequence in _sequences(database_path).items()
        if not table.startswith("crypto_")
    }
    assert _integrity(database_path) == ([("ok",)], [])
    assert len(legacy_dump["schema_migrations"]["rows"]) == 11
    assert "kind" not in legacy_dump["debts"]["columns"]
    assert "card_movements" not in legacy_dump

    monkeypatch.setattr(connection, "DB_PATH", str(database_path))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)

    # First start on 1.2.0: migrate in place.
    await connection.init_pool()
    try:
        assert connection.created_fresh is False
        pool = connection.get_pool()

        migrations = await pool.fetch(
            "SELECT version, name, applied_at FROM schema_migrations "
            "ORDER BY version"
        )
        assert [
            (row["version"], row["name"]) for row in migrations
        ] == list(MIGRATION_NAMES_110) + [
            (12, "credit_cards"),
            (13, "loan_payment_schedule"),
            (14, "card_repayment_expenses"),
            (15, "credit_card_minimums"),
            (16, "personal_debt_ledger"),
            (17, "remove_crypto"),
            (18, "cash_forecast"),
            (19, "monthly_income"),
            (20, "credit_card_limits"),
            (21, "expected_expenses"),
        ]
        assert await pool.fetch(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name LIKE 'crypto_%'"
        ) == []
        assert await pool.fetch(
            "SELECT key FROM settings WHERE key = 'crypto_overview_visible'"
        ) == []
        for version, _ in MIGRATION_NAMES_110:
            applied_at = next(
                row["applied_at"]
                for row in migrations
                if row["version"] == version
            )
            assert applied_at == f"2026-09-{version:02d}T00:00:00+00:00"

        debt_columns = {
            row["name"]: row
            for row in await pool.fetch("PRAGMA table_info(debts)")
        }
        assert debt_columns["kind"]["notnull"] == 1
        assert debt_columns["kind"]["dflt_value"] == "'loan'"
        assert debt_columns["card_tag"]["notnull"] == 0
        assert debt_columns["credit_limit"]["notnull"] == 0
        assert debt_columns["credit_limit"]["dflt_value"] is None

        payment_columns = {
            row["name"]: row
            for row in await pool.fetch("PRAGMA table_info(debt_payments)")
        }
        assert payment_columns["voided"]["notnull"] == 1
        assert payment_columns["voided"]["dflt_value"] == "0"

        card_columns = {
            row["name"]
            for row in await pool.fetch("PRAGMA table_info(card_movements)")
        }
        assert card_columns == {
            "id", "debt_id", "operation_id", "effect", "amount", "voided",
        }
        card_foreign_keys = {
            (row["from"], row["table"], row["to"])
            for row in await pool.fetch(
                "PRAGMA foreign_key_list(card_movements)"
            )
        }
        assert card_foreign_keys == {
            ("debt_id", "debts", "id"),
            ("operation_id", "operations", "id"),
        }
        assert await pool.fetch("SELECT * FROM card_movements") == []

        debt_indexes = {
            row["name"]: row
            for row in await pool.fetch("PRAGMA index_list(debts)")
        }
        assert debt_indexes["idx_debts_card_tag"]["unique"] == 1
        assert debt_indexes["idx_debts_card_tag"]["partial"] == 1
        assert [
            row["name"]
            for row in await pool.fetch(
                "PRAGMA index_info(idx_debts_card_tag)"
            )
        ] == ["card_tag"]

        objects = await pool.fetch(
            "SELECT name FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%'"
        )
        current_object_names = {row["name"] for row in objects}
        assert current_object_names - legacy_object_names == {
            "card_movements", "idx_debts_card_tag",
            "idx_personal_debt_payments_operation",
            "cash_reserve", "cash_forecast_income",
            "idx_cash_forecast_income_date", "cash_reserve_transfers",
            "idx_income_occurrence", "trg_debts_schedule_manual",
        }
        assert legacy_object_names <= current_object_names

        # Every legacy row and old column survives the migration unchanged.
        # Migration 16 also backfills one opening advance ledger row per debt.
        for table, info in legacy_data_dump.items():
            current = (await _pool_legacy_rows({table: info}))[table]
            if table == "personal_debt_payments":
                assert legacy_rows[table] - current == Counter()
                assert sum((current - legacy_rows[table]).values()) == 2
            else:
                assert current == legacy_rows[table]
        assert await pool.fetch(
            "SELECT id, kind, card_tag FROM debts ORDER BY id"
        ) == [
            {"id": 1, "kind": "loan", "card_tag": None},
            {"id": 2, "kind": "loan", "card_tag": None},
        ]
        assert await pool.fetch(
            "SELECT id, voided FROM debt_payments ORDER BY id"
        ) == [
            {"id": 1, "voided": 0},
            {"id": 2, "voided": 0},
        ]
        ledger = await pool.fetch(
            "SELECT personal_debt_id, kind, direction, amount, pay_date, "
            "cash_effect, operation_id, voided "
            "FROM personal_debt_payments ORDER BY id"
        )
        assert [(row["personal_debt_id"], row["kind"]) for row in ledger] == [
            (1, "payment"), (2, "payment"), (1, "advance"), (2, "advance"),
        ]
        assert [(row["direction"], row["amount"]) for row in ledger] == [
            ("in", 20000), ("out", 10000), ("out", 50000), ("in", 10000),
        ]
        assert ledger[2]["pay_date"] == "2026-08-01"
        assert ledger[3]["pay_date"] == "2026-07-01"
        assert ledger[2]["cash_effect"] == "already_in_balance"
        assert ledger[2]["operation_id"] is None
        assert all(row["voided"] == 0 for row in ledger)
        expected_sequences = dict(legacy_sequences)
        expected_sequences["personal_debt_payments"] = 4
        assert _sequences(database_path) == expected_sequences

        assert list(await pool.fetch("PRAGMA integrity_check")) == [
            {"integrity_check": "ok"}
        ]
        assert await pool.fetch("PRAGMA foreign_key_check") == []

        # 1.2.0 read paths work against migrated rows.
        legacy_debt = await queries.get_debt(1)
        assert legacy_debt is not None
        assert legacy_debt["kind"] == "loan"
        assert legacy_debt["card_tag"] is None
        assert legacy_debt["payment_count"] == 1
        assert legacy_debt["history_count"] == 2
        assert [debt["id"] for debt in await queries.list_debts()] == [1]
        assert [
            debt["id"] for debt in await queries.list_debts(archived=True)
        ] == [2]

        # New 1.2.0 rows can be written alongside legacy data.
        new_card = await queries.insert_debt(
            creditor="Synthetic Card Issuer",
            principal=Decimal("0"),
            rate=None,
            min_payment=None,
            priority=3,
            due_date=None,
            kind="credit_card",
            card_tag="synthetic-card",
        )
        assert new_card["kind"] == "credit_card"
        assert new_card["card_tag"] == "synthetic-card"
        assert (await queries.get_debt(1))["kind"] == "loan"
    finally:
        await connection.close_pool()

    # Pre-migration snapshot exists, is intact, and contains all legacy data.
    snapshot_paths = sorted(
        (tmp_path / "backups").glob("pre-migration-v12-*.db")
    )
    assert len(snapshot_paths) == 1
    snapshot_path = snapshot_paths[0]
    assert _integrity(snapshot_path) == ([("ok",)], [])
    assert "trg_debts_schedule_manual" not in {row[1] for row in _schema_objects(snapshot_path)}
    snapshot_dump = _dump_database(snapshot_path)
    for table, legacy_info in legacy_dump.items():
        assert snapshot_dump[table]["columns"] == legacy_info["columns"]
        assert snapshot_dump[table]["rows"] == legacy_info["rows"]
    assert snapshot_dump.get("card_movements", {"rows": Counter()})["rows"] == Counter()

    full_dump_after_first = _dump_database(database_path)
    schema_after_first = _schema_objects(database_path)
    sequences_after_first = _sequences(database_path)
    snapshot_fingerprint = [
        (path.name, _sha256(path))
        for path in sorted(
            (tmp_path / "backups").glob("pre-migration-*.db")
        )
    ]
    assert len(snapshot_fingerprint) == 1

    # Repeated starts must be no-ops: same data, schema, sequences, backups.
    for _ in range(2):
        await connection.init_pool()
        try:
            assert connection.created_fresh is False
            pool = connection.get_pool()
            assert list(await pool.fetch("PRAGMA integrity_check")) == [
                {"integrity_check": "ok"}
            ]
            assert await pool.fetch("PRAGMA foreign_key_check") == []
            versions = await pool.fetch(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
            assert [row["version"] for row in versions] == list(range(1, 21))
            assert (await queries.get_debt(1))["kind"] == "loan"
            assert (await queries.get_debt(1))["card_tag"] is None
            recreated = await queries.get_debt(new_card["id"])
            assert recreated["kind"] == "credit_card"
            assert recreated["card_tag"] == "synthetic-card"
        finally:
            await connection.close_pool()

        assert _integrity(database_path) == ([("ok",)], [])
        assert _dump_database(database_path) == full_dump_after_first
        assert _schema_objects(database_path) == schema_after_first
        assert _sequences(database_path) == sequences_after_first
        assert [
            (path.name, _sha256(path))
            for path in sorted(
                (tmp_path / "backups").glob("pre-migration-*.db")
            )
        ] == snapshot_fingerprint
