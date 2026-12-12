"""Bringing a database made by an earlier version of the program up to the current schema.

``schema.sql`` creates every object only ``IF NOT EXISTS``, so running it on an existing
database adds what is missing (such as a new trigger) but cannot change a table that is
already there. ``PRAGMA user_version`` records which schema made the database:
:data:`SCHEMA_VERSION` for the current one, 0 for any database made before versions were
recorded. :func:`schema_script` reads it and returns the statements that
:class:`~basket_analytics.storage.database.DatabaseManager` runs in one transaction:
``schema.sql`` alone for a new or current database and, for an earlier one, ``schema.sql``
with ``basket_items`` rebuilt around it. A database made by a newer version is refused: its
``user_version`` would otherwise be set back by ``schema.sql``.
"""

import sqlite3
from pathlib import Path

from basket_analytics.exceptions import StorageError

SCHEMA_VERSION = 1
"""``PRAGMA user_version`` that ``schema.sql`` writes; a database made by an earlier version of
the program, before basket lines were limited to whole quantities from 1 to 1,000, holds 0."""

LOAD_AGAIN = "Load the dataset again: the import upgrades it and replaces every line."
"""What to do about an earlier database whose lines cannot be kept."""

_READ_SCHEMA_VERSION = "PRAGMA user_version"
_HAS_BASKET_ITEMS = (
    "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'basket_items'"
)
_HAS_DATA_VERSION = "SELECT COUNT(*) FROM meta WHERE key = 'data_version'"
_HAS_STATISTICS = (
    "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
)
_DROP_BASKET_ITEMS = """
DROP VIEW IF EXISTS v_basket_lines;
DROP VIEW IF EXISTS v_basket_summary;
DROP TABLE basket_items;
"""
"""``CREATE TABLE IF NOT EXISTS`` cannot change a table that exists, and SQLite cannot add a
``CHECK`` constraint to one, so ``basket_items`` is dropped (with its triggers and index; the
views that read it go first) for ``schema.sql`` to create it again."""
_COPY_LINES = """
CREATE TEMP TABLE upgrade_lines AS SELECT basket_id, item_id, quantity FROM basket_items;
CREATE TEMP TABLE upgrade_version AS SELECT value FROM meta WHERE key = 'data_version';
"""
_RESTORE_LINES = """
INSERT INTO basket_items (basket_id, item_id, quantity)
SELECT basket_id, item_id, quantity FROM temp.upgrade_lines;
UPDATE meta SET value = (SELECT value FROM temp.upgrade_version) WHERE key = 'data_version';
DROP TABLE temp.upgrade_lines;
DROP TABLE temp.upgrade_version;
"""
"""The copy goes back through the new constraints; the triggers count it as a change, so the
data version is restored."""
_ANALYZE_LINES = "ANALYZE basket_items;"
"""``DROP TABLE`` also deletes the table's optimiser statistics, which every import writes with
``ANALYZE``; without them the query planner could choose other plans. Statistics belong to the
transaction like any other table, so they are written again before it commits."""


def schema_script(
    connection: sqlite3.Connection, schema: str, path: Path, *, keep_lines: bool
) -> str:
    """The statements that bring the database on ``connection`` to the current schema.

    Args:
        connection: A connection to the database, outside any transaction.
        schema: The text of ``schema.sql``.
        path: The database file, named in messages.
        keep_lines: For an earlier database, whether its basket lines are kept (copied and
            put back through the current constraints, with the data version) or left out,
            for an import that replaces them in the same transaction.

    Raises:
        StorageError: If the database was made by a newer version of the program, or its
            lines are to be kept but it has no data version to keep with them.
    """
    version = _number(connection, _READ_SCHEMA_VERSION)
    if version > SCHEMA_VERSION:
        raise StorageError(
            f"The database {path} was made by a newer version of the program (schema version "
            f"{version}; this version knows versions up to {SCHEMA_VERSION}), so it is left "
            "unchanged. Use it with that version, or set another database file in config.toml."
        )
    if version == SCHEMA_VERSION or not _number(connection, _HAS_BASKET_ITEMS):
        return schema
    if not keep_lines:
        return f"{_DROP_BASKET_ITEMS}\n{schema}"
    if not _number(connection, _HAS_DATA_VERSION):
        raise StorageError(
            f"The database {path} was made by an earlier version of the program and its meta "
            "table has no data_version, so its lines cannot be kept with their version; it is "
            f"left unchanged. {LOAD_AGAIN}"
        )
    analyze = _ANALYZE_LINES if _number(connection, _HAS_STATISTICS) else ""
    return f"{_COPY_LINES}\n{_DROP_BASKET_ITEMS}\n{schema}\n{_RESTORE_LINES}\n{analyze}"


def refused_line(path: Path, error: sqlite3.IntegrityError) -> StorageError:
    """The error for an earlier database holding a line the current constraints refuse."""
    return StorageError(
        f"The database {path} was made by an earlier version of the program and holds a "
        f"basket line this version does not accept ({error}); it is left unchanged. {LOAD_AGAIN}"
    )


def _number(connection: sqlite3.Connection, query: str) -> int:
    return int(connection.execute(query).fetchone()[0])
