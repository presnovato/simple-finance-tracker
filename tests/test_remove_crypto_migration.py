import sqlite3

import aiosqlite
import pytest

import finance_bot.database.migrations as migrations
from finance_bot.database.migrations import _migrate_remove_crypto, _run_migrations
from finance_bot.database.schema import BASE_SCHEMA


async def _legacy_database(path, *, ambiguous=False):
    conn = await aiosqlite.connect(path)
    await conn.execute("PRAGMA foreign_keys = ON")
    await conn.executescript(BASE_SCHEMA)
    await conn.executemany(
        "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
        [(version, f"old_{version}") for version in range(1, 17)],
    )
    await conn.executescript(
        """
        CREATE TABLE crypto_holdings (
          id INTEGER PRIMARY KEY, asset TEXT NOT NULL, quantity TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE crypto_transactions (
          id INTEGER PRIMARY KEY, asset TEXT NOT NULL, quantity_delta TEXT NOT NULL,
          rub_amount INTEGER NOT NULL, op_date TEXT NOT NULL,
          operation_id INTEGER REFERENCES operations(id), comment TEXT
        );
        CREATE INDEX idx_crypto_transactions_date
          ON crypto_transactions (op_date DESC, id DESC);
        INSERT INTO operations (id, op_date, type, amount, comment,
          transfer_direction, source) VALUES
          (1, '2026-12-01', 'перевод', 1000000, 'purchase', 'out', 'tma-крипта'),
          (2, '2026-12-02', 'перевод', 300000, 'sale', 'in', 'tma-крипта'),
          (3, '2026-12-03', 'перевод', 70000, 'BTC transfer unrelated', 'out', 'manual');
        INSERT INTO crypto_holdings VALUES (1, 'BTC', '0.7', '2026-12-03');
        INSERT INTO crypto_transactions VALUES
          (10, 'BTC', '1', 1000000, '2026-12-01', 1, 'purchase'),
          (11, 'BTC', '-0.3', 300000, '2026-12-02', 2, 'sale');
        INSERT INTO settings (key, value) VALUES
          ('crypto_overview_visible', '0'), ('other_setting', 'keep');
        INSERT INTO balance_snapshots (snapshot_date, amount)
          VALUES ('2026-12-03', 123456);
        """
    )
    if ambiguous == "duplicate":
        await conn.execute(
            "INSERT INTO crypto_transactions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (12, "BTC", "0.1", 1000, "2026-12-04", 1, "duplicate link"),
        )
    elif ambiguous == "other_reference":
        await conn.executescript(
            "CREATE TABLE other_links (operation_id INTEGER REFERENCES operations(id));"
            "INSERT INTO other_links VALUES (1);"
        )
    await conn.commit()
    return conn


async def test_remove_crypto_migration_preserves_unlinked_data_and_backup(tmp_path):
    path = tmp_path / "legacy.db"
    conn = await _legacy_database(path)
    backup_path = tmp_path / "synthetic-pre-migration-copy.db"
    backup = sqlite3.connect(backup_path)
    try:
        await conn.backup(backup)
    finally:
        backup.close()

    try:
        assert await conn.execute_fetchall(
            "SELECT transfer_direction, SUM(amount) FROM operations "
            "WHERE op_date BETWEEN '2026-12-01' AND '2026-12-31' "
            "GROUP BY transfer_direction ORDER BY transfer_direction"
        ) == [("in", 300000), ("out", 1070000)]
        await _run_migrations(conn, path, had_data=True)
        assert await conn.execute_fetchall(
            "SELECT id, comment FROM operations ORDER BY id"
        ) == [(3, "BTC transfer unrelated")]
        assert await conn.execute_fetchall(
            "SELECT snapshot_date, amount FROM balance_snapshots"
        ) == [("2026-12-03", 123456)]
        assert await conn.execute_fetchall(
            "SELECT transfer_direction, SUM(amount) FROM operations "
            "WHERE op_date BETWEEN '2026-12-01' AND '2026-12-31' "
            "GROUP BY transfer_direction ORDER BY transfer_direction"
        ) == [("out", 70000)]
        assert await conn.execute_fetchall("SELECT * FROM settings ORDER BY key") == [
            ("other_setting", "keep")
        ]
        assert await conn.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name LIKE 'crypto_%'"
        ) == []
        assert await conn.execute_fetchall(
            "SELECT version FROM schema_migrations WHERE version = 17"
        ) == [(17,)]
        assert await conn.execute_fetchall("PRAGMA foreign_key_check") == []

        await conn.executescript(BASE_SCHEMA)
        assert await conn.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name LIKE 'crypto_%'"
        ) == []
    finally:
        await conn.close()

    with sqlite3.connect(backup_path) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert backup.execute("SELECT COUNT(*) FROM crypto_transactions").fetchone() == (2,)
        assert backup.execute("SELECT COUNT(*) FROM operations").fetchone() == (3,)


@pytest.mark.parametrize(("delta", "direction"), [("junk", None), ("0", None), ("1junk", "out")])
async def test_bad_trade_quantity_never_authorizes_cleanup(tmp_path, delta, direction):
    conn = await _legacy_database(tmp_path / "legacy.db")
    try:
        await conn.execute("UPDATE crypto_transactions SET quantity_delta=? WHERE id=10", (delta,))
        await conn.execute("UPDATE operations SET transfer_direction=? WHERE id=1", (direction,))
        await conn.commit()
        with pytest.raises(RuntimeError, match="Ambiguous crypto"):
            await _run_migrations(conn)
        assert await conn.execute_fetchall("SELECT COUNT(*) FROM operations") == [(3,)]
    finally:
        await conn.close()


async def test_wrong_database_does_not_drop_unrelated_crypto_table(tmp_path):
    async with aiosqlite.connect(tmp_path / "other.db") as conn:
        await conn.execute("CREATE TABLE crypto_holdings (name TEXT)")
        await conn.execute("INSERT INTO crypto_holdings VALUES ('unrelated')")
        await conn.commit()
        await conn.executescript(BASE_SCHEMA)
        with pytest.raises(RuntimeError, match="Unexpected crypto"):
            await _run_migrations(conn)
        assert await conn.execute_fetchall("SELECT * FROM crypto_holdings") == [("unrelated",)]


async def test_deleted_trade_cleanup_and_snapshot_restore(tmp_path):
    path = tmp_path / "legacy.db"
    conn = await _legacy_database(path)
    try:
        await conn.execute("UPDATE crypto_holdings SET quantity='0.8'")
        await conn.execute("""
            INSERT INTO operations (id, op_date, type, amount, transfer_direction, source, deleted_at)
            VALUES (4, '2026-12-03', 'перевод', 500, 'out', 'tma-крипта', '2026-12-04')
        """)
        await conn.commit()
        await _run_migrations(conn, path, had_data=True)
        await _run_migrations(conn, path, had_data=True)
        assert await conn.execute_fetchall("SELECT id FROM operations") == [(3,)]
    finally:
        await conn.close()
    snapshot, = (tmp_path / "backups").glob("pre-migration-v17-*.db")
    with sqlite3.connect(snapshot) as backup, sqlite3.connect(tmp_path / "restored.db") as restored:
        backup.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
        assert restored.execute("SELECT quantity FROM crypto_holdings").fetchone() == ("0.8",)
        assert restored.execute("SELECT id FROM operations ORDER BY id").fetchall() == [(1,), (2,), (3,), (4,)]


@pytest.mark.parametrize("change", [
    "UPDATE crypto_transactions SET operation_id=3 WHERE id=10",
    "UPDATE operations SET amount=123 WHERE id=1",
    "UPDATE operations SET transfer_direction='in' WHERE id=1",
    "DELETE FROM crypto_transactions WHERE id=10",
])
async def test_inconsistent_ruble_links_stop_cleanup(tmp_path, change):
    conn = await _legacy_database(tmp_path / "legacy.db")
    try:
        await conn.execute(change)
        await conn.commit()
        with pytest.raises(RuntimeError, match="Ambiguous crypto"):
            await _run_migrations(conn)
        assert await conn.execute_fetchall("SELECT count(*) FROM operations") == [(3,)]
    finally:
        await conn.close()


@pytest.mark.parametrize("ambiguous", ["duplicate", "other_reference"])
async def test_remove_crypto_migration_aborts_ambiguous_links(tmp_path, ambiguous):
    path = tmp_path / f"{ambiguous}.db"
    conn = await _legacy_database(path, ambiguous=ambiguous)
    try:
        with pytest.raises(RuntimeError, match="Ambiguous crypto operation link"):
            await _run_migrations(conn, path, had_data=False)
        assert await conn.execute_fetchall(
            "SELECT id FROM operations ORDER BY id"
        ) == [(1,), (2,), (3,)]
        assert await conn.execute_fetchall(
            "SELECT id FROM crypto_transactions ORDER BY id"
        ) == ([(10,), (11,), (12,)] if ambiguous == "duplicate" else [(10,), (11,)])
        assert await conn.execute_fetchall(
            "SELECT version FROM schema_migrations WHERE version = 17"
        ) == []
    finally:
        await conn.close()


async def test_remove_crypto_migration_rolls_back_after_partial_cleanup(
    tmp_path, monkeypatch
):
    path = tmp_path / "rollback.db"
    conn = await _legacy_database(path)
    full = migrations._MIGRATIONS

    async def fail_after_cleanup(connection):
        await _migrate_remove_crypto(connection)
        raise RuntimeError("synthetic interruption")

    monkeypatch.setattr(
        migrations,
        "_MIGRATIONS",
        tuple(
            (version, name, fail_after_cleanup if version == 17 else migrate)
            for version, name, migrate in full
        ),
    )
    try:
        with pytest.raises(RuntimeError, match="synthetic interruption"):
            await _run_migrations(conn, path, had_data=False)
        assert await conn.execute_fetchall(
            "SELECT id, comment FROM operations ORDER BY id"
        ) == [
            (1, "purchase"), (2, "sale"), (3, "BTC transfer unrelated"),
        ]
        assert await conn.execute_fetchall(
            "SELECT id FROM crypto_transactions ORDER BY id"
        ) == [(10,), (11,)]
        assert await conn.execute_fetchall(
            "SELECT value FROM settings WHERE key = 'crypto_overview_visible'"
        ) == [("0",)]
        assert await conn.execute_fetchall(
            "SELECT version FROM schema_migrations WHERE version = 17"
        ) == []
    finally:
        await conn.close()
