"""Tests for BasketRepository (FR-3.2, FR-3.10, FR-3.12, FR-3.13)."""

import dataclasses
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from basket_analytics.exceptions import InvalidInputError, StorageError
from basket_analytics.ingestion.cleaner import DataCleaner
from basket_analytics.ingestion.loader import DataLoader
from basket_analytics.models import DataVersion, ImportRun, ImportRunInfo
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

TINY_COUNTS = {"members": 3, "items": 5, "baskets": 4, "basket_items": 11}


@pytest.fixture
def tiny_cleaned(tiny_clean_csv: Path) -> pd.DataFrame:
    return DataCleaner().clean(DataLoader().load(tiny_clean_csv).frame).cleaned


@pytest.fixture
def repository(tmp_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(tmp_db)


def run_info(cleaned: pd.DataFrame, md5: str = "0" * 32) -> ImportRunInfo:
    return ImportRunInfo(
        source_file="tiny_clean.csv",
        source_md5=md5,
        imported_at=datetime(2026, 12, 9, 10, 30, tzinfo=UTC),
        raw_rows=int(cleaned["quantity"].sum()),
        rejected_rows=0,
        merged_duplicates=int(cleaned["quantity"].sum()) - len(cleaned),
        basket_lines=len(cleaned),
    )


def stored_lines(database: DatabaseManager) -> list[tuple[object, ...]]:
    with database.connection() as connection:
        return connection.execute(
            "SELECT basket_key, member_id, basket_date, item_name, quantity FROM v_basket_lines "
            "ORDER BY basket_date, member_id, item_name"
        ).fetchall()


def frame_lines(cleaned: pd.DataFrame) -> list[tuple[object, ...]]:
    return [tuple(row) for row in cleaned.itertuples(index=False)]


def data_counts(repository: BasketRepository) -> dict[str, int]:
    counts = repository.table_counts()
    return {table: counts[table] for table in TINY_COUNTS}


def test_fresh_database_is_empty(repository: BasketRepository):
    assert repository.table_counts() == {
        "members": 0,
        "items": 0,
        "baskets": 0,
        "basket_items": 0,
        "import_runs": 0,
    }
    assert repository.recent_import_runs(5) == []


def test_repo_01_import_gives_hand_computed_counts(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))

    assert repository.table_counts() == {**TINY_COUNTS, "import_runs": 1}
    assert stored_lines(tmp_db) == frame_lines(tiny_cleaned)


def test_repo_02_importing_twice_gives_the_same_tables(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    with tmp_db.connection() as connection:
        first = connection.execute("SELECT * FROM v_basket_lines ORDER BY 1, 5").fetchall()

    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))

    assert data_counts(repository) == TINY_COUNTS
    assert repository.table_counts()["import_runs"] == 2
    with tmp_db.connection() as connection:
        assert connection.execute("SELECT * FROM v_basket_lines ORDER BY 1, 5").fetchall() == first


@pytest.mark.parametrize(
    ("column", "bad_value"),
    [("item_name", "Milk"), ("quantity", 0), ("basket_date", "2015-02-30")],
)
def test_repo_03_failed_import_leaves_previous_data_untouched(
    repository: BasketRepository,
    tmp_db: DatabaseManager,
    tiny_cleaned: pd.DataFrame,
    column: str,
    bad_value: str | int,
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    version_before = repository.data_version()
    broken = tiny_cleaned.copy()
    broken.loc[len(broken) - 1, column] = bad_value

    # The cleaner never passes on such a line, so the program is at fault, not the user.
    with pytest.raises(StorageError, match="constraint") as raised:
        repository.replace_all(broken, run_info(broken))

    assert type(raised.value) is StorageError

    assert repository.table_counts() == {**TINY_COUNTS, "import_runs": 1}
    assert stored_lines(tmp_db) == frame_lines(tiny_cleaned)
    assert repository.data_version() == version_before


def test_run_info_must_match_the_frame(repository: BasketRepository, tiny_cleaned: pd.DataFrame):
    info = run_info(tiny_cleaned)
    wrong = dataclasses.replace(info, basket_lines=info.basket_lines + 1)

    with pytest.raises(StorageError, match="basket_lines") as raised:
        repository.replace_all(tiny_cleaned, wrong)

    assert type(raised.value) is StorageError  # the pipeline counts them: a fault of the program

    assert repository.table_counts()["import_runs"] == 0


def test_frame_without_required_columns_is_rejected(
    repository: BasketRepository, tiny_cleaned: pd.DataFrame
):
    with pytest.raises(StorageError, match="'quantity'") as raised:
        repository.replace_all(tiny_cleaned.drop(columns="quantity"), run_info(tiny_cleaned))

    assert type(raised.value) is StorageError  # the cleaner always writes every column


def test_repo_04_import_records_one_run(repository: BasketRepository, tiny_cleaned: pd.DataFrame):
    info = run_info(tiny_cleaned, md5="d41d8cd98f00b204e9800998ecf8427e")

    stored = repository.replace_all(tiny_cleaned, info)

    assert stored == ImportRun(run_id=1, info=info)
    assert repository.recent_import_runs(5) == [stored]


def test_recent_import_runs_are_newest_first_and_limited(
    repository: BasketRepository, tiny_cleaned: pd.DataFrame
):
    runs = [repository.replace_all(tiny_cleaned, run_info(tiny_cleaned)) for _ in range(3)]

    assert repository.recent_import_runs(2) == [runs[2], runs[1]]
    with pytest.raises(InvalidInputError, match="limit"):
        repository.recent_import_runs(0)


def test_import_refreshes_optimiser_statistics(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))

    with tmp_db.connection() as connection:
        analysed = {row[0] for row in connection.execute("SELECT tbl FROM sqlite_stat1")}
    assert {"baskets", "basket_items"} <= analysed


def test_import_keeps_the_database_file_and_instance(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    before = repository.data_version()
    inode = tmp_db.path.stat().st_ino

    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))

    after = repository.data_version()
    assert tmp_db.path.stat().st_ino == inode
    assert after.instance_id == before.instance_id
    # 11 inserts, then 11 deletes and 11 inserts: one increment per basket_items row change.
    assert (before.data_version, after.data_version) == (0, 33)


def update_then_abandon(database: DatabaseManager) -> None:
    with database.transaction() as connection:
        connection.execute("UPDATE basket_items SET quantity = quantity + 1")
        raise RuntimeError("abandon")


def test_ver_01_rolled_back_write_leaves_version_unchanged(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    before = repository.data_version()

    with pytest.raises(RuntimeError, match="abandon"):
        update_then_abandon(tmp_db)

    assert repository.data_version() == before


def test_ver_01_direct_insert_on_another_connection_increases_version(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    before = repository.data_version()

    outside = sqlite3.connect(tmp_db.path)
    try:
        outside.execute("INSERT INTO basket_items (basket_id, item_id) VALUES (4, 1)")
        outside.commit()
    finally:
        outside.close()

    after = repository.data_version()
    assert after == DataVersion(before.instance_id, before.data_version + 1)


def test_ver_01_item_rename_increases_version(
    repository: BasketRepository, tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame
):
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    before = repository.data_version()

    with tmp_db.transaction() as connection:
        connection.execute("UPDATE items SET name = 'jam jar' WHERE name = 'jam'")

    assert repository.data_version().data_version == before.data_version + 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE baskets SET member_id = 2 WHERE basket_id = 3",
        "UPDATE baskets SET basket_date = '2015-01-13' WHERE basket_id = 3",
        "UPDATE members SET member_id = 9 WHERE member_id = 3",  # cascades to baskets
    ],
    ids=["basket-to-another-member", "basket-to-another-day", "member-renumbered"],
)
def test_ver_01_moving_a_basket_to_another_member_or_day_increases_version(
    repository: BasketRepository,
    tmp_db: DatabaseManager,
    tiny_cleaned: pd.DataFrame,
    statement: str,
):
    # The member-level graph groups baskets by member, so a basket that moves changes it.
    repository.replace_all(tiny_cleaned, run_info(tiny_cleaned))
    before = repository.data_version()

    with tmp_db.transaction() as connection:
        connection.execute(statement)

    assert repository.data_version().data_version == before.data_version + 1


def test_reading_a_database_without_schema_raises_storage_error(tmp_path: Path):
    path = tmp_path / "empty.db"
    path.touch()  # an empty file is a valid SQLite database with no tables
    repository = BasketRepository(DatabaseManager(path))

    with pytest.raises(StorageError, match="no such table"):
        repository.table_counts()


def test_incomplete_meta_table_raises_storage_error(
    repository: BasketRepository, tmp_db: DatabaseManager
):
    with tmp_db.transaction() as connection:
        connection.execute("DELETE FROM meta WHERE key = 'instance_id'")

    with pytest.raises(StorageError, match="instance_id"):
        repository.data_version()


def test_malformed_value_is_rejected_before_writing(
    repository: BasketRepository, tiny_cleaned: pd.DataFrame
):
    broken = tiny_cleaned.astype({"quantity": "float64"})
    broken.loc[0, "quantity"] = float("nan")

    with pytest.raises(StorageError, match="malformed") as raised:
        repository.replace_all(broken, run_info(tiny_cleaned))

    assert type(raised.value) is StorageError  # the cleaner always writes whole numbers

    assert repository.table_counts()["import_runs"] == 0
