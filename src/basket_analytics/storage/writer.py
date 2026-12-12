"""The write side of the basket repository.

:class:`BasketWriter` holds the bulk import and every create, update and delete operation.
Each method runs in one transaction, so a failure leaves the database as it was; the data
version is maintained by triggers in the same transaction. Values typed by a user
are checked with :class:`~basket_analytics.validation.InputValidator` before any SQL runs.
"""

import sqlite3
from dataclasses import dataclass
from datetime import date

import pandas as pd

from basket_analytics.exceptions import (
    InvalidInputError,
    RecordConflictError,
    RecordNotFoundError,
    StorageError,
)
from basket_analytics.ingestion.cleaner import (
    BASKET_DATE,
    CLEAN_COLUMNS,
    ITEM_NAME,
    MEMBER_ID,
    QUANTITY,
)
from basket_analytics.models import BasketLine, ImportRun, ImportRunInfo
from basket_analytics.storage.database import DatabaseManager, translate_errors
from basket_analytics.storage.reader import line_from_row
from basket_analytics.validation import MAX_QUANTITY, InputValidator

DEFAULT_QUANTITY = 1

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

# ON CONFLICT ... DO NOTHING ignores only the uniqueness conflict; INSERT OR IGNORE would
# also swallow CHECK and foreign-key violations.
_ENSURE_MEMBER = "INSERT INTO members (member_id) VALUES (?) ON CONFLICT (member_id) DO NOTHING"
_ENSURE_ITEM = "INSERT INTO items (name) VALUES (?) ON CONFLICT (name) DO NOTHING"
_ENSURE_BASKET = """
INSERT INTO baskets (member_id, basket_date) VALUES (?, ?)
ON CONFLICT (member_id, basket_date) DO NOTHING
"""
_SELECT_BASKET_ID = "SELECT basket_id FROM baskets WHERE member_id = ? AND basket_date = ?"
_SELECT_ITEM_ID = "SELECT item_id FROM items WHERE name = ?"
_ADD_TO_LINE = """
INSERT INTO basket_items (basket_id, item_id, quantity) VALUES (?, ?, ?)
ON CONFLICT (basket_id, item_id) DO UPDATE SET quantity = quantity + excluded.quantity
"""
_SELECT_LINE = """
SELECT basket_id, basket_key, member_id, basket_date, item_id, item_name, quantity
FROM v_basket_lines
WHERE basket_id = ? AND item_id = ?
"""
_SELECT_QUANTITY = "SELECT quantity FROM basket_items WHERE basket_id = ? AND item_id = ?"
_UPDATE_QUANTITY = "UPDATE basket_items SET quantity = ? WHERE basket_id = ? AND item_id = ?"
_DELETE_LINE = "DELETE FROM basket_items WHERE basket_id = ? AND item_id = ?"
_DELETE_BASKET_IF_EMPTY = """
DELETE FROM baskets
WHERE basket_id = ? AND NOT EXISTS (SELECT 1 FROM basket_items WHERE basket_id = ?)
"""
_DELETE_BASKET = "DELETE FROM baskets WHERE basket_id = ?"
_RENAME_ITEM = "UPDATE items SET name = ? WHERE item_id = ?"

_VALIDATOR = InputValidator()


@dataclass(frozen=True)
class _ImportRows:
    """Parameter rows for the four data tables, with deterministic surrogate keys."""

    members: list[tuple[int]]
    items: list[tuple[int, str]]
    baskets: list[tuple[int, int, str]]
    lines: list[tuple[int, int, int]]


class BasketWriter:
    """Bulk import, create, update and delete operations on the basket database."""

    def __init__(self, database: DatabaseManager) -> None:
        """Create a writer on top of a database manager.

        Args:
            database: Supplies transactions; the schema must already exist.
        """
        self._database = database

    def replace_all(self, clean_df: pd.DataFrame, run_info: ImportRunInfo) -> ImportRun:
        """Replace all basket data with ``clean_df`` and record the import, atomically.

        In one transaction the database file and its schema are created or brought up to
        date (:meth:`DatabaseManager.replacing`), the four data tables are emptied and
        refilled and one row is added to ``import_runs``; if anything fails, the database is
        left exactly as it was. Item and basket identifiers are assigned in sorted order (items
        by name, baskets by date then member), so importing the same data twice gives
        identical tables. ``ANALYZE`` runs after the commit. The database file itself is never
        replaced, so ``instance_id`` survives; manual edits made since the last import are
        lost.

        Every check of ``clean_df`` and ``run_info`` guards against a fault of the program,
        not of the user: the cleaner writes every column, as whole numbers and text the
        schema accepts, and the pipeline counts the lines. Each failure is therefore a
        :class:`StorageError`, recorded in the activity log with its traceback.

        Args:
            clean_df: Cleaned basket lines with the columns of ``CLEAN_COLUMNS``.
            run_info: What is being imported; ``basket_lines`` must equal ``len(clean_df)``.

        Returns:
            The stored import record, with its ``run_id``.

        Raises:
            StorageError: If ``clean_df`` lacks a column, holds a malformed value or a line
                the database's constraints refuse, ``run_info`` does not match it, or the
                database cannot be written (or was made by a newer version of the program).
        """
        rows = _rows_from_frame(clean_df)
        if run_info.basket_lines != len(rows.lines):
            raise StorageError(
                f"run_info.basket_lines is {run_info.basket_lines} but the data has "
                f"{len(rows.lines)} lines"
            )
        with (
            translate_errors("Importing the cleaned data", conflict=StorageError),
            self._database.replacing() as db,
        ):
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

    def add_line(
        self,
        member_id: int,
        basket_date: date,
        item_name: str,
        quantity: int = DEFAULT_QUANTITY,
    ) -> BasketLine:
        """Add ``quantity`` of an item to a member's basket for a day.

        The member, the item and the basket are created if they do not exist yet. If the
        basket already holds the item, the quantities are added together, as long as the total
        stays within :data:`~basket_analytics.validation.MAX_QUANTITY`.

        Args:
            member_id: A positive member number.
            basket_date: The day of the basket, from
                :data:`~basket_analytics.validation.MIN_BASKET_DATE` to today.
            item_name: The item; normalised (trimmed, single spaces, lower case) first.
            quantity: How many to add, at least 1.

        Returns:
            The stored line, with its total quantity.

        Raises:
            InvalidInputError: If a value is not valid, or the line would hold more than
                :data:`~basket_analytics.validation.MAX_QUANTITY`.
            StorageError: If the database does not exist or cannot be written.
        """
        member = _VALIDATOR.validate_member_id(member_id)
        day = _VALIDATOR.validate_basket_date(basket_date).isoformat()
        name = _VALIDATOR.validate_item_name(item_name)
        amount = _VALIDATOR.validate_quantity(quantity)
        with translate_errors("Adding a basket line"), self._database.transaction() as db:
            db.execute(_ENSURE_MEMBER, (member,))
            db.execute(_ENSURE_BASKET, (member, day))
            basket_id = db.execute(_SELECT_BASKET_ID, (member, day)).fetchone()[0]
            item_id = _ensure_item(db, name)
            _refuse_overfull_line(db, basket_id, item_id, name, amount)
            db.execute(_ADD_TO_LINE, (basket_id, item_id, amount))
            return line_from_row(db.execute(_SELECT_LINE, (basket_id, item_id)).fetchone())

    def update_quantity(self, basket_id: int, item_id: int, quantity: int) -> None:
        """Set the quantity of one basket line; to remove a line, delete it instead.

        Raises:
            InvalidInputError: If ``quantity`` is not from 1 to
                :data:`~basket_analytics.validation.MAX_QUANTITY`.
            RecordNotFoundError: If the basket has no such item.
            StorageError: If the database cannot be written.
        """
        amount = _VALIDATOR.validate_quantity(quantity)
        with translate_errors("Updating a quantity"), self._database.transaction() as db:
            if db.execute(_UPDATE_QUANTITY, (amount, basket_id, item_id)).rowcount == 0:
                raise _missing_line(basket_id, item_id)

    def replace_line_item(self, basket_id: int, item_id: int, new_item_name: str) -> BasketLine:
        """Change the item of one basket line, to correct a single wrong entry (FR-3.11).

        Only this line changes; other baskets with the old item are untouched. The new item
        is created if it does not exist. If the basket already holds the new item, the two
        quantities are merged into one line, as long as the total stays within
        :data:`~basket_analytics.validation.MAX_QUANTITY`.

        Returns:
            The line now holding the new item.

        Raises:
            InvalidInputError: If the new name is not valid, or the merged line would hold
                more than :data:`~basket_analytics.validation.MAX_QUANTITY`.
            RecordNotFoundError: If the basket has no item ``item_id``.
            StorageError: If the database cannot be written.
        """
        name = _VALIDATOR.validate_item_name(new_item_name)
        with translate_errors("Replacing a line's item"), self._database.transaction() as db:
            row = db.execute(_SELECT_QUANTITY, (basket_id, item_id)).fetchone()
            if row is None:
                raise _missing_line(basket_id, item_id)
            new_item_id = _ensure_item(db, name)
            if new_item_id != item_id:
                _refuse_overfull_line(db, basket_id, new_item_id, name, row[0])
                db.execute(_DELETE_LINE, (basket_id, item_id))
                db.execute(_ADD_TO_LINE, (basket_id, new_item_id, row[0]))
            return line_from_row(db.execute(_SELECT_LINE, (basket_id, new_item_id)).fetchone())

    def rename_item(self, item_id: int, new_name: str) -> str:
        """Rename an item everywhere: every basket containing it changes (FR-3.11).

        Use :meth:`~basket_analytics.storage.reader.BasketReader.count_baskets_with_item`
        to show how many baskets are affected before asking for confirmation.

        Returns:
            The normalised new name.

        Raises:
            InvalidInputError: If the new name is not valid.
            RecordConflictError: If another item already has that name.
            RecordNotFoundError: If there is no item ``item_id``.
            StorageError: If the database cannot be written.
        """
        name = _VALIDATOR.validate_item_name(new_name)
        with translate_errors(f"Renaming item {item_id}"), self._database.transaction() as db:
            holder = db.execute(_SELECT_ITEM_ID, (name,)).fetchone()
            if holder is not None and holder[0] != item_id:
                raise RecordConflictError(f"Another item (item {holder[0]}) is called {name!r}.")
            if db.execute(_RENAME_ITEM, (name, item_id)).rowcount == 0:
                raise RecordNotFoundError(f"There is no item {item_id}.")
        return name

    def delete_line(self, basket_id: int, item_id: int) -> bool:
        """Delete one basket line, and the basket too if that was its last line.

        Returns:
            Whether the basket was deleted because it became empty.

        Raises:
            RecordNotFoundError: If the basket has no item ``item_id``.
            StorageError: If the database cannot be written.
        """
        with translate_errors("Deleting a basket line"), self._database.transaction() as db:
            if db.execute(_DELETE_LINE, (basket_id, item_id)).rowcount == 0:
                raise _missing_line(basket_id, item_id)
            emptied = db.execute(_DELETE_BASKET_IF_EMPTY, (basket_id, basket_id)).rowcount
        return emptied > 0

    def delete_basket(self, basket_id: int) -> None:
        """Delete a basket and, through the foreign-key cascade, all of its lines.

        The member and the items stay: they are master data.

        Raises:
            RecordNotFoundError: If there is no basket ``basket_id``.
            StorageError: If the database cannot be written.
        """
        with translate_errors(f"Deleting basket {basket_id}"), self._database.transaction() as db:
            if db.execute(_DELETE_BASKET, (basket_id,)).rowcount == 0:
                raise RecordNotFoundError(f"There is no basket {basket_id}.")


def _ensure_item(db: sqlite3.Connection, name: str) -> int:
    """Return the identifier of the item called ``name``, creating the item if needed."""
    db.execute(_ENSURE_ITEM, (name,))
    return int(db.execute(_SELECT_ITEM_ID, (name,)).fetchone()[0])


def _refuse_overfull_line(
    db: sqlite3.Connection, basket_id: int, item_id: int, name: str, adding: int
) -> None:
    """Refuse to add ``adding`` units to a line if it would then hold more than the limit.

    The database's ``CHECK`` constraint would refuse it too, but its message only quotes the
    constraint; this one says what the line holds and what the limit is.
    """
    row = db.execute(_SELECT_QUANTITY, (basket_id, item_id)).fetchone()
    held = 0 if row is None else int(row[0])
    if held + adding > MAX_QUANTITY:
        raise InvalidInputError(
            f"Basket {basket_id} already holds {held:,} of {name!r}; adding {adding:,} would make "
            f"{held + adding:,}, but one basket line may hold at most {MAX_QUANTITY:,}."
        )


def _missing_line(basket_id: int, item_id: int) -> RecordNotFoundError:
    return RecordNotFoundError(f"Basket {basket_id} has no item {item_id}.")


def _rows_from_frame(clean_df: pd.DataFrame) -> _ImportRows:
    missing = [column for column in CLEAN_COLUMNS if column not in clean_df.columns]
    if missing:
        names = ", ".join(repr(column) for column in missing)
        raise StorageError(f"The cleaned data lacks the column(s) {names}.")
    try:
        # tolist() yields plain Python values; sqlite3 cannot bind numpy scalars.
        member_ids = [int(value) for value in clean_df[MEMBER_ID].tolist()]
        dates = [str(value) for value in clean_df[BASKET_DATE].tolist()]
        names = [str(value) for value in clean_df[ITEM_NAME].tolist()]
        quantities = [int(value) for value in clean_df[QUANTITY].tolist()]
    except (TypeError, ValueError) as error:
        raise StorageError(f"The cleaned data contains a malformed value: {error}") from error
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
