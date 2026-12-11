"""Timing of the database experiments of docs/03 §9 (FR-3.14).

:class:`SqlBenchmark` measures, on one database:

1. three lookups, each once through its index and once without it: the baskets of one member,
   the baskets of a date range and the baskets holding one item. The parameters come from the
   data: the member with the most baskets (ties to the lowest number), the 31 days from the
   earliest date, and the item in the most baskets (ties to the lowest ``item_id``, which the
   import assigns in name order). Both variants must return the same rows; a difference means
   a damaged index and is reported as an error;
2. the item-pair self-join Q08 of the :class:`~basket_analytics.storage.queries.QueryLibrary`,
   with the number of distinct pairs it finds.

How the index is switched off differs between the lookups, because ``NOT INDEXED`` does not
work on every table:

- ``baskets`` is an ordinary rowid table: ``FROM baskets AS b NOT INDEXED`` makes SQLite scan
  it (plan ``SCAN b``). Writing the comparison as ``+b.basket_date`` instead is not enough for
  the date range: SQLite then scans the date index itself (``SCAN b USING COVERING INDEX``).
- ``basket_items`` is a ``WITHOUT ROWID`` table. There ``NOT INDEXED`` has no effect and the
  plan still reads ``SEARCH bi USING INDEX idx_basket_items_item``, so the item lookup writes
  ``+bi.item_id``: the unary ``+`` makes the column an expression no index can serve, and the
  plan becomes ``SCAN bi``.

The member and date lookups join ``basket_items`` with ``CROSS JOIN``, which keeps
``baskets`` as the outer table in both variants, so only the access to ``baskets`` differs.

Lookups report the median of ``repeats`` runs, as docs/03 §9 asks; Q08 reports the best run,
the same statistic as the in-memory graph it is compared with. Every run fetches all rows.
"""

import sqlite3
import statistics
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType
from typing import Any

from basket_analytics.exceptions import InvalidInputError, StorageError
from basket_analytics.models import SqlValue
from basket_analytics.storage.console import Parameters
from basket_analytics.storage.database import DatabaseManager, translate_errors
from basket_analytics.storage.queries import UNLIMITED, QueryLibrary

LOOKUPS = ("member", "date range", "item")
"""The lookups timed by :meth:`SqlBenchmark.time_lookups`, in the order they are returned."""

PAIR_QUERY = "Q08"
DATE_RANGE_DAYS = 30
"""Days after the first date that the date-range lookup reaches, as in ``date(?, '+30 days')``."""

_BUSIEST_MEMBER = """
SELECT member_id FROM baskets
GROUP BY member_id
ORDER BY COUNT(*) DESC, member_id
LIMIT 1
"""
_FIRST_DATE = "SELECT MIN(basket_date) FROM baskets"
_COMMONEST_ITEM = """
SELECT bi.item_id, i.name
FROM basket_items AS bi JOIN items AS i ON i.item_id = bi.item_id
GROUP BY bi.item_id
ORDER BY COUNT(*) DESC, bi.item_id
LIMIT 1
"""
_MEMBER_INDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM baskets AS b CROSS JOIN basket_items AS bi ON bi.basket_id = b.basket_id
WHERE b.member_id = ?
"""
_MEMBER_UNINDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM baskets AS b NOT INDEXED CROSS JOIN basket_items AS bi ON bi.basket_id = b.basket_id
WHERE b.member_id = ?
"""
_DATE_INDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM baskets AS b CROSS JOIN basket_items AS bi ON bi.basket_id = b.basket_id
WHERE b.basket_date BETWEEN ? AND date(?, '+30 days')
"""
_DATE_UNINDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM baskets AS b NOT INDEXED CROSS JOIN basket_items AS bi ON bi.basket_id = b.basket_id
WHERE b.basket_date BETWEEN ? AND date(?, '+30 days')
"""
_ITEM_INDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM basket_items AS bi
WHERE bi.item_id = ?
"""
_ITEM_UNINDEXED = """
SELECT bi.basket_id, bi.item_id, bi.quantity
FROM basket_items AS bi
WHERE +bi.item_id = ?
"""
_COUNT_LINES = "SELECT COUNT(*) FROM basket_items"
_COUNT_ROWS_OF = "SELECT COUNT(*) FROM ({query})"
_EXPLAIN_QUERY_PLAN = "EXPLAIN QUERY PLAN "
_PLAN_SEPARATOR = "; "


@dataclass(frozen=True)
class LookupTiming:
    """One lookup timed with and without its index.

    Attributes:
        lookup: One of :data:`LOOKUPS`.
        parameter: The value looked up, as text: a member number, ``"<first> to <last>"``
            dates, or an item name.
        rows: Basket lines found, the same number with and without the index.
        indexed_seconds: Median time with the index.
        unindexed_seconds: Median time without it.
        indexed_plan: The ``EXPLAIN QUERY PLAN`` steps with the index, joined by ``"; "``.
        unindexed_plan: The plan steps without it.
    """

    lookup: str
    parameter: str
    rows: int
    indexed_seconds: float
    unindexed_seconds: float
    indexed_plan: str
    unindexed_plan: str


@dataclass(frozen=True)
class PairQueryTiming:
    """The item-pair self-join Q08 on one database.

    Attributes:
        basket_lines: Rows of ``basket_items``, the input of the self-join.
        pairs: Distinct item pairs, the rows Q08 returns without a limit.
        top: The first k rows of Q08: two item names and the baskets holding both.
        seconds: Best time of Q08 with ``n = k``, fetching every row.
    """

    basket_lines: int
    pairs: int
    top: tuple[tuple[str, str, int], ...]
    seconds: float


@dataclass(frozen=True)
class LookupStatements:
    """The SQL of one lookup, with and without its index; both bind the same parameters."""

    indexed: str
    unindexed: str


LOOKUP_STATEMENTS: Mapping[str, LookupStatements] = MappingProxyType(
    dict(
        zip(
            LOOKUPS,
            (
                LookupStatements(_MEMBER_INDEXED, _MEMBER_UNINDEXED),
                LookupStatements(_DATE_INDEXED, _DATE_UNINDEXED),
                LookupStatements(_ITEM_INDEXED, _ITEM_UNINDEXED),
            ),
            strict=True,
        )
    )
)
"""The exact statements :meth:`SqlBenchmark.time_lookups` times, by lookup, for the evidence."""


@dataclass(frozen=True)
class _Lookup:
    """One lookup to time: its name, its parameter as text and as values, and its SQL."""

    name: str
    parameter: str
    values: tuple[SqlValue, ...]
    statements: LookupStatements


class SqlBenchmark:
    """Times lookups and the item-pair query on one database (docs/03 §9)."""

    def __init__(self, database: DatabaseManager, repeats: int = 3) -> None:
        """Create the benchmark; nothing is read until a measurement runs.

        Args:
            database: The database to measure.
            repeats: Runs of each statement; at least 1.

        Raises:
            InvalidInputError: If ``repeats`` is below 1.
        """
        if repeats < 1:
            raise InvalidInputError(f"Repeats must be at least 1, got {repeats}.")
        self._database = database
        self._repeats = repeats
        self._queries = QueryLibrary()

    def time_lookups(self) -> list[LookupTiming]:
        """Time each lookup of :data:`LOOKUPS` with and without its index.

        Raises:
            StorageError: If the database holds no basket data, the two variants of a lookup
                return different rows, or the database cannot be read.
        """
        with translate_errors("Timing the lookups"), self._database.connection() as db:
            return [self._time_lookup(db, lookup) for lookup in _lookups(db)]

    def time_pair_query(self, k: int) -> PairQueryTiming:
        """Time Q08 with ``n = k`` and count the pairs it finds without a limit.

        Raises:
            InvalidInputError: If ``k`` is negative.
            StorageError: If the database cannot be read.
        """
        _check_k(k)
        query = self._queries.get(PAIR_QUERY)
        # The statement comes from the query library; only its own placeholder is bound.
        count_all = _COUNT_ROWS_OF.format(query=query.sql)
        with translate_errors("Timing the item-pair query"), self._database.connection() as db:
            times, rows = _timed_runs(db, query.sql, query.bind({"n": k}), self._repeats)
            lines = int(db.execute(_COUNT_LINES).fetchone()[0])
            pairs = int(db.execute(count_all, query.bind({"n": UNLIMITED})).fetchone()[0])
        top = tuple((str(first), str(second), int(together)) for first, second, together in rows)
        return PairQueryTiming(lines, pairs, top, min(times))

    def explain_pair_query(self, k: int) -> str:
        """The query plan of Q08 with ``n = k``: each step's ``detail``, joined by ``"; "``.

        Raises:
            InvalidInputError: If ``k`` is negative.
            StorageError: If the database cannot be read.
        """
        _check_k(k)
        query = self._queries.get(PAIR_QUERY)
        with translate_errors("Explaining the item-pair query"), self._database.connection() as db:
            return _plan(db, query.sql, query.bind({"n": k}))

    def _time_lookup(self, db: sqlite3.Connection, lookup: _Lookup) -> LookupTiming:
        sql = lookup.statements
        indexed_times, indexed = _timed_runs(db, sql.indexed, lookup.values, self._repeats)
        unindexed_times, unindexed = _timed_runs(db, sql.unindexed, lookup.values, self._repeats)
        if sorted(indexed) != sorted(unindexed):
            raise StorageError(
                f"The {lookup.name} lookup for {lookup.parameter} found {len(indexed)} rows "
                f"through its index but {len(unindexed)} without it, or different rows: an "
                "index may be damaged. Import the data again to rebuild it."
            )
        return LookupTiming(
            lookup=lookup.name,
            parameter=lookup.parameter,
            rows=len(indexed),
            indexed_seconds=statistics.median(indexed_times),
            unindexed_seconds=statistics.median(unindexed_times),
            indexed_plan=_plan(db, sql.indexed, lookup.values),
            unindexed_plan=_plan(db, sql.unindexed, lookup.values),
        )


def _lookups(db: sqlite3.Connection) -> list[_Lookup]:
    """The three lookups with their parameters chosen from the data, in :data:`LOOKUPS` order.

    Raises:
        StorageError: If the database holds no basket data.
    """
    member = db.execute(_BUSIEST_MEMBER).fetchone()
    item = db.execute(_COMMONEST_ITEM).fetchone()
    if member is None or item is None:
        raise StorageError("The database has no basket data to time the lookups on.")
    first = str(db.execute(_FIRST_DATE).fetchone()[0])
    last = date.fromisoformat(first) + timedelta(days=DATE_RANGE_DAYS)
    member_id, (item_id, item_name) = int(member[0]), item
    parameters: list[tuple[str, tuple[SqlValue, ...]]] = [
        (str(member_id), (member_id,)),
        (f"{first} to {last.isoformat()}", (first, first)),
        (str(item_name), (int(item_id),)),
    ]
    return [
        _Lookup(name, text, values, LOOKUP_STATEMENTS[name])
        for name, (text, values) in zip(LOOKUPS, parameters, strict=True)
    ]


def _check_k(k: int) -> None:
    if k < 0:
        raise InvalidInputError(f"k (number of pairs) must be 0 or more, got {k}.")


def _timed_runs(
    db: sqlite3.Connection, sql: str, params: Parameters, repeats: int
) -> tuple[list[float], list[Any]]:
    """Run ``sql`` ``repeats`` times, fetching every row; return the times and the last rows."""
    times: list[float] = []
    rows: list[Any] = []
    for _ in range(repeats):
        start = time.perf_counter()
        rows = db.execute(sql, params).fetchall()
        times.append(time.perf_counter() - start)
    return times, rows


def _plan(db: sqlite3.Connection, sql: str, params: Parameters) -> str:
    """The ``detail`` of every step of the statement's query plan, joined by ``"; "``."""
    steps = db.execute(_EXPLAIN_QUERY_PLAN + sql, params).fetchall()
    return _PLAN_SEPARATOR.join(str(step[-1]) for step in steps)
