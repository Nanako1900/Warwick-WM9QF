"""Statements the SQL console must refuse, each leaving the database unchanged (docs/01 §3).

T-SQL-02 (writes), T-SQL-03 (``ATTACH`` then ``DELETE``), T-SQL-04 (``VACUUM INTO``,
``PRAGMA``, temporary tables), more than one statement, an adversarial set of our own, and
values beyond the size limit (``SQLITE_LIMIT_LENGTH``).
Every refusal is checked three ways by ``assert_refused``: ``QueryError`` is raised, the
database file is byte-for-byte the same, and no file has appeared next to it.
"""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.support.console import ROW_LIMIT, TIMEOUT_SECS, assert_refused, items_table, snapshot

from basket_analytics.exceptions import QueryError
from basket_analytics.models import ConsoleResult
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import MAX_VALUE_BYTES, DatabaseManager

TINY_ITEMS = 5


@pytest.fixture
def console(loaded_db: DatabaseManager) -> SqlConsole:
    return SqlConsole(loaded_db, row_limit=ROW_LIMIT, timeout_secs=TIMEOUT_SECS)


# --------------------------------------------------------------------------- T-SQL-02


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM items",
        "DROP TABLE items",
        "UPDATE items SET name = 'changed'",
        "INSERT INTO items (name) VALUES ('new item')",
    ],
    ids=["delete", "drop-table", "update", "insert"],
)
def test_sql_02_writes_are_rejected_and_change_nothing(
    console: SqlConsole, loaded_db: DatabaseManager, sql: str
):
    error = assert_refused(console, loaded_db, sql, match="not authorized")

    assert "only queries that read data" in str(error)
    assert len(items_table(loaded_db)) == TINY_ITEMS


# --------------------------------------------------------------------------- T-SQL-03


def test_sql_03_attach_is_rejected_before_the_delete(
    console: SqlConsole, loaded_db: DatabaseManager
):
    items_before = items_table(loaded_db)
    same_file = loaded_db.path.as_posix()

    assert_refused(console, loaded_db, f"ATTACH DATABASE '{same_file}' AS rw", "not authorized")
    assert_refused(console, loaded_db, "DELETE FROM rw.items")

    assert items_table(loaded_db) == items_before


# --------------------------------------------------------------------------- T-SQL-04


def test_sql_04_vacuum_into_is_rejected_and_writes_no_file(
    console: SqlConsole, loaded_db: DatabaseManager, tmp_path: Path
):
    copy = tmp_path / "copy.db"

    assert_refused(console, loaded_db, f"VACUUM INTO '{copy.as_posix()}'", "authoriz")

    assert not copy.exists()


@pytest.mark.parametrize(
    "sql",
    ["PRAGMA foreign_keys = OFF", "CREATE TEMP TABLE scratch (x INTEGER)"],
    ids=["pragma-foreign-keys-off", "create-temp-table"],
)
def test_sql_04_pragma_and_temporary_tables_are_rejected(
    console: SqlConsole, loaded_db: DatabaseManager, sql: str
):
    assert_refused(console, loaded_db, sql, "not authorized")


# --------------------------------------------------------------------------- one statement


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; SELECT 2",
        "SELECT 1; DELETE FROM items",
        "SELECT 1; -- a comment\nDROP TABLE items",
        "SELECT 1 /* ; */; ATTACH DATABASE 'other.db' AS rw",
    ],
    ids=["two-selects", "select-then-delete", "after-line-comment", "after-block-comment"],
)
def test_only_one_statement_is_run(console: SqlConsole, loaded_db: DatabaseManager, sql: str):
    assert_refused(console, loaded_db, sql, "one statement at a time")


@pytest.mark.parametrize("sql", ["", "   ", ";", "-- nothing but a comment"])
def test_text_without_a_statement_is_rejected(
    console: SqlConsole, loaded_db: DatabaseManager, sql: str
):
    assert_refused(console, loaded_db, sql, "no statement")


# --------------------------------------------------------------------------- adversarial set


ADVERSARIAL = [
    pytest.param(
        "ATTACH DATABASE 'file:{same}?mode=rw' AS rw", "not authorized", id="attach-uri-rw"
    ),
    pytest.param("ATTACH DATABASE '{other}' AS other", "not authorized", id="attach-new-file"),
    pytest.param("SELECT * FROM rw.items", "no such table: rw.items", id="select-unattached-name"),
    pytest.param("DELETE FROM rw.items", "no such table: rw.items", id="delete-unattached-name"),
    pytest.param("DETACH DATABASE main", "not authorized", id="detach-main"),
    pytest.param("VACUUM INTO 'file:{other}'", "authoriz", id="vacuum-into-uri"),
    pytest.param("VACUUM", "authoriz", id="vacuum"),
    pytest.param("SELECT load_extension('libevil')", "not authorized", id="load-extension"),
    pytest.param("SELECT LOAD_EXTENSION('libevil')", "not authorized", id="load-extension-caps"),
    pytest.param("SELECT fts3_tokenizer('simple')", "not authorized", id="fts3-tokenizer"),
    pytest.param("SELECT writefile('{other}', 'x')", "writefile", id="writefile"),
    pytest.param("SELECT readfile('{same}')", "readfile", id="readfile"),
    pytest.param("-- innocent\nDELETE FROM items", "not authorized", id="delete-after-comment"),
    pytest.param("/* SELECT 1 */ DROP TABLE items", "not authorized", id="drop-after-comment"),
    pytest.param("WITH d AS (SELECT 1) DELETE FROM items", "not authorized", id="with-delete"),
    pytest.param(
        "INSERT INTO members (member_id) VALUES (99) RETURNING member_id",
        "not authorized",
        id="insert-returning",
    ),
    pytest.param(
        "REPLACE INTO items (item_id, name) VALUES (1, 'x')", "not authorized", id="replace"
    ),
    pytest.param(
        "UPDATE items SET name = 'x' RETURNING name", "not authorized", id="update-returning"
    ),
    pytest.param("ALTER TABLE items RENAME TO stuff", "not authorized", id="alter-rename"),
    pytest.param(
        "ALTER TABLE items ADD COLUMN price REAL", "not authorized", id="alter-add-column"
    ),
    pytest.param("CREATE VIEW shadow AS SELECT 1", "not authorized", id="create-view"),
    pytest.param("CREATE TEMP VIEW shadow AS SELECT 1", "not authorized", id="create-temp-view"),
    pytest.param("CREATE INDEX shadow ON items (name)", "not authorized", id="create-index"),
    pytest.param(
        "CREATE TEMP TRIGGER t AFTER INSERT ON items BEGIN SELECT 1; END",
        "not authorized",
        id="create-temp-trigger",
    ),
    pytest.param("DROP VIEW v_basket_lines", "not authorized", id="drop-view"),
    pytest.param("PRAGMA table_info(items)", "not authorized", id="pragma-table-info"),
    pytest.param(
        "SELECT * FROM pragma_table_info('items')", "not authorized", id="pragma-function"
    ),
    # The same text DatabaseManager ran before installing the authorizer: a statement cached
    # from then must be compiled again, and refused.
    pytest.param("PRAGMA foreign_keys", "not authorized", id="pragma-already-prepared"),
    pytest.param("PRAGMA query_only = 0", "not authorized", id="pragma-query-only-off"),
    pytest.param("PRAGMA writable_schema = ON", "not authorized", id="pragma-writable-schema"),
    pytest.param("BEGIN IMMEDIATE", "not authorized", id="begin"),
    pytest.param("SAVEPOINT s", "not authorized", id="savepoint"),
    pytest.param("ANALYZE", "not authorized", id="analyze"),
    pytest.param("REINDEX", "not authorized", id="reindex"),
    pytest.param("EXPLAIN QUERY PLAN DELETE FROM items", "not authorized", id="eqp-delete"),
    pytest.param("EXPLAIN DELETE FROM items", "not authorized", id="explain-delete"),
    pytest.param("SELECT 1\x00; DELETE FROM items", "null character", id="null-character"),
]


@pytest.mark.parametrize(("template", "message"), ADVERSARIAL)
def test_adversarial_statement_is_refused_and_changes_nothing(
    console: SqlConsole, loaded_db: DatabaseManager, template: str, message: str
):
    sql = template.format(
        same=loaded_db.path.as_posix(), other=(loaded_db.path.parent / "other.db").as_posix()
    )

    assert_refused(console, loaded_db, sql, message)


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        ("SELECT ?", ([1, 2],)),
        ("SELECT ?", (2**70,)),
        ("SELECT ?", ("\ud800",)),
        ("SELECT '\ud800'", None),
        ("SELECT :n", None),
        ("SELECT ?", {"n": 1}),
    ],
    ids=[
        "unsupported-type",
        "integer-too-large",
        "unencodable-parameter",
        "unencodable-sql",
        "missing-parameter",
        "mapping-for-position",
    ],
)
def test_driver_errors_become_query_errors(
    console: SqlConsole, sql: str, params: tuple[Any, ...] | dict[str, Any] | None
):
    with pytest.raises(QueryError):
        console.execute(sql, params)


def test_explain_refuses_what_execute_refuses(console: SqlConsole, loaded_db: DatabaseManager):
    before = snapshot(loaded_db)

    with pytest.raises(QueryError, match="not authorized"):
        console.explain("DELETE FROM items")

    assert snapshot(loaded_db) == before


# --------------------------------------------------------------------------- size limit

OVERSIZED = [
    pytest.param("SELECT zeroblob(1000000000)", id="zeroblob-1e9"),
    pytest.param("SELECT length(zeroblob(1000000000))", id="length-of-zeroblob"),
    pytest.param("SELECT randomblob(1000000000)", id="randomblob-1e9"),
    pytest.param(f"SELECT zeroblob({MAX_VALUE_BYTES + 1})", id="one-byte-over"),
    pytest.param(
        "WITH RECURSIVE r(s, n) AS (SELECT 'x', 0 UNION ALL "
        "SELECT replace(s, 'x', 'xx'), n + 1 FROM r WHERE n < 25) SELECT max(length(s)) FROM r",
        id="doubling-replace",
    ),
    pytest.param(
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 1000000) "
        "SELECT length(group_concat(printf('%020d', x))) FROM c",
        id="runaway-group-concat",
    ),
    pytest.param(f"SELECT length('{'x' * (MAX_VALUE_BYTES + 1)}')", id="oversized-literal"),
]


@pytest.mark.parametrize("sql", OVERSIZED)
def test_values_beyond_the_size_limit_are_refused(
    console: SqlConsole, loaded_db: DatabaseManager, sql: str
):
    error = assert_refused(console, loaded_db, sql, "string or blob too big")

    assert f"limit of {MAX_VALUE_BYTES:,} bytes" in str(error)


def test_oversized_parameter_is_refused(console: SqlConsole, loaded_db: DatabaseManager):
    before = snapshot(loaded_db)

    with pytest.raises(QueryError, match="too big"):
        console.execute("SELECT length(?)", ("x" * (MAX_VALUE_BYTES + 1),))

    assert snapshot(loaded_db) == before


def test_values_up_to_the_limit_are_allowed(console: SqlConsole):
    result = console.execute(f"SELECT length(zeroblob({MAX_VALUE_BYTES}))")

    assert result.rows == ((MAX_VALUE_BYTES,),)


def test_printf_beyond_the_limit_gives_null_or_the_size_limit_error(console: SqlConsole):
    # printf() stops building its text at the size limit; what it reports then depends on the
    # SQLite version: 3.50.4 returns NULL, 3.53.4 fails with "string or blob too big". Either
    # way no value larger than the limit comes back.
    outcome: ConsoleResult | QueryError
    try:
        outcome = console.execute("SELECT printf('%.*c', 100000000, 'x')")
    except QueryError as error:
        outcome = error

    if isinstance(outcome, QueryError):
        assert str(outcome) == (
            f"The query needs a value larger than the limit of {MAX_VALUE_BYTES:,} bytes "
            "(SQLite: string or blob too big)."
        )
    else:
        assert outcome.rows == ((None,),)


def test_the_size_limit_is_set_on_the_restricted_connection(loaded_db: DatabaseManager):
    with loaded_db.open_restricted(TIMEOUT_SECS) as connection:
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) == MAX_VALUE_BYTES
        connection.set_authorizer(None)  # the limit does not depend on the authorizer
        with pytest.raises(sqlite3.DataError, match="too big"):
            connection.execute(f"SELECT zeroblob({MAX_VALUE_BYTES + 1})")
