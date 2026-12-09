"""Tests for DatabaseManager (FR-3.1, FR-3.10, T-DB-01 to 04, T-DB-06) and open_restricted."""

import functools
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from basket_analytics.exceptions import (
    ConfigError,
    InvalidInputError,
    RecordConflictError,
    StorageError,
)
from basket_analytics.storage.database import (
    DENIED_FUNCTIONS,
    MAX_ATTACHED_DATABASES,
    RESTRICTED_ACTIONS,
    DatabaseManager,
    restricted_authorizer,
    translate_errors,
)


def schema_objects(database: DatabaseManager) -> list[tuple[str, str]]:
    with database.connection() as connection:
        return connection.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()


def meta(database: DatabaseManager) -> dict[str, str]:
    with database.connection() as connection:
        return dict(connection.execute("SELECT key, value FROM meta").fetchall())


def test_schema_creates_every_documented_object(tmp_db: DatabaseManager):
    names = {name for _, name in schema_objects(tmp_db)}

    assert {
        "members",
        "items",
        "baskets",
        "basket_items",
        "import_runs",
        "meta",
        "trg_basket_items_insert",
        "trg_basket_items_update",
        "trg_basket_items_delete",
        "trg_items_update",
        "idx_baskets_date",
        "idx_basket_items_item",
        "v_basket_lines",
        "v_basket_summary",
    } <= names


def test_db_01_create_schema_twice_is_harmless(tmp_path: Path):
    database = DatabaseManager(tmp_path / "nested" / "dir" / "basket.db")
    database.create_schema()
    objects, first_meta = schema_objects(database), meta(database)

    database.create_schema()

    assert schema_objects(database) == objects
    assert meta(database) == first_meta


def test_instance_id_is_random_and_written_once(tmp_path: Path):
    first = DatabaseManager(tmp_path / "a.db")
    second = DatabaseManager(tmp_path / "b.db")
    first.create_schema()
    second.create_schema()

    instance_id = meta(first)["instance_id"]

    assert len(instance_id) == 32
    assert instance_id != meta(second)["instance_id"]
    assert meta(first)["data_version"] == "0"


def test_db_02_new_connections_enforce_foreign_keys(tmp_db: DatabaseManager):
    with tmp_db.connection() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
    with tmp_db.transaction() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)


def test_transaction_commits_on_success(tmp_db: DatabaseManager):
    with tmp_db.transaction() as connection:
        connection.execute("INSERT INTO members (member_id) VALUES (1)")

    with tmp_db.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM members").fetchone() == (1,)


def write_two_rows_then_fail(database: DatabaseManager) -> None:
    with database.transaction() as connection:
        connection.execute("INSERT INTO members (member_id) VALUES (1)")
        connection.execute("INSERT INTO items (name) VALUES ('milk')")
        raise RuntimeError("boom")


def test_db_03_transaction_rolls_back_every_write_on_error(tmp_db: DatabaseManager):
    with pytest.raises(RuntimeError, match="boom"):
        write_two_rows_then_fail(tmp_db)

    with tmp_db.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM members").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone() == (0,)


def test_connections_are_closed_after_use(tmp_db: DatabaseManager):
    with tmp_db.transaction() as in_transaction:
        pass
    with tmp_db.connection() as plain:
        pass

    for connection in (in_transaction, plain):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


SEED = (
    "INSERT INTO members (member_id) VALUES (1)",
    "INSERT INTO items (item_id, name) VALUES (1, 'milk')",
    "INSERT INTO baskets (basket_id, member_id, basket_date) VALUES (1, 1, '2015-07-21')",
    "INSERT INTO basket_items (basket_id, item_id, quantity) VALUES (1, 1, 1)",
)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO baskets (member_id, basket_date) VALUES (1, '2015-02-30')",
        "INSERT INTO baskets (member_id, basket_date) VALUES (1, '21-07-2015')",
        "INSERT INTO baskets (member_id, basket_date) VALUES (99, '2015-07-22')",
        "INSERT INTO baskets (member_id, basket_date) VALUES (1, '2015-07-21')",
        "INSERT INTO items (name) VALUES ('UHT-milk')",
        "INSERT INTO items (name) VALUES (' milk2')",
        "UPDATE basket_items SET quantity = 0",
        "DELETE FROM items WHERE item_id = 1",
        "INSERT INTO members (member_id) VALUES (0)",
    ],
    ids=[
        "impossible-date",
        "non-iso-date",
        "unknown-member",
        "second-basket-same-day",
        "upper-case-item",
        "untrimmed-item",
        "zero-quantity",
        "delete-referenced-item",
        "non-positive-member",
    ],
)
def test_db_04_constraints_reject_invalid_writes(tmp_db: DatabaseManager, statement: str):
    with tmp_db.transaction() as connection:
        for seed in SEED:
            connection.execute(seed)

    with pytest.raises(sqlite3.IntegrityError), tmp_db.transaction() as connection:
        connection.execute(statement)


def test_deleting_a_basket_cascades_to_its_lines(tmp_db: DatabaseManager):
    with tmp_db.transaction() as connection:
        for seed in SEED:
            connection.execute(seed)
        connection.execute("DELETE FROM baskets WHERE basket_id = 1")

    with tmp_db.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM basket_items").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone() == (1,)


def connect_inside_open_transaction(path: Path, **kwargs: Any) -> sqlite3.Connection:
    connection = sqlite3.connect(path, **kwargs)
    connection.execute("BEGIN")
    return connection


def test_db_06_foreign_key_read_back_failure_raises_config_error(tmp_path: Path):
    DatabaseManager(tmp_path / "basket.db").create_schema()
    database = DatabaseManager(tmp_path / "basket.db", connector=connect_inside_open_transaction)

    with pytest.raises(ConfigError, match="foreign"), database.connection():
        pass


def test_db_06_autocommit_false_is_detected(tmp_path: Path):
    if sys.version_info < (3, 12):
        pytest.skip("autocommit= was added in Python 3.12")
    connector: Callable[..., sqlite3.Connection] = functools.partial(
        sqlite3.connect, autocommit=False
    )
    database = DatabaseManager(tmp_path / "basket.db", connector=connector)

    with pytest.raises(ConfigError, match="foreign"):
        database.create_schema()


def test_parent_that_is_a_file_raises_config_error(tmp_path: Path):
    blocker = tmp_path / "blocker"
    blocker.write_text("", encoding="utf-8")

    with pytest.raises(ConfigError, match="blocker"):
        DatabaseManager(blocker / "basket.db").create_schema()


def test_path_that_is_a_directory_raises_storage_error(tmp_path: Path):
    with pytest.raises(StorageError, match="Cannot open"):
        DatabaseManager(tmp_path).create_schema()


def test_file_that_is_not_a_database_raises_storage_error(tmp_path: Path):
    path = tmp_path / "notes.db"
    path.write_text("this is not a database" * 100, encoding="utf-8")

    with pytest.raises(StorageError, match=r"notes\.db"):
        DatabaseManager(path).create_schema()


def test_translate_errors_maps_sqlite_exceptions():
    with pytest.raises(RecordConflictError, match="Saving"), translate_errors("Saving"):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: items.name")
    with pytest.raises(StorageError, match="Reading"), translate_errors("Reading"):
        raise sqlite3.OperationalError("database is locked")
    with pytest.raises(InvalidInputError, match="too large"), translate_errors("Binding"):
        raise OverflowError("Python int too large to convert to SQLite INTEGER")
    with pytest.raises(KeyError), translate_errors("Other"):
        raise KeyError("not a database error")


def roll_back_then_fail(database: DatabaseManager) -> None:
    with database.transaction() as connection:
        connection.execute("INSERT INTO members (member_id) VALUES (1)")
        connection.execute("ROLLBACK")
        raise RuntimeError("after an explicit rollback")


def test_error_after_the_transaction_already_ended_keeps_the_original_error(
    tmp_db: DatabaseManager,
):
    with pytest.raises(RuntimeError, match="explicit rollback"):
        roll_back_then_fail(tmp_db)

    with tmp_db.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM members").fetchone() == (0,)


def test_connecting_to_a_missing_file_creates_nothing(tmp_path: Path):
    database = DatabaseManager(tmp_path / "data" / "basket.db")

    with pytest.raises(StorageError, match="No data has been imported"), database.connection():
        pass
    with pytest.raises(StorageError, match="No data has been imported"), database.transaction():
        pass

    assert not (tmp_path / "data").exists()


def test_only_create_schema_creates_the_file(tmp_path: Path):
    database = DatabaseManager(tmp_path / "data" / "basket.db")

    database.create_schema()

    with database.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone() == (0,)


def test_existing_path_that_is_not_a_file_cannot_be_read(tmp_path: Path):
    with pytest.raises(StorageError, match="Cannot open"), DatabaseManager(tmp_path).connection():
        pass


# --------------------------------------------------------------------------- open_restricted

RESTRICTED_TIMEOUT_SECS = 2.0
SHORT_TIMEOUT_SECS = 0.2
TIMEOUT_GRACE_SECS = 1.5  # absorbs a slow test machine; the limit is checked far more often
ENDLESS_COUNT = (
    "WITH RECURSIVE forever(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM forever) "
    "SELECT COUNT(*) FROM forever"
)


def test_restricted_connection_is_read_only_without_the_authorizer(tmp_db: DatabaseManager):
    with tmp_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as connection:
        connection.set_authorizer(None)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("INSERT INTO members (member_id) VALUES (1)")


def test_restricted_connection_allows_no_attached_database(tmp_db: DatabaseManager):
    other = tmp_db.path.parent / "other.db"
    with tmp_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as connection:
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED) == MAX_ATTACHED_DATABASES == 0
        connection.set_authorizer(None)  # the limit is a second, independent defence
        with pytest.raises(sqlite3.OperationalError, match="too many attached databases"):
            connection.execute("ATTACH DATABASE ? AS other", (str(other),))

    assert not other.exists()


def test_restricted_connection_reads_but_has_the_authorizer(loaded_db: DatabaseManager):
    with loaded_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as connection:
        assert connection.execute("SELECT COUNT(*) FROM v_basket_lines").fetchone() == (11,)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            connection.execute("PRAGMA foreign_keys")
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            connection.execute("BEGIN")


def test_restricted_connection_refuses_load_extension_even_when_the_driver_allows_it(
    tmp_db: DatabaseManager,
):
    with tmp_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as connection:
        if not hasattr(connection, "enable_load_extension"):
            pytest.skip("this Python was built without extension loading")
        connection.enable_load_extension(True)
        with pytest.raises(sqlite3.OperationalError, match="not authorized to use function"):
            connection.execute("SELECT load_extension('libnothing')")


def test_restricted_connection_stops_statements_at_the_time_limit(tmp_db: DatabaseManager):
    with tmp_db.open_restricted(SHORT_TIMEOUT_SECS) as connection:
        start = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="interrupted") as stop:
            connection.execute(ENDLESS_COUNT).fetchone()

    assert time.monotonic() - start < SHORT_TIMEOUT_SECS + TIMEOUT_GRACE_SECS
    assert stop.value.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT


def test_restricted_connections_are_new_and_closed_after_use(tmp_db: DatabaseManager):
    with tmp_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as first:
        pass
    with tmp_db.open_restricted(RESTRICTED_TIMEOUT_SECS) as second:
        pass

    assert first is not second
    for connection in (first, second):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_restricted_connection_needs_an_imported_database(tmp_path: Path):
    database = DatabaseManager(tmp_path / "data" / "basket.db")

    with (
        pytest.raises(StorageError, match="No data has been imported"),
        database.open_restricted(RESTRICTED_TIMEOUT_SECS),
    ):
        pass

    assert not (tmp_path / "data").exists()


ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}
# Action codes run from 0 to SQLITE_RECURSIVE (33); 0 is no longer used by SQLite.
EVERY_ACTION = range(sqlite3.SQLITE_RECURSIVE + 1)


def test_authorizer_allows_exactly_the_four_reading_actions():
    assert RESTRICTED_ACTIONS == ALLOWED_ACTIONS
    for action in ALLOWED_ACTIONS:
        assert restricted_authorizer(action, "items", "name", "main", None) == sqlite3.SQLITE_OK
    for action in set(EVERY_ACTION) - ALLOWED_ACTIONS:
        assert restricted_authorizer(action, "items", None, "main", None) == sqlite3.SQLITE_DENY


def test_authorizer_allows_reading_the_schema_table():
    decision = restricted_authorizer(sqlite3.SQLITE_READ, "sqlite_master", "sql", "main", None)

    assert decision == sqlite3.SQLITE_OK


@pytest.mark.parametrize("name", sorted(DENIED_FUNCTIONS))
def test_authorizer_refuses_functions_that_reach_outside_the_data(name: str):
    for spelling in (name, name.upper()):
        decision = restricted_authorizer(sqlite3.SQLITE_FUNCTION, None, spelling, None, None)
        assert decision == sqlite3.SQLITE_DENY


@pytest.mark.parametrize("name", ["count", "upper", "lag", "strftime", "json_extract", "round"])
def test_authorizer_allows_ordinary_functions(name: str):
    assert (
        restricted_authorizer(sqlite3.SQLITE_FUNCTION, None, name, None, None) == sqlite3.SQLITE_OK
    )
