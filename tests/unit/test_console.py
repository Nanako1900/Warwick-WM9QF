"""Tests for SqlConsole: what it runs and how (FR-6.3).

Reading queries work, the row cap, the time limit, SQLite's message kept on an error, named
queries, query plans and the connection life cycle. Statements that must be refused are in
``test_console_refusals.py``.
"""

import math
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.support.console import ROW_LIMIT, TIMEOUT_SECS, snapshot

from basket_analytics.exceptions import InvalidInputError, QueryError, StorageError
from basket_analytics.models import ConsoleResult, SqlValue
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import UNLIMITED, NamedQuery, QueryLibrary
from basket_analytics.storage.repository import BasketRepository

SHORT_TIMEOUT_SECS = 0.3
# The time limit is checked every 1,000 virtual-machine instructions, i.e. within
# microseconds; the grace only absorbs a slow or busy test machine.
TIMEOUT_GRACE_SECS = 1.5
ENDLESS_COUNT = (
    "WITH RECURSIVE forever(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM forever) "
    "SELECT COUNT(*) FROM forever"
)
ENDLESS_ROWS = (
    "WITH RECURSIVE forever(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM forever) "
    "SELECT x FROM forever"
)
EXAMPLE_PARAMETERS: dict[str, SqlValue] = {
    "n": UNLIMITED,
    "item": "milk",
    "min_count": 1,
    "metric": "lift",
}


@pytest.fixture
def console(loaded_db: DatabaseManager) -> SqlConsole:
    return SqlConsole(loaded_db, row_limit=ROW_LIMIT, timeout_secs=TIMEOUT_SECS)


# --------------------------------------------------------------------------- reading queries


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (
            "SELECT name FROM items ORDER BY item_id",
            [("bread",), ("butter",), ("eggs",), ("jam",), ("milk",)],
        ),
        (
            "WITH sizes AS (SELECT basket_id, COUNT(*) AS n FROM basket_items GROUP BY basket_id) "
            "SELECT n, COUNT(*) FROM sizes GROUP BY n ORDER BY n",
            [(1, 1), (3, 2), (4, 1)],
        ),
        (
            "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 5) "
            "SELECT SUM(x) FROM c",
            [(15,)],
        ),
        (
            "SELECT basket_id, RANK() OVER (ORDER BY distinct_items DESC) "
            "FROM v_basket_summary ORDER BY basket_id",
            [(1, 2), (2, 1), (3, 2), (4, 4)],
        ),
        (
            "SELECT basket_key, COUNT(*) FROM v_basket_lines GROUP BY basket_key ORDER BY 1",
            [("1_2015-01-05", 3), ("1_2015-01-12", 3), ("2_2015-01-05", 4), ("3_2015-07-21", 1)],
        ),
        (
            "SELECT upper('milk'), round(2.0 / 3, 2), strftime('%Y-%m', '2015-01-05'), "
            "date('2015-01-05', '+7 days'), coalesce(NULL, 'x'), length('bread'), abs(-3), "
            "printf('%05.1f', 3.14159), replace('a-b', '-', '+')",
            [("MILK", 0.67, "2015-01", "2015-01-12", "x", 5, 3, "003.1", "a+b")],
        ),
        (
            "SELECT name FROM sqlite_master WHERE type = 'view' ORDER BY name",
            [("v_basket_lines",), ("v_basket_summary",)],
        ),
    ],
    ids=["select", "cte", "recursive-cte", "window", "view", "built-in-functions", "schema"],
)
def test_sql_01_queries_that_read_data_work(
    console: SqlConsole, sql: str, expected: list[tuple[Any, ...]]
):
    result = console.execute(sql)

    assert isinstance(result, ConsoleResult)
    assert list(result.rows) == expected
    assert not result.truncated
    assert result.row_limit == ROW_LIMIT


def test_columns_are_the_statements_column_names(console: SqlConsole):
    result = console.execute("SELECT item_id, name AS item FROM items WHERE item_id = 5")

    assert result.columns == ("item_id", "item")
    assert result.rows == ((5, "milk"),)


def test_trailing_semicolon_and_comment_are_one_statement(console: SqlConsole):
    assert console.execute("SELECT 1; -- done").rows == ((1,),)


def test_parameters_are_bound_by_name_or_position(console: SqlConsole):
    by_name = console.execute("SELECT name FROM items WHERE item_id = :id", {"id": 5})
    by_position = console.execute("SELECT name FROM items WHERE item_id = ?", (1,))

    assert by_name.rows == (("milk",),)
    assert by_position.rows == (("bread",),)


def test_bound_values_are_never_sql(console: SqlConsole, loaded_db: DatabaseManager):
    before = snapshot(loaded_db)

    result = console.execute("SELECT name FROM items WHERE name = ?", ("'; DROP TABLE items; --",))

    assert result.rows == ()
    assert snapshot(loaded_db) == before


def query_parameters(query: NamedQuery) -> dict[str, SqlValue]:
    return {name: EXAMPLE_PARAMETERS[name] for name in query.parameters}


@pytest.mark.parametrize("query", list(QueryLibrary()), ids=lambda query: query.query_id)
def test_run_named_gives_the_repositorys_result(
    console: SqlConsole, loaded_db: DatabaseManager, query: NamedQuery
):
    params = query_parameters(query)
    expected = BasketRepository(loaded_db).run_named(query.query_id, params)

    result = console.run_named(query.query_id, params)

    assert (result.columns, result.rows) == (expected.columns, expected.rows)
    assert not result.truncated


def test_run_named_checks_the_query_and_its_parameters(console: SqlConsole):
    with pytest.raises(InvalidInputError, match="Q99"):
        console.run_named("Q99")
    with pytest.raises(InvalidInputError, match="missing"):
        console.run_named("Q02")


# --------------------------------------------------------------------------- row cap


def test_sql_05_more_rows_than_the_limit_are_cut_and_flagged(console: SqlConsole):
    result = console.execute(ENDLESS_ROWS)

    assert len(result.rows) == ROW_LIMIT
    assert result.rows[0] == (1,)
    assert result.rows[-1] == (ROW_LIMIT,)
    assert result.truncated


def test_exactly_the_limit_is_not_truncated(console: SqlConsole):
    sql = (
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < :last) "
        "SELECT x FROM c"
    )

    assert not console.execute(sql, {"last": ROW_LIMIT}).truncated
    assert console.execute(sql, {"last": ROW_LIMIT + 1}).truncated


def test_row_limit_applies_to_named_queries(loaded_db: DatabaseManager):
    console = SqlConsole(loaded_db, row_limit=2, timeout_secs=TIMEOUT_SECS)

    result = console.run_named("Q02", {"n": UNLIMITED})

    assert [row[0] for row in result.rows] == ["milk", "bread"]
    assert result.truncated
    assert result.row_limit == 2


# --------------------------------------------------------------------------- time limit


def test_sql_06_a_query_that_never_ends_is_stopped_at_the_time_limit(
    loaded_db: DatabaseManager,
):
    console = SqlConsole(loaded_db, row_limit=ROW_LIMIT, timeout_secs=SHORT_TIMEOUT_SECS)
    before = snapshot(loaded_db)
    start = time.monotonic()

    with pytest.raises(QueryError, match="interrupted") as stop:
        console.execute(ENDLESS_COUNT)

    assert time.monotonic() - start < SHORT_TIMEOUT_SECS + TIMEOUT_GRACE_SECS
    assert "time limit of 0.3 seconds" in str(stop.value)
    assert snapshot(loaded_db) == before


def test_the_time_limit_is_per_statement(loaded_db: DatabaseManager):
    console = SqlConsole(loaded_db, row_limit=ROW_LIMIT, timeout_secs=SHORT_TIMEOUT_SECS)

    with pytest.raises(QueryError, match="interrupted"):
        console.execute(ENDLESS_COUNT)

    assert console.execute("SELECT COUNT(*) FROM items").rows == ((5,),)


# --------------------------------------------------------------------------- SQLite's message


def test_sql_07_syntax_error_keeps_sqlites_message(console: SqlConsole):
    with pytest.raises(QueryError, match='near "SELEC": syntax error'):
        console.execute("SELEC name FROM items")


def test_unknown_table_keeps_sqlites_message(console: SqlConsole):
    with pytest.raises(QueryError, match="no such table: absent"):
        console.execute("SELECT * FROM absent")


# --------------------------------------------------------------------------- explain


def test_explain_shows_the_query_plan(console: SqlConsole):
    result = console.explain("SELECT basket_id FROM baskets WHERE member_id = ?", (1,))

    assert result.columns[-1] == "detail"
    assert any(str(row[-1]).startswith("SEARCH baskets") for row in result.rows)


# --------------------------------------------------------------------------- connections


def recording_connector(opened: list[sqlite3.Connection]) -> Callable[..., sqlite3.Connection]:
    def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        connection = sqlite3.connect(*args, **kwargs)
        opened.append(connection)
        return connection

    return connect


def test_every_statement_gets_a_new_connection_that_is_closed(loaded_db: DatabaseManager):
    opened: list[sqlite3.Connection] = []
    database = DatabaseManager(loaded_db.path, connector=recording_connector(opened))
    console = SqlConsole(database, row_limit=ROW_LIMIT, timeout_secs=TIMEOUT_SECS)

    console.execute("SELECT 1")
    with pytest.raises(QueryError):
        console.execute("DELETE FROM items")
    console.explain("SELECT 1")

    assert len(opened) == 3
    assert len({id(connection) for connection in opened}) == 3
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_missing_database_reports_no_data_and_creates_nothing(tmp_path: Path):
    database = DatabaseManager(tmp_path / "data" / "basket.db")
    console = SqlConsole(database, row_limit=ROW_LIMIT, timeout_secs=TIMEOUT_SECS)

    with pytest.raises(StorageError, match="No data has been imported yet"):
        console.execute("SELECT 1")

    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    ("row_limit", "timeout_secs", "message"),
    [(0, TIMEOUT_SECS, "row_limit"), (ROW_LIMIT, 0.0, "timeout_secs")],
)
def test_limits_must_be_positive(
    loaded_db: DatabaseManager, row_limit: int, timeout_secs: float, message: str
):
    with pytest.raises(InvalidInputError, match=message):
        SqlConsole(loaded_db, row_limit=row_limit, timeout_secs=timeout_secs)


@pytest.mark.parametrize("timeout_secs", [math.nan, math.inf])
def test_a_time_limit_that_is_not_a_finite_number_is_refused(
    loaded_db: DatabaseManager, timeout_secs: float
):
    # With nan the deadline comparison is always false, so no statement would ever stop.
    with pytest.raises(InvalidInputError, match="timeout_secs must be a finite number"):
        SqlConsole(loaded_db, row_limit=ROW_LIMIT, timeout_secs=timeout_secs)
