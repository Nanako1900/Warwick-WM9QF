"""The read side of the basket repository.

:class:`BasketReader` holds every query that does not change data: filtered retrieval with
paging, single baskets, the two basket iterators used to build graphs and exports, the named
query library, and the read-outs needed by the ingestion pipeline. Every value reaches SQL
through a placeholder, and ``sqlite3`` exceptions leave this module as domain exceptions.
"""

from collections.abc import Generator, Mapping
from datetime import date, datetime
from itertools import groupby
from operator import itemgetter
from typing import Any

from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError, StorageError
from basket_analytics.models import (
    Basket,
    BasketFilter,
    BasketItems,
    BasketLine,
    DataVersion,
    ImportRun,
    ImportRunInfo,
    MemberItems,
    QueryResult,
    SqlValue,
)
from basket_analytics.storage.database import DatabaseManager, translate_errors
from basket_analytics.storage.filters import build_where
from basket_analytics.storage.queries import UNLIMITED, QueryLibrary

COUNTED_TABLES = ("members", "items", "baskets", "basket_items", "import_runs")

_SELECT_LINES = """
SELECT basket_id, basket_key, member_id, basket_date, item_id, item_name, quantity
FROM v_basket_lines {where}
ORDER BY basket_date, member_id, item_name
LIMIT ? OFFSET ?
"""
_COUNT_LINES = "SELECT COUNT(*) FROM v_basket_lines {where}"
_SELECT_BASKET = "SELECT member_id, basket_date FROM baskets WHERE basket_id = ?"
_SELECT_BASKET_LINES = """
SELECT basket_id, basket_key, member_id, basket_date, item_id, item_name, quantity
FROM v_basket_lines
WHERE basket_id = ?
ORDER BY item_name
"""
_SELECT_BASKET_ITEMS = (
    "SELECT basket_id, basket_key, member_id, basket_date, item_name "
    "FROM v_basket_lines ORDER BY basket_id"
)
_SELECT_MEMBER_ITEMS = "SELECT member_id, item_name FROM v_basket_lines ORDER BY member_id"
_SELECT_ALL_LINES = """
SELECT basket_id, basket_key, member_id, basket_date, item_id, item_name, quantity
FROM v_basket_lines
ORDER BY basket_id, item_id
"""
_COUNT_ITEM_BASKETS = """
SELECT EXISTS (SELECT 1 FROM items WHERE item_id = ?),
       (SELECT COUNT(*) FROM basket_items WHERE item_id = ?)
"""
_COUNT_ROWS = """
SELECT (SELECT COUNT(*) FROM members),
       (SELECT COUNT(*) FROM items),
       (SELECT COUNT(*) FROM baskets),
       (SELECT COUNT(*) FROM basket_items),
       (SELECT COUNT(*) FROM import_runs)
"""
_SELECT_VERSION = "SELECT key, value FROM meta WHERE key IN ('instance_id', 'data_version')"
_SELECT_ITEM_IDS = "SELECT name, item_id FROM items ORDER BY name"
_SELECT_RECENT_RUNS = """
SELECT run_id, source_file, source_md5, imported_at, raw_rows, rejected_rows,
       merged_duplicates, basket_lines
FROM import_runs
ORDER BY run_id DESC
LIMIT ?
"""

_FIRST_COLUMN = itemgetter(0)


def find_lines_query(
    basket_filter: BasketFilter, limit: int | None, offset: int
) -> tuple[str, tuple[SqlValue, ...]]:
    """Return the statement and parameters :meth:`BasketReader.find_lines` executes.

    Public so that the query plan of exactly this statement can be inspected
    (``tests/integration/test_query_plans.py``).

    Raises:
        InvalidInputError: If ``limit`` is less than 1, ``offset`` is negative, or the
            filter is invalid.
    """
    if limit is not None and limit < 1:
        raise InvalidInputError(f"limit must be at least 1, got {limit}")
    if offset < 0:
        raise InvalidInputError(f"offset must not be negative, got {offset}")
    where = build_where(basket_filter)
    # The WHERE text is assembled from the fixed fragments in filters.py only; every value
    # is in the parameter list.
    sql = _SELECT_LINES.format(where=where.sql)
    return sql, (*where.parameters, UNLIMITED if limit is None else limit, offset)


def line_from_row(row: tuple[Any, ...]) -> BasketLine:
    """Build a :class:`BasketLine` from the ``v_basket_lines`` columns in its field order."""
    basket_id, basket_key, member_id, basket_date, item_id, item_name, quantity = row
    return BasketLine(
        basket_id=int(basket_id),
        basket_key=str(basket_key),
        member_id=int(member_id),
        basket_date=date.fromisoformat(basket_date),
        item_id=int(item_id),
        item_name=str(item_name),
        quantity=int(quantity),
    )


class BasketReader:
    """Read-only access to the basket database."""

    def __init__(self, database: DatabaseManager) -> None:
        """Create a reader on top of a database manager.

        Args:
            database: Supplies connections; reads fail with a clear :class:`StorageError`
                until the database has been created by an import.
        """
        self._database = database
        self._queries = QueryLibrary()

    def find_lines(
        self, basket_filter: BasketFilter, limit: int | None = None, offset: int = 0
    ) -> list[BasketLine]:
        """Return the basket lines matching ``basket_filter``, one page at a time.

        Lines are ordered by date, member and item, so pages never overlap or skip lines.
        The filter semantics are those of :class:`~basket_analytics.models.BasketFilter`.

        Args:
            basket_filter: The criteria; an empty filter matches every line.
            limit: Maximum number of lines to return; ``None`` returns all of them.
            offset: Number of matching lines to skip first.

        Raises:
            InvalidInputError: If the page or the filter is invalid.
            StorageError: If the database cannot be read.
        """
        sql, parameters = find_lines_query(basket_filter, limit, offset)
        with translate_errors("Searching basket lines"), self._database.connection() as db:
            rows = db.execute(sql, parameters).fetchall()
        return [line_from_row(row) for row in rows]

    def count_lines(self, basket_filter: BasketFilter) -> int:
        """Return the number of basket lines matching ``basket_filter``.

        Raises:
            InvalidInputError: If the filter is invalid.
            StorageError: If the database cannot be read.
        """
        where = build_where(basket_filter)
        sql = _COUNT_LINES.format(where=where.sql)  # fixed fragments only, as above
        with translate_errors("Counting basket lines"), self._database.connection() as db:
            return int(db.execute(sql, where.parameters).fetchone()[0])

    def get_basket(self, basket_id: int) -> Basket:
        """Return one basket with its lines in item order.

        Raises:
            RecordNotFoundError: If there is no basket ``basket_id``.
            StorageError: If the database cannot be read.
        """
        with translate_errors(f"Reading basket {basket_id}"), self._database.connection() as db:
            header = db.execute(_SELECT_BASKET, (basket_id,)).fetchone()
            rows = db.execute(_SELECT_BASKET_LINES, (basket_id,)).fetchall()
        if header is None:
            raise RecordNotFoundError(f"There is no basket {basket_id}.")
        member_id, basket_date = header
        return Basket(
            basket_id=basket_id,
            member_id=int(member_id),
            basket_date=date.fromisoformat(basket_date),
            lines=tuple(line_from_row(row) for row in rows),
        )

    def iter_baskets(self) -> Generator[BasketItems, None, None]:
        """Yield every basket with its set of distinct item names, in basket order.

        A generator: rows are read from one open connection as they are needed, so the
        whole dataset is never held in memory. The connection closes when the generator
        is exhausted or closed.

        Raises:
            StorageError: If the database cannot be read (on the first ``next``).
        """
        with translate_errors("Reading baskets"), self._database.connection() as db:
            for _, group in groupby(db.execute(_SELECT_BASKET_ITEMS), key=_FIRST_COLUMN):
                rows = list(group)
                basket_id, basket_key, member_id, basket_date, _ = rows[0]
                yield BasketItems(
                    basket_id=int(basket_id),
                    basket_key=str(basket_key),
                    member_id=int(member_id),
                    basket_date=date.fromisoformat(basket_date),
                    items=frozenset(str(row[-1]) for row in rows),
                )

    def iter_member_items(self) -> Generator[MemberItems, None, None]:
        """Yield every member with the distinct items bought in any of their baskets.

        This is the member-level counterpart of :meth:`iter_baskets` (FR-4.15), in member
        order, with the same streaming behaviour.

        Raises:
            StorageError: If the database cannot be read (on the first ``next``).
        """
        with translate_errors("Reading member items"), self._database.connection() as db:
            for member_id, group in groupby(db.execute(_SELECT_MEMBER_ITEMS), key=_FIRST_COLUMN):
                yield MemberItems(int(member_id), frozenset(str(row[1]) for row in group))

    def iter_basket_lines(self) -> Generator[BasketLine, None, None]:
        """Yield every basket line, with its quantity, in (basket_id, item_id) order.

        Streams from one open connection like :meth:`iter_baskets`, for consumers that need
        quantities or item identifiers rather than item-name sets.

        Raises:
            StorageError: If the database cannot be read (on the first ``next``).
        """
        with translate_errors("Reading basket lines"), self._database.connection() as db:
            for row in db.execute(_SELECT_ALL_LINES):
                yield line_from_row(row)

    def count_baskets_with_item(self, item_id: int) -> int:
        """Return how many baskets contain the item, e.g. to show what a rename affects.

        Raises:
            RecordNotFoundError: If there is no item ``item_id``.
            StorageError: If the database cannot be read.
        """
        action = f"Counting baskets with item {item_id}"
        with translate_errors(action), self._database.connection() as db:
            exists, baskets = db.execute(_COUNT_ITEM_BASKETS, (item_id, item_id)).fetchone()
        if not exists:
            raise RecordNotFoundError(f"There is no item {item_id}.")
        return int(baskets)

    def item_ids(self) -> dict[str, int]:
        """Return every item of the ``items`` table, its name mapped to its identifier.

        Items are in name order and include those no basket contains any more: items are
        master data, so the user can still choose them when adding a line, and
        an item has to be chosen by name before it can be renamed (FR-3.11).

        Raises:
            StorageError: If the database cannot be read.
        """
        with translate_errors("Reading the item list"), self._database.connection() as db:
            rows = db.execute(_SELECT_ITEM_IDS).fetchall()
        return {str(name): int(item_id) for name, item_id in rows}

    def run_named(self, query_id: str, params: Mapping[str, SqlValue] | None = None) -> QueryResult:
        """Run a query from the :class:`QueryLibrary` and return its columns and rows.

        Args:
            query_id: ``"Q01"`` to ``"Q14"``.
            params: A value for every parameter the query declares, and nothing else.

        Raises:
            InvalidInputError: If the query does not exist or the parameters do not match.
            StorageError: If the database cannot be read.
        """
        query = self._queries.get(query_id)
        bound = query.bind(params)
        with translate_errors(f"Running query {query_id}"), self._database.connection() as db:
            cursor = db.execute(query.sql, bound)
            rows = cursor.fetchall()
        columns = tuple(str(description[0]) for description in cursor.description)
        return QueryResult(columns, tuple(tuple(row) for row in rows))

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
