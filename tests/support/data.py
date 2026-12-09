"""Helpers that put test data into a database without going through the CSV pipeline."""

from datetime import UTC, datetime

import pandas as pd

from basket_analytics.models import ImportRun, ImportRunInfo
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

TEST_IMPORT_TIME = datetime(2026, 12, 9, 10, 30, tzinfo=UTC)


def run_info_for(cleaned: pd.DataFrame, source_file: str = "test.csv") -> ImportRunInfo:
    """Describe an import of ``cleaned`` with plausible, internally consistent counts."""
    units = int(cleaned["quantity"].sum())
    return ImportRunInfo(
        source_file=source_file,
        source_md5="0" * 32,
        imported_at=TEST_IMPORT_TIME,
        raw_rows=units,
        rejected_rows=0,
        merged_duplicates=units - len(cleaned),
        basket_lines=len(cleaned),
    )


def import_frame(database: DatabaseManager, cleaned: pd.DataFrame) -> ImportRun:
    """Replace the contents of ``database`` (schema already created) with ``cleaned``."""
    return BasketRepository(database).replace_all(cleaned, run_info_for(cleaned))
