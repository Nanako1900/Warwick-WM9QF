"""Shared pytest fixtures and paths."""

from pathlib import Path

import pandas as pd
import pytest
from tests.support.data import import_frame

from basket_analytics.config import AppConfig
from basket_analytics.ingestion.cleaner import DataCleaner
from basket_analytics.ingestion.loader import DataLoader
from basket_analytics.pipeline import IngestionPipeline
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
REAL_DATASET = PROJECT_ROOT / "Supermarket_dataset_PAI.csv"


@pytest.fixture
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture
def tiny_clean_csv() -> Path:
    return FIXTURES_DIR / "tiny_clean.csv"


@pytest.fixture
def tiny_dirty_csv() -> Path:
    return FIXTURES_DIR / "tiny_dirty.csv"


@pytest.fixture
def missing_column_csv() -> Path:
    return FIXTURES_DIR / "missing_column.csv"


@pytest.fixture
def earlier_schema_sql() -> Path:
    return FIXTURES_DIR / "earlier_schema.sql"


@pytest.fixture
def tmp_db(tmp_path: Path) -> DatabaseManager:
    """A new database with the schema created, unique to each test."""
    database = DatabaseManager(tmp_path / "basket.db")
    database.create_schema()
    return database


@pytest.fixture
def tiny_cleaned(tiny_clean_csv: Path) -> pd.DataFrame:
    """``tiny_clean.csv`` after cleaning: 11 basket lines (tests/fixtures/README.md)."""
    return DataCleaner().clean(DataLoader().load(tiny_clean_csv).frame).cleaned


@pytest.fixture
def loaded_db(tmp_db: DatabaseManager, tiny_cleaned: pd.DataFrame) -> DatabaseManager:
    """A new database holding ``tiny_clean.csv``, unique to each test."""
    import_frame(tmp_db, tiny_cleaned)
    return tmp_db


@pytest.fixture(scope="session")
def real_db(tmp_path_factory: pytest.TempPathFactory) -> DatabaseManager:
    """The real dataset imported once per test session. Do not write to it."""
    config = AppConfig.from_file(PROJECT_ROOT / "config.toml")
    workdir = tmp_path_factory.mktemp("real_db")
    database = DatabaseManager(workdir / "basket.db")
    pipeline = IngestionPipeline(
        loader=DataLoader(config.cleaning.required_columns),
        cleaner=DataCleaner(config.cleaning.date_format),
        database=database,
        repository=BasketRepository(database),
        cleaned_csv=workdir / "cleaned_basket_lines.csv",
        rejects_csv=workdir / "rejected_rows.csv",
    )
    pipeline.run(REAL_DATASET)
    return database
