"""Tests for BenchmarkService, which runs every experiment of the ``benchmark`` subcommand.

The synthetic data copy the real basket-size distribution: ``tiny_clean.csv`` has four
baskets of 1, 3, 3 and 4 distinct items, so each scale multiplies those four sizes.
"""

from pathlib import Path

import pandas as pd
import pytest
from tests.support.data import import_frame

from basket_analytics.analytics.benchmark_service import BenchmarkService
from basket_analytics.config import BenchmarkSettings
from basket_analytics.exceptions import StorageError
from basket_analytics.ingestion.cleaner import CLEAN_COLUMNS
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.sql_benchmark import LOOKUPS

SMALL = BenchmarkSettings(scales=(1, 2), candidate_counts=(10, 100), top_k=3, repeats=1, seed=5)


def test_every_experiment_runs_at_every_scale(loaded_db: DatabaseManager):
    report = BenchmarkService(BasketRepository(loaded_db), SMALL).run()

    assert report.settings == SMALL
    assert [(row.scale, row.baskets) for row in report.graph_build] == [(1, 4), (2, 8)]
    assert [(row.order, row.candidates, row.k) for row in report.top_k] == [
        ("random", 10, 3),
        ("random", 100, 3),
        ("ascending", 10, 3),
        ("ascending", 100, 3),
    ]
    assert [(row.scale, row.baskets) for row in report.scales] == [(1, 4), (2, 8)]
    for row in report.scales:
        assert tuple(timing.lookup for timing in row.lookups) == LOOKUPS
        assert all(timing.rows > 0 for timing in row.lookups)


def test_the_graph_and_the_self_join_agree_at_every_scale(loaded_db: DatabaseManager):
    report = BenchmarkService(BasketRepository(loaded_db), SMALL).run()

    for row in report.scales:
        assert row.sql.pairs == row.graph.edges
        assert row.sql.top == tuple((e.first, e.second, e.weight) for e in row.graph.top)
        assert row.agrees
    # One line per distinct item: (1 + 3 + 3 + 4) lines per copy of the data.
    assert [row.sql.basket_lines for row in report.scales] == [11, 22]


def test_reading_the_baskets_from_each_database_is_timed(loaded_db: DatabaseManager):
    report = BenchmarkService(BasketRepository(loaded_db), SMALL).run()

    # The graph's own time starts from baskets in memory; reading them is timed apart.
    assert all(row.read_seconds > 0 for row in report.scales)


def test_synthetic_baskets_keep_the_real_members_and_dates(loaded_db: DatabaseManager):
    report = BenchmarkService(BasketRepository(loaded_db), SMALL).run()

    # Each copy of the data reuses the real (member, date) keys with the member numbers
    # shifted, so member 1 keeps the most baskets (ties go to the lowest number) and the
    # lookups ask for the same member and the same month at every scale.
    for row in report.scales:
        member, date_range, _ = row.lookups
        assert member.parameter == "1"
        assert date_range.parameter == "2015-01-05 to 2015-02-04"


def test_the_synthetic_databases_are_removed(loaded_db: DatabaseManager, tmp_path: Path):
    workspace = tmp_path / "benchmark"
    workspace.mkdir()

    BenchmarkService(BasketRepository(loaded_db), SMALL).run(workspace)

    assert list(workspace.iterdir()) == []


def skewed_frame() -> pd.DataFrame:
    """Thirty two-item baskets: milk in every one, each of ten other items in three."""
    others = [f"item {letter}" for letter in "abcdefghij"]
    day = "2015-01-05"
    lines = [
        (f"{member}_{day}", member, day, item, 1)
        for member in range(1, 31)
        for item in ("milk", others[member % len(others)])
    ]
    return pd.DataFrame(lines, columns=list(CLEAN_COLUMNS))


def test_synthetic_items_follow_the_real_item_frequencies(tmp_db: DatabaseManager):
    import_frame(tmp_db, skewed_frame())

    report = BenchmarkService(BasketRepository(tmp_db), SMALL).run()

    # Drawn by frequency, milk (weight 30 against 3) stays the commonest item and is in the
    # heaviest pairs at every scale; drawn uniformly it would be one of eleven equal items.
    for row in report.scales:
        _, _, item = row.lookups
        assert item.parameter == "milk"
        assert all("milk" in (first, second) for first, second, _ in row.sql.top)


def test_nothing_to_measure_without_data(tmp_db: DatabaseManager):
    with pytest.raises(StorageError, match="no basket data"):
        BenchmarkService(BasketRepository(tmp_db), SMALL).run()
