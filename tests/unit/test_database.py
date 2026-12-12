"""Tests for DatabaseManager (FR-3.1, FR-3.10) and open_restricted."""

import functools
import re
import sqlite3
import sys
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from tests.support.data import import_frame, run_info_for

from basket_analytics.exceptions import (
    ConfigError,
    InvalidInputError,
    NoDataError,
    RecordConflictError,
    StorageError,
)
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import (
    DENIED_FUNCTIONS,
    MAX_ATTACHED_DATABASES,
    RESTRICTED_ACTIONS,
    DatabaseManager,
    load_schema,
    restricted_authorizer,
    translate_errors,
)
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.schema_upgrade import SCHEMA_VERSION
from basket_analytics.validation import MAX_QUANTITY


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


DATE_CHECK = r"CHECK constraint failed: basket_date IS date\(basket_date\)"
NAME_CHECK = r"CHECK constraint failed: .*name = trim\(name\) AND name = lower\(name\)"
QUANTITY_CHECK = r"CHECK constraint failed: typeof\(quantity\) = 'integer' AND quantity BETWEEN"
FOREIGN_KEY = "FOREIGN KEY constraint failed"


@pytest.mark.parametrize(
    ("statement", "refused_by"),
    [
        ("INSERT INTO baskets (member_id, basket_date) VALUES (1, '2015-02-30')", DATE_CHECK),
        ("INSERT INTO baskets (member_id, basket_date) VALUES (1, '21-07-2015')", DATE_CHECK),
        ("INSERT INTO baskets (member_id, basket_date) VALUES (99, '2015-07-22')", FOREIGN_KEY),
        (
            "INSERT INTO baskets (member_id, basket_date) VALUES (1, '2015-07-21')",
            "UNIQUE constraint failed: baskets.member_id, baskets.basket_date",
        ),
        ("INSERT INTO items (name) VALUES ('UHT-milk')", NAME_CHECK),
        ("INSERT INTO items (name) VALUES (' milk2')", NAME_CHECK),
        ("UPDATE basket_items SET quantity = 0", QUANTITY_CHECK),
        ("UPDATE basket_items SET quantity = 'x'", QUANTITY_CHECK),
        ("UPDATE basket_items SET quantity = 2.5", QUANTITY_CHECK),
        ("UPDATE basket_items SET quantity = 1001", QUANTITY_CHECK),
        ("UPDATE basket_items SET quantity = quantity + 9223372036854775807", QUANTITY_CHECK),
        ("DELETE FROM items WHERE item_id = 1", FOREIGN_KEY),
        ("INSERT INTO members (member_id) VALUES (0)", r"CHECK constraint failed: member_id > 0"),
    ],
    ids=[
        "impossible-date",
        "non-iso-date",
        "unknown-member",
        "second-basket-same-day",
        "upper-case-item",
        "untrimmed-item",
        "zero-quantity",
        "text-quantity",
        "fractional-quantity",
        "quantity-above-the-limit",
        "quantity-overflowing-into-a-real",
        "delete-referenced-item",
        "non-positive-member",
    ],
)
def test_db_04_constraints_reject_invalid_writes(
    tmp_db: DatabaseManager, statement: str, refused_by: str
):
    with tmp_db.transaction() as connection:
        for seed in SEED:
            connection.execute(seed)

    with pytest.raises(sqlite3.IntegrityError, match=refused_by), tmp_db.transaction() as db:
        db.execute(statement)


@pytest.mark.parametrize("quantity", ["'7'", "7.0", "1000"])
def test_whole_quantities_up_to_the_limit_are_stored_as_integers(
    tmp_db: DatabaseManager, quantity: str
):
    with tmp_db.transaction() as connection:
        for seed in SEED:
            connection.execute(seed)
        connection.execute(f"UPDATE basket_items SET quantity = {quantity}")  # noqa: S608

    with tmp_db.connection() as connection:
        row = connection.execute("SELECT typeof(quantity) FROM basket_items").fetchone()
    assert row == ("integer",)


def test_the_schema_limits_quantities_to_the_largest_quantity_of_a_line():
    # schema.sql is a static file, so the limit is written there as a literal.
    limits = re.findall(r"quantity BETWEEN 1 AND (\d+)", load_schema())

    assert limits == [str(MAX_QUANTITY)]


def test_the_schema_records_its_version(tmp_db: DatabaseManager):
    with tmp_db.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def make_earlier_database(path: Path, schema: Path, milk: int = 2) -> None:
    """A database as the schema before the quantity limit left it, holding one basket."""
    script = schema.read_text(encoding="utf-8")
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.executescript(script)
        for seed in SEED:
            connection.execute(seed)
        connection.execute("UPDATE basket_items SET quantity = ?", (milk,))
        connection.execute("INSERT INTO meta (key, value) VALUES ('instance_id', 'earlier')")


def basket_items(database: DatabaseManager) -> list[tuple[object, ...]]:
    with database.connection() as connection:
        return connection.execute("SELECT * FROM v_basket_lines").fetchall()


def test_an_earlier_database_can_still_be_read(tmp_path: Path, earlier_schema_sql: Path):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")

    assert basket_items(database) == [(1, "1_2015-07-21", 1, "2015-07-21", 1, "milk", 2)]


def test_creating_the_schema_upgrades_an_earlier_database_in_place(
    tmp_path: Path, earlier_schema_sql: Path
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")
    lines, earlier_meta = basket_items(database), meta(database)

    database.create_schema()

    assert basket_items(database) == lines
    assert meta(database) == earlier_meta  # same instance, same data version
    assert {"trg_baskets_update", "trg_basket_items_insert"} <= {
        name for _, name in schema_objects(database)
    }
    with database.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    with pytest.raises(sqlite3.IntegrityError, match=QUANTITY_CHECK), database.transaction() as db:
        db.execute("UPDATE basket_items SET quantity = 'x'")


def test_an_earlier_database_holding_a_line_above_the_limit_is_left_alone_with_advice(
    tmp_path: Path, earlier_schema_sql: Path
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql, milk=MAX_QUANTITY + 1)
    database = DatabaseManager(tmp_path / "basket.db")

    with pytest.raises(
        StorageError,
        match=r"earlier version .* holds a basket line this version does not accept .*left "
        r"unchanged\. Load the dataset again: the import upgrades it and replaces every line\.",
    ):
        database.create_schema()

    assert basket_items(database)[0][-1] == MAX_QUANTITY + 1
    assert user_version(database) == 0


def user_version(database: DatabaseManager) -> int:
    with database.connection() as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def statistics_of_basket_items(database: DatabaseManager) -> list[tuple[object, ...]]:
    with database.connection() as connection:
        return connection.execute(
            "SELECT idx, stat FROM sqlite_stat1 WHERE tbl = 'basket_items' ORDER BY idx"
        ).fetchall()


def has_statistics(database: DatabaseManager) -> bool:
    with database.connection() as connection:
        found = connection.execute("SELECT name FROM sqlite_master WHERE name = 'sqlite_stat1'")
        return found.fetchone() is not None


def test_upgrading_an_earlier_database_keeps_the_statistics_of_its_lines(
    tmp_path: Path, earlier_schema_sql: Path
):
    # An import ends with ANALYZE; dropping basket_items deletes its rows of sqlite_stat1.
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")
    with database.connection() as connection:
        connection.execute("ANALYZE")
    before = statistics_of_basket_items(database)

    database.create_schema()

    assert [index for index, _ in before] == ["basket_items", "idx_basket_items_item"]
    assert statistics_of_basket_items(database) == before


def test_upgrading_an_earlier_database_without_statistics_adds_none(
    tmp_path: Path, earlier_schema_sql: Path
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")

    database.create_schema()

    assert not has_statistics(database)


def test_an_earlier_database_without_a_data_version_is_refused_for_that_reason(
    tmp_path: Path, earlier_schema_sql: Path
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")
    with database.transaction() as connection:
        connection.execute("DELETE FROM meta WHERE key = 'data_version'")

    with pytest.raises(StorageError, match="no data_version") as raised:
        database.create_schema()

    assert "basket line" not in str(raised.value)
    assert user_version(database) == 0
    assert len(basket_items(database)) == 1


def newer(database: DatabaseManager) -> DatabaseManager:
    """``database`` as a later version of the program, with a later schema, would leave it."""
    with database.connection() as connection:
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    return database


def test_a_database_made_by_a_newer_version_is_refused_and_left_unchanged(tmp_db: DatabaseManager):
    objects = schema_objects(newer(tmp_db))

    with pytest.raises(
        StorageError,
        match=rf"made by a newer version of the program \(schema version {SCHEMA_VERSION + 1}; "
        rf"this version knows versions up to {SCHEMA_VERSION}\)",
    ):
        tmp_db.create_schema()

    assert user_version(tmp_db) == SCHEMA_VERSION + 1
    assert schema_objects(tmp_db) == objects


def test_an_import_refuses_a_database_made_by_a_newer_version(
    tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    with pytest.raises(StorageError, match="newer version"):
        import_frame(newer(tmp_db), tiny_cleaned)

    assert BasketRepository(tmp_db).table_counts()["import_runs"] == 0
    assert user_version(tmp_db) == SCHEMA_VERSION + 1


def test_an_import_upgrades_an_earlier_database_holding_a_line_above_the_limit(
    tmp_path: Path, earlier_schema_sql: Path, tiny_cleaned: pd.DataFrame
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql, milk=MAX_QUANTITY + 1)
    database = DatabaseManager(tmp_path / "basket.db")
    version_before = int(meta(database)["data_version"])

    import_frame(database, tiny_cleaned)

    assert len(basket_items(database)) == len(tiny_cleaned)
    assert meta(database)["instance_id"] == "earlier"
    assert int(meta(database)["data_version"]) > version_before
    assert user_version(database) == SCHEMA_VERSION
    assert {"trg_baskets_update"} <= {name for _, name in schema_objects(database)}
    with pytest.raises(sqlite3.IntegrityError, match=QUANTITY_CHECK), database.transaction() as db:
        db.execute("UPDATE basket_items SET quantity = ?", (MAX_QUANTITY + 1,))


def test_an_import_upgrades_an_earlier_database_without_a_data_version(
    tmp_path: Path, earlier_schema_sql: Path, tiny_cleaned: pd.DataFrame
):
    # The import replaces every line, so there is no data version to carry over.
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql)
    database = DatabaseManager(tmp_path / "basket.db")
    with database.transaction() as connection:
        connection.execute("DELETE FROM meta WHERE key = 'data_version'")

    import_frame(database, tiny_cleaned)

    assert len(basket_items(database)) == len(tiny_cleaned)
    assert user_version(database) == SCHEMA_VERSION


def test_a_failed_import_leaves_an_earlier_database_as_it_was(
    tmp_path: Path, earlier_schema_sql: Path, tiny_cleaned: pd.DataFrame
):
    make_earlier_database(tmp_path / "basket.db", earlier_schema_sql, milk=MAX_QUANTITY + 1)
    database = DatabaseManager(tmp_path / "basket.db")
    lines, earlier_meta = basket_items(database), meta(database)
    refused = tiny_cleaned.assign(quantity=0)  # the CHECK constraint refuses every line

    with pytest.raises(StorageError, match="constraint"):
        BasketRepository(database).replace_all(refused, run_info_for(tiny_cleaned))

    assert basket_items(database) == lines
    assert meta(database) == earlier_meta
    assert user_version(database) == 0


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


def locked_for(path: Path) -> sqlite3.Connection:
    """Another program holding an exclusive lock on the database: nobody else may read it."""
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    return other


def impatient(path: Path) -> DatabaseManager:
    """A manager that does not wait for a lock (the driver waits 5 seconds by default)."""
    return DatabaseManager(path, connector=functools.partial(sqlite3.connect, timeout=0))


def test_a_locked_database_says_to_close_the_other_program(tmp_db: DatabaseManager):
    with (
        closing(locked_for(tmp_db.path)),
        pytest.raises(
            StorageError,
            match=r"database is locked\. Close any other program that is using the database "
            r"file, then try again\.",
        ),
    ):
        BasketRepository(impatient(tmp_db.path)).table_counts()


def test_a_query_on_a_locked_database_is_a_failure_of_the_database_not_of_the_query(
    tmp_db: DatabaseManager,
):
    console = SqlConsole(impatient(tmp_db.path), row_limit=10, timeout_secs=2.0)

    with (
        closing(locked_for(tmp_db.path)),
        pytest.raises(StorageError, match="Close any other program"),
    ):
        console.execute("SELECT * FROM items")


def test_no_data_yet_is_its_own_kind_of_storage_error(tmp_path: Path):
    with pytest.raises(NoDataError, match="No data has been imported yet"):
        BasketRepository(DatabaseManager(tmp_path / "basket.db")).table_counts()

    assert issubclass(NoDataError, StorageError)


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


def test_an_import_creates_the_file_and_its_schema_itself(
    tmp_path: Path, tiny_cleaned: pd.DataFrame
):
    # The import's transaction (DatabaseManager.replacing) is the other one that may create it.
    database = DatabaseManager(tmp_path / "data" / "basket.db")

    import_frame(database, tiny_cleaned)

    assert user_version(database) == SCHEMA_VERSION
    assert len(meta(database)["instance_id"]) == 32
    assert len(basket_items(database)) == len(tiny_cleaned)


def refuse_stat(monkeypatch: pytest.MonkeyPatch, path: Path, error: OSError) -> None:
    """Make ``Path.stat`` fail with ``error`` for ``path`` only."""
    real_stat = Path.stat

    def stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == path:
            raise error
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)


def test_a_database_that_cannot_be_reached_is_a_storage_error_giving_the_reason(
    tmp_db: DatabaseManager, monkeypatch: pytest.MonkeyPatch
):
    # A directory without permission: Path.exists() raises on Python 3.12, says False on 3.14.
    refuse_stat(monkeypatch, tmp_db.path, PermissionError(13, "Permission denied"))

    with pytest.raises(
        StorageError, match=r"Cannot open the database .*: Permission denied$"
    ) as raised:
        BasketRepository(tmp_db).table_counts()

    assert not isinstance(raised.value, NoDataError)


def test_a_database_that_stat_does_not_find_means_no_data_yet(
    tmp_db: DatabaseManager, monkeypatch: pytest.MonkeyPatch
):
    refuse_stat(monkeypatch, tmp_db.path, FileNotFoundError(2, "No such file or directory"))

    with pytest.raises(NoDataError, match="No data has been imported yet"):
        BasketRepository(tmp_db).table_counts()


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
