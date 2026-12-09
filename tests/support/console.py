"""Helpers for the SQL console tests: proving that a refused statement changed nothing."""

from typing import Any

import pytest

from basket_analytics.exceptions import QueryError
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import DatabaseManager

ROW_LIMIT = 1000
TIMEOUT_SECS = 2.0

Snapshot = tuple[bytes, list[str]]


def snapshot(database: DatabaseManager) -> Snapshot:
    """The database's bytes and the names of every file in its directory.

    A write would change the bytes; an ``ATTACH`` or ``VACUUM INTO`` that got through would
    leave a new file next to the database.
    """
    return database.path.read_bytes(), sorted(path.name for path in database.path.parent.iterdir())


def assert_refused(
    console: SqlConsole, database: DatabaseManager, sql: str, match: str | None = None
) -> QueryError:
    """Assert that ``console`` raises ``QueryError`` for ``sql`` and nothing changed."""
    before = snapshot(database)
    with pytest.raises(QueryError, match=match) as refusal:
        console.execute(sql)
    assert snapshot(database) == before
    return refusal.value


def items_table(database: DatabaseManager) -> list[tuple[Any, ...]]:
    """Every row of ``items``, read through an ordinary connection."""
    with database.connection() as connection:
        return connection.execute("SELECT item_id, name FROM items ORDER BY item_id").fetchall()
