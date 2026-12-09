"""Reading and writing basket data (docs/03 §6).

Milestone M1 needs only the bulk import and a few read-outs: table row counts, the data
version and the import history. Every value reaches SQL through a ``?`` placeholder, and
``sqlite3`` exceptions are translated into domain exceptions before they leave this module.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd

from basket_analytics.exceptions import InvalidInputError, MissingColumnsError, StorageError
from basket_analytics.ingestion.cleaner import (
    BASKET_DATE,
    CLEAN_COLUMNS,
    ITEM_NAME,
    MEMBER_ID,
    QUANTITY,
)
from basket_analytics.models import DataVersion, ImportRun, ImportRunInfo
from basket_analytics.storage.database import DatabaseManager, translate_errors

COUNTED_TABLES = ("members", "items", "baskets", "basket_items", "import_runs")

_CLEAR_TABLES = (
    "DELETE FROM basket_items",
    "DELETE FROM baskets",
    "DELETE FROM items",
    "DELETE FROM members",
)
_INSERT_MEMBER = "INSERT INTO members (member_id) VALUES (?)"
_INSERT_ITEM = "INSERT INTO items (item_id, name) VALUES (?, ?)"
_INSERT_BASKET = "INSERT INTO baskets (basket_id, member_id, basket_date) VALUES (?, ?, ?)"
_INSERT_LINE = "INSERT INTO basket_items (basket_id, item_id, quantity) VALUES (?, ?, ?)"
_INSERT_RUN = """
INSERT INTO import_runs (source_file, source_md5, imported_at, raw_rows, rejected_rows,
                         merged_duplicates, basket_lines)
VALUES (?, ?, ?, ?, ?, ?, ?)
RETURNING run_id
"""
_ANALYZE = "ANALYZE"
_COUNT_ROWS = """
SELECT (SELECT COUNT(*) FROM members),
       (SELECT COUNT(*) FROM items),
       (SELECT COUNT(*) FROM baskets),
       (SELECT COUNT(*) FROM basket_items),
       (SELECT COUNT(*) FROM import_runs)
"""
_SELECT_VERSION = "SELECT key, value FROM meta WHERE key IN ('instance_id', 'data_version')"
_SELECT_RECENT_RUNS = """
SELECT run_id, source_file, source_md5, imported_at, raw_rows, rejected_rows,
       merged_duplicates, basket_lines
FROM import_runs
ORDER BY run_id DESC
LIMIT ?
"""


@dataclass(frozen=True)
class _ImportRows:
    """Parameter rows for the four data tables, with deterministic surrogate keys."""

    members: list[tuple[int]]
    items: list[tuple[int, str]]
    baskets: list[tuple[int, int, str]]
    lines: list[tuple[int, int, int]]


class BasketRepository:
    """All reads and writes of basket data go through this class (M1 subset)."""

    def __init__(self, database: DatabaseManager) -> None:
        """Create a repository on top of a database manager.

        Args:
            database: Supplies connections and transactions; the schema must already exist.
        """
        self._database = database

    def replace_all(self, clean_df: pd.DataFrame, run_info: ImportRunInfo) -> ImportRun:
        """Replace all basket data with ``clean_df`` and record the import, atomically.

        In one transaction the four data tables are emptied and refilled and one row is
        added to ``import_runs``; if anything fails, the database is left exactly as it was.
        Item and basket identifiers are assigned in sorted order (items by name, baskets by
        date then member), so importing the same data twice gives identical tables.
        ``ANALYZE`` runs after the commit. The database file itself is never replaced, so
        ``instance_id`` survives; manual edits made since the last import are lost.

        Args:
            clean_df: Cleaned basket lines with the columns of ``CLEAN_COLUMNS``.
            run_info: What is being imported; ``basket_lines`` must equal ``len(clean_df)``.

        Returns:
            The stored import record, with its ``run_id``.

        Raises:
            MissingColumnsError: If ``clean_df`` lacks a required column.
            InvalidInputError: If a value has the wrong type or ``run_info`` does not match.
            RecordConflictError: If the data violates a database constraint.
            StorageError: If the database cannot be written.
        """
        rows = _rows_from_frame(clean_df)
        if run_info.basket_lines != len(rows.lines):
            raise InvalidInputError(
                f"run_info.basket_lines is {run_info.basket_lines} but the data has "
                f"{len(rows.lines)} lines"
            )
        with translate_errors("Importing the cleaned data"), self._database.transaction() as db:
            for statement in _CLEAR_TABLES:
                db.execute(statement)
            db.executemany(_INSERT_MEMBER, rows.members)
            db.executemany(_INSERT_ITEM, rows.items)
            db.executemany(_INSERT_BASKET, rows.baskets)
            db.executemany(_INSERT_LINE, rows.lines)
            run_id = int(db.execute(_INSERT_RUN, _run_parameters(run_info)).fetchone()[0])
        with translate_errors("Updating optimiser statistics"), self._database.connection() as db:
            db.execute(_ANALYZE)
        return ImportRun(run_id=run_id, info=run_info)

    def table_counts(self) -> dict[str, int]:
        """Return the number of rows in each table of :data:`COUNTED_TABLES`, in that order."""
        with translate_errors("Counting table rows"), self._database.connection() as db:
            counts = db.execute(_COUNT_ROWS).fetchone()
        return {table: int(count) for table, count in zip(COUNTED_TABLES, counts, strict=True)}

    def data_version(self) -> DataVersion:
        """Return the database instance and the trigger-maintained data version.

        Raises:
            StorageError: If the version cannot be read or the ``meta`` table is incomplete.
        """
        with translate_errors("Reading the data version"), self._database.connection() as db:
            meta = dict(db.execute(_SELECT_VERSION).fetchall())
        try:
            return DataVersion(str(meta["instance_id"]), int(meta["data_version"]))
        except KeyError as error:
            message = f"The meta table has no {error} entry; create the schema first"
            raise StorageError(message) from error

    def recent_import_runs(self, limit: int) -> list[ImportRun]:
        """Return up to ``limit`` import records, newest first.

        Raises:
            InvalidInputError: If ``limit`` is less than 1.
        """
        if limit < 1:
            raise InvalidInputError(f"limit must be at least 1, got {limit}")
        with translate_errors("Reading the import history"), self._database.connection() as db:
            rows = db.execute(_SELECT_RECENT_RUNS, (limit,)).fetchall()
        return [_import_run_from_row(row) for row in rows]


def _rows_from_frame(clean_df: pd.DataFrame) -> _ImportRows:
    missing = [column for column in CLEAN_COLUMNS if column not in clean_df.columns]
    if missing:
        raise MissingColumnsError(missing, "the cleaned data")
    try:
        # tolist() yields plain Python values; sqlite3 cannot bind numpy scalars.
        member_ids = [int(value) for value in clean_df[MEMBER_ID].tolist()]
        dates = [str(value) for value in clean_df[BASKET_DATE].tolist()]
        names = [str(value) for value in clean_df[ITEM_NAME].tolist()]
        quantities = [int(value) for value in clean_df[QUANTITY].tolist()]
    except (TypeError, ValueError) as error:
        raise InvalidInputError(f"The cleaned data contains a malformed value: {error}") from error
    item_ids = {name: item_id for item_id, name in enumerate(sorted(set(names)), start=1)}
    basket_keys = sorted(set(zip(dates, member_ids, strict=True)))
    basket_ids = {key: basket_id for basket_id, key in enumerate(basket_keys, start=1)}
    lines = [
        (basket_ids[(basket_date, member_id)], item_ids[name], quantity)
        for member_id, basket_date, name, quantity in zip(
            member_ids, dates, names, quantities, strict=True
        )
    ]
    return _ImportRows(
        members=[(member_id,) for member_id in sorted(set(member_ids))],
        items=[(item_id, name) for name, item_id in item_ids.items()],
        baskets=[(basket_ids[key], key[1], key[0]) for key in basket_keys],
        lines=lines,
    )


def _run_parameters(info: ImportRunInfo) -> tuple[str, str, str, int, int, int, int]:
    return (
        info.source_file,
        info.source_md5,
        info.imported_at.isoformat(),
        info.raw_rows,
        info.rejected_rows,
        info.merged_duplicates,
        info.basket_lines,
    )


def _import_run_from_row(row: tuple[Any, ...]) -> ImportRun:
    run_id, source_file, md5, imported_at, raw, rejected, merged, lines = row
    info = ImportRunInfo(
        source_file=str(source_file),
        source_md5=str(md5),
        imported_at=datetime.fromisoformat(str(imported_at)),
        raw_rows=int(raw),
        rejected_rows=int(rejected),
        merged_duplicates=int(merged),
        basket_lines=int(lines),
    )
    return ImportRun(run_id=int(run_id), info=info)
