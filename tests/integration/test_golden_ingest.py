"""Golden test: the full ingestion pipeline on the real dataset.

Loads, cleans and imports ``Supermarket_dataset_PAI.csv`` into a temporary database, then
checks the known cleaning and database figures against the database itself.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from basket_analytics.config import AppConfig
from basket_analytics.ingestion.cleaner import DataCleaner
from basket_analytics.ingestion.loader import DataLoader
from basket_analytics.pipeline import IngestionPipeline, IngestionResult
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

pytestmark = pytest.mark.golden

EXPECTED_TABLES = {"members": 3_898, "items": 167, "baskets": 14_963, "basket_items": 38_006}
NFR_2_LIMIT_SECONDS = 10.0
"""NFR-2: load, clean and store the dataset within this time.

The bound is the requirement itself, not a performance target: on the development machine the
first run takes about 0.2 seconds, so even a slow, loaded CI runner measured under coverage is
far inside it.
"""


@pytest.fixture(scope="module")
def real_pipeline(tmp_path_factory: pytest.TempPathFactory) -> IngestionPipeline:
    project_root = Path(__file__).resolve().parents[2]
    config = AppConfig.from_file(project_root / "config.toml")
    workdir = tmp_path_factory.mktemp("real")
    database = DatabaseManager(workdir / "basket.db")
    return IngestionPipeline(
        loader=DataLoader(config.cleaning.required_columns),
        cleaner=DataCleaner(config.cleaning.date_format),
        database=database,
        repository=BasketRepository(database),
        cleaned_csv=workdir / "cleaned_basket_lines.csv",
        rejects_csv=workdir / "rejected_rows.csv",
    )


@pytest.fixture(scope="module")
def first_run(real_pipeline: IngestionPipeline) -> IngestionResult:
    project_root = Path(__file__).resolve().parents[2]
    return real_pipeline.run(project_root / "Supermarket_dataset_PAI.csv")


@pytest.fixture(scope="module")
def real_db(first_run: IngestionResult) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(first_run.database)
    yield connection
    connection.close()


def scalar(connection: sqlite3.Connection, sql: str) -> object:
    return connection.execute(sql).fetchone()[0]


def test_cleaning_figures(first_run: IngestionResult):
    report = first_run.report

    assert report.raw_rows == 38_765
    assert report.rejected_rows == 0
    assert report.normalised_name_count == 4
    assert (report.merged_duplicates, report.duplicate_groups) == (759, 732)
    assert report.quantity_distribution == ((1, 37_274), (2, 706), (3, 25), (4, 1))


def test_table_counts(first_run: IngestionResult):
    assert first_run.table_counts == {**EXPECTED_TABLES, "import_runs": 1}


def test_nfr_2_load_clean_and_store_take_less_than_ten_seconds(first_run: IngestionResult):
    assert 0 < first_run.elapsed_seconds < NFR_2_LIMIT_SECONDS


def test_units_and_dates(real_db: sqlite3.Connection):
    assert scalar(real_db, "SELECT SUM(quantity) FROM basket_items") == 38_765
    assert scalar(real_db, "SELECT MIN(basket_date) FROM baskets") == "2014-01-01"
    assert scalar(real_db, "SELECT MAX(basket_date) FROM baskets") == "2015-12-30"
    assert scalar(real_db, "SELECT COUNT(DISTINCT basket_date) FROM baskets") == 728


def test_integrity_checks(real_db: sqlite3.Connection):
    assert real_db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert real_db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_import_run_is_recorded(first_run: IngestionResult):
    info = first_run.import_run.info

    assert info.source_file == "Supermarket_dataset_PAI.csv"
    assert len(info.source_md5) == 32
    assert (info.raw_rows, info.rejected_rows, info.merged_duplicates, info.basket_lines) == (
        38_765,
        0,
        759,
        38_006,
    )


def test_second_import_changes_only_the_run_log(
    real_pipeline: IngestionPipeline, first_run: IngestionResult
):
    second = real_pipeline.run(Path(__file__).resolve().parents[2] / "Supermarket_dataset_PAI.csv")

    assert second.table_counts == {**EXPECTED_TABLES, "import_runs": 2}
    assert second.import_run.run_id == first_run.import_run.run_id + 1
    assert second.import_run.info.source_md5 == first_run.import_run.info.source_md5
