"""Tests for DatabaseManager and the schema (FR-3.1, FR-3.10, T-DB-01 to T-DB-04, T-DB-06)."""

import functools
import sqlite3
import sys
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
from basket_analytics.storage.database import DatabaseManager, translate_errors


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
