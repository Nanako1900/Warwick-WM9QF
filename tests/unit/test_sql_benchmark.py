"""Tests for the database timing experiments of the benchmark (FR-3.14).

``tiny_clean.csv`` has four baskets: member 1 on 2015-01-05 (bread, butter, milk) and
2015-01-12 (bread, eggs, milk), member 2 on 2015-01-05 (bread, butter, jam, milk) and member 3
on 2015-07-21 (eggs). Member 1 has the most baskets; bread and milk tie at three baskets and
bread comes first by name; the 31 days from 2015-01-05 hold every basket but member 3's.
"""

import sqlite3
from dataclasses import fields
from typing import Any

import pytest

from basket_analytics.exceptions import InvalidInputError, StorageError
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.sql_benchmark import (
    LOOKUP_STATEMENTS,
    LOOKUPS,
    LookupTiming,
    PairQueryTiming,
    SqlBenchmark,
)


def test_lookup_timing_fields():
    assert [field.name for field in fields(LookupTiming)] == [
        "lookup",
        "parameter",
        "rows",
        "indexed_seconds",
        "unindexed_seconds",
        "indexed_plan",
        "unindexed_plan",
    ]
    assert LOOKUPS == ("member", "date range", "item")


def test_each_lookup_finds_the_same_rows_with_and_without_its_index(loaded_db: DatabaseManager):
    timings = SqlBenchmark(loaded_db, repeats=2).time_lookups()

    assert [(timing.lookup, timing.parameter, timing.rows) for timing in timings] == [
        ("member", "1", 6),
        ("date range", "2015-01-05 to 2015-02-04", 10),
        ("item", "bread", 3),
    ]
    assert all(t.indexed_seconds >= 0 and t.unindexed_seconds >= 0 for t in timings)


def test_the_unindexed_variant_never_uses_the_index_and_both_plans_are_recorded(
    loaded_db: DatabaseManager,
):
    # Whether the planner uses an index on a table of four baskets is a cost decision that
    # differs between SQLite versions (3.53 scans for the date range), so only what holds on
    # every version is checked here; tests/integration/test_query_plans.py checks the indexed
    # plans on the real data.
    for timing in SqlBenchmark(loaded_db, repeats=1).time_lookups():
        assert timing.indexed_plan.startswith(("SEARCH", "SCAN"))
        assert timing.unindexed_plan.startswith("SCAN")
        assert "INDEX" not in timing.unindexed_plan


def test_pair_query_counts_every_pair_and_returns_the_heaviest(loaded_db: DatabaseManager):
    timing = SqlBenchmark(loaded_db, repeats=2).time_pair_query(k=2)

    assert [field.name for field in fields(PairQueryTiming)] == [
        "basket_lines",
        "pairs",
        "top",
        "seconds",
    ]
    # Eight distinct pairs; bread-milk is in all three multi-item baskets, then bread-butter,
    # butter-milk at two each (bread-butter first by name).
    assert (timing.basket_lines, timing.pairs) == (11, 8)
    assert timing.top == (("bread", "milk", 3), ("bread", "butter", 2))
    assert timing.seconds >= 0


def test_an_empty_database_has_nothing_to_measure(tmp_db: DatabaseManager):
    with pytest.raises(StorageError, match="no basket data"):
        SqlBenchmark(tmp_db, repeats=1).time_lookups()


@pytest.mark.parametrize("repeats", [0, -1])
def test_repeats_must_be_at_least_one(loaded_db: DatabaseManager, repeats: int):
    with pytest.raises(InvalidInputError, match="Repeats"):
        SqlBenchmark(loaded_db, repeats=repeats)


def test_k_must_not_be_negative(loaded_db: DatabaseManager):
    with pytest.raises(InvalidInputError, match="k"):
        SqlBenchmark(loaded_db, repeats=1).time_pair_query(k=-1)
    with pytest.raises(InvalidInputError, match="k"):
        SqlBenchmark(loaded_db, repeats=1).explain_pair_query(k=-1)


def test_the_statements_of_every_lookup_are_published_for_the_evidence():
    assert tuple(LOOKUP_STATEMENTS) == LOOKUPS
    for statements in LOOKUP_STATEMENTS.values():
        assert statements.indexed.lstrip().startswith("SELECT")
        assert statements.unindexed.lstrip().startswith("SELECT")
        assert statements.indexed != statements.unindexed


def test_the_pair_query_plan_shows_the_self_join_and_its_grouping(loaded_db: DatabaseManager):
    plan = SqlBenchmark(loaded_db, repeats=1).explain_pair_query(k=2)

    assert "SCAN" in plan
    assert "USE TEMP B-TREE FOR GROUP BY" in plan


class FirstRowLostCursor(sqlite3.Cursor):
    """A cursor that loses the first row of its result."""

    def fetchall(self) -> list[Any]:
        return super().fetchall()[1:]


class LosesARowWithoutTheDateIndex(sqlite3.Connection):
    """A faulty connection: the date-range lookup without its index comes back one row short.

    Only Python's ``sqlite3`` API is involved (a connection ``factory`` and a cursor
    subclass), so the fault is the same with every SQLite version and build.
    """

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        if sql == LOOKUP_STATEMENTS["date range"].unindexed:
            return self.cursor(FirstRowLostCursor).execute(sql, parameters)
        return super().execute(sql, parameters)


def test_rows_that_differ_with_and_without_an_index_are_reported(loaded_db: DatabaseManager):
    def connect(target: str, **options: Any) -> sqlite3.Connection:
        return sqlite3.connect(target, factory=LosesARowWithoutTheDateIndex, **options)

    faulty = DatabaseManager(loaded_db.path, connector=connect)

    with pytest.raises(StorageError, match=r"date range lookup .* 10 rows .* but 9"):
        SqlBenchmark(faulty, repeats=1).time_lookups()
