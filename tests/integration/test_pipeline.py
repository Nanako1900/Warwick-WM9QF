"""Tests for IngestionPipeline (FR-2.8, FR-3.2, FR-3.12, NFR-2)."""

import hashlib
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

from basket_analytics.exceptions import DataLoadError, ExportError
from basket_analytics.ingestion.cleaner import CLEAN_COLUMNS, REJECT_COLUMNS, DataCleaner
from basket_analytics.ingestion.loader import DataLoader
from basket_analytics.pipeline import IngestionPipeline
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository


@pytest.fixture
def database(tmp_path: Path) -> DatabaseManager:
    return DatabaseManager(tmp_path / "db" / "basket.db")


@pytest.fixture
def pipeline(tmp_path: Path, database: DatabaseManager) -> IngestionPipeline:
    return IngestionPipeline(
        loader=DataLoader(),
        cleaner=DataCleaner(),
        database=database,
        repository=BasketRepository(database),
        cleaned_csv=tmp_path / "out" / "cleaned_basket_lines.csv",
        rejects_csv=tmp_path / "out" / "rejected_rows.csv",
    )


def read_text_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def test_pipeline_result_describes_the_run(
    pipeline: IngestionPipeline, database: DatabaseManager, tiny_dirty_csv: Path
):
    result = pipeline.run(tiny_dirty_csv)

    assert result.database == database.path
    assert result.report.raw_rows == 24
    assert result.report.basket_lines == 13
    assert result.table_counts == {
        "members": 4,
        "items": 7,
        "baskets": 5,
        "basket_items": 13,
        "import_runs": 1,
    }
    info = result.import_run.info
    assert result.import_run.run_id == 1
    assert info.source_file == "tiny_dirty.csv"
    assert (
        info.source_md5
        == hashlib.md5(tiny_dirty_csv.read_bytes(), usedforsecurity=False).hexdigest()
    )
    assert (info.raw_rows, info.rejected_rows, info.merged_duplicates, info.basket_lines) == (
        24,
        7,
        4,
        13,
    )


def clock_reading(*readings: float) -> Callable[[], float]:
    """A clock that returns ``readings`` in turn and fails if it is read once more."""
    remaining = iter(readings)
    return lambda: next(remaining)


def test_nfr_2_pipeline_times_load_clean_and_store_with_its_clock(
    pipeline: IngestionPipeline, tiny_dirty_csv: Path
):
    result = pipeline.run(tiny_dirty_csv, clock=clock_reading(100.0, 102.5))

    assert result.elapsed_seconds == 2.5


def test_pipeline_measures_with_a_running_clock_by_default(
    pipeline: IngestionPipeline, tiny_dirty_csv: Path
):
    result = pipeline.run(tiny_dirty_csv)

    assert result.elapsed_seconds > 0


def test_clean_11_cleaned_csv_matches_the_database(
    pipeline: IngestionPipeline, database: DatabaseManager, tiny_dirty_csv: Path
):
    result = pipeline.run(tiny_dirty_csv)

    written = read_text_csv(result.cleaned_csv)
    assert list(written.columns) == list(CLEAN_COLUMNS)
    assert len(written) == 13
    with database.connection() as connection:
        stored = connection.execute(
            "SELECT basket_key, member_id, basket_date, item_name, quantity FROM v_basket_lines"
        ).fetchall()
    as_text = {tuple(str(value) for value in row) for row in stored}
    assert as_text == {tuple(row) for row in written.itertuples(index=False)}


def test_rejected_csv_keeps_original_values_and_reasons(
    pipeline: IngestionPipeline, tiny_dirty_csv: Path
):
    result = pipeline.run(tiny_dirty_csv)

    rejected = read_text_csv(result.rejects_csv)
    assert list(rejected.columns) == list(REJECT_COLUMNS)
    assert len(rejected) == 7
    assert ["5", "   ", "bread", "missing_value"] in rejected.values.tolist()


def test_rerunning_replaces_rather_than_appends(pipeline: IngestionPipeline, tiny_dirty_csv: Path):
    pipeline.run(tiny_dirty_csv)

    second = pipeline.run(tiny_dirty_csv)

    assert second.table_counts["basket_items"] == 13
    assert second.table_counts["import_runs"] == 2
    assert second.import_run.run_id == 2


def test_missing_source_fails_before_touching_outputs(
    pipeline: IngestionPipeline, database: DatabaseManager, tmp_path: Path
):
    with pytest.raises(DataLoadError, match="absent"):
        pipeline.run(tmp_path / "absent.csv")

    assert not database.path.exists()
    assert not (tmp_path / "out").exists()


def test_unwritable_output_raises_export_error(
    tmp_path: Path, database: DatabaseManager, tiny_clean_csv: Path
):
    blocker = tmp_path / "blocker"
    blocker.write_text("", encoding="utf-8")
    pipeline = IngestionPipeline(
        loader=DataLoader(),
        cleaner=DataCleaner(),
        database=database,
        repository=BasketRepository(database),
        cleaned_csv=blocker / "cleaned_basket_lines.csv",
        rejects_csv=tmp_path / "rejected_rows.csv",
    )

    with pytest.raises(ExportError, match="blocker"):
        pipeline.run(tiny_clean_csv)
