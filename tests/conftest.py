"""Общие фикстуры для тестов."""

import pytest

from finance_bot.database import connection


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    """Поднимает пул соединений на временной БД и гасит его после теста.

    Возвращает путь к файлу БД. Локальные фикстуры с тем же именем в
    отдельных тестовых файлах перекрывают эту.
    """
    await connection.close_pool()
    database_path = tmp_path / "finance.db"
    monkeypatch.setattr(connection, "DB_PATH", str(database_path))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield database_path
    finally:
        await connection.close_pool()
