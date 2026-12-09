"""Shared pytest fixtures and paths."""

from pathlib import Path

import pytest

from basket_analytics.storage.database import DatabaseManager

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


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
def tmp_db(tmp_path: Path) -> DatabaseManager:
    """A new database with the schema created, unique to each test (docs/05 §2)."""
    database = DatabaseManager(tmp_path / "basket.db")
    database.create_schema()
    return database
