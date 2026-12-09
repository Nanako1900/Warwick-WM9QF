"""Golden test: loader and cleaner on the real dataset (docs/05 §3.1, part of T-GOLD-01).

The expected numbers were computed independently during design (three separate routes,
docs/05 §3). Only the cleaning figures are checked here; the database figures in the same
table belong to the ingestion pipeline.
"""

from pathlib import Path

import pytest

from basket_analytics.config import AppConfig
from basket_analytics.ingestion.cleaner import CleaningResult, DataCleaner
from basket_analytics.ingestion.loader import DataLoader

pytestmark = pytest.mark.golden


@pytest.fixture(scope="module")
def real_result() -> CleaningResult:
    project_root = Path(__file__).resolve().parents[2]
    config = AppConfig.from_file(project_root / "config.toml")
    loaded = DataLoader(config.cleaning.required_columns).load(config.paths.raw_csv)
    return DataCleaner(config.cleaning.date_format).clean(loaded.frame)


def test_raw_and_rejected_rows(real_result: CleaningResult):
    assert real_result.report.raw_rows == 38_765
    assert real_result.report.rejected_rows == 0
    assert real_result.rejected.empty


def test_four_item_names_are_normalised(real_result: CleaningResult):
    assert real_result.report.normalised_names == (
        ("Instant food products", "instant food products"),
        ("UHT-milk", "uht-milk"),
        ("cream cheese ", "cream cheese"),
        ("roll products ", "roll products"),
    )


def test_duplicates_merge_into_quantities(real_result: CleaningResult):
    report = real_result.report

    assert report.merged_duplicates == 759
    assert report.duplicate_groups == 732
    assert report.quantity_distribution == ((1, 37_274), (2, 706), (3, 25), (4, 1))


def test_cleaned_lines_baskets_members_items(real_result: CleaningResult):
    cleaned = real_result.cleaned

    assert real_result.report.basket_lines == 38_006
    assert len(cleaned) == 38_006
    assert int(cleaned["quantity"].sum()) == 38_765
    assert cleaned["basket_key"].nunique() == 14_963
    assert cleaned["member_id"].nunique() == 3_898
    assert cleaned["item_name"].nunique() == 167


def test_date_range(real_result: CleaningResult):
    dates = real_result.cleaned["basket_date"]

    assert dates.min() == "2014-01-01"
    assert dates.max() == "2015-12-30"
    assert dates.nunique() == 728


def test_whole_milk_units_and_baskets(real_result: CleaningResult):
    whole_milk = real_result.cleaned[real_result.cleaned["item_name"] == "whole milk"]

    assert int(whole_milk["quantity"].sum()) == 2_502
    assert len(whole_milk) == 2_363
