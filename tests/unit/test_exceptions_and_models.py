"""Tests for the exception hierarchy and the frozen domain objects."""

import dataclasses
from datetime import date

import pytest

from basket_analytics.exceptions import (
    BasketSystemError,
    ConfigError,
    DataLoadError,
    ExportError,
    InvalidInputError,
    MissingColumnsError,
    QueryError,
    RecordConflictError,
    RecordNotFoundError,
)
from basket_analytics.models import (
    Basket,
    BasketFilter,
    BasketLine,
    CleaningReport,
    DatasetSummary,
    Recommendation,
    StepRowCount,
)


@pytest.mark.parametrize(
    "error_type",
    [
        ConfigError,
        DataLoadError,
        InvalidInputError,
        RecordNotFoundError,
        RecordConflictError,
        QueryError,
        ExportError,
    ],
)
def test_every_domain_error_is_a_basket_system_error(error_type: type[Exception]):
    assert issubclass(error_type, BasketSystemError)


def test_missing_columns_error_is_a_data_load_error_listing_the_columns():
    error = MissingColumnsError(("Date", "Member_number"), source="file.csv")

    assert isinstance(error, DataLoadError)
    assert error.missing == ("Date", "Member_number")
    assert "Date" in str(error)
    assert "Member_number" in str(error)
    assert "file.csv" in str(error)


def make_line(item_id: int = 1, item_name: str = "milk", quantity: int = 1) -> BasketLine:
    return BasketLine(
        basket_id=1,
        basket_key="1808_2015-07-21",
        member_id=1808,
        basket_date=date(2015, 7, 21),
        item_id=item_id,
        item_name=item_name,
        quantity=quantity,
    )


def make_report() -> CleaningReport:
    return CleaningReport(
        raw_rows=11,
        basket_lines=6,
        steps=(StepRowCount("validate_columns", 11, 11), StepRowCount("merge_duplicates", 7, 6)),
        missing_values=1,
        invalid_members=1,
        invalid_dates=1,
        invalid_items=1,
        duplicate_groups=1,
        merged_duplicates=1,
        normalised_names=(("UHT-milk", "uht-milk"),),
        quantity_distribution=((1, 5), (2, 1)),
    )


def test_domain_objects_are_frozen():
    line = make_line()
    objects = [
        line,
        Basket(basket_id=1, member_id=1808, basket_date=date(2015, 7, 21), lines=(line,)),
        BasketFilter(member_id=1808),
        make_report(),
        DatasetSummary(
            units=12,
            basket_lines=11,
            members=3,
            items=5,
            baskets=4,
            first_date=date(2015, 1, 5),
            last_date=date(2015, 7, 21),
        ),
        Recommendation(item="bread", together=3, confidence=0.75, lift=1.0),
    ]

    for obj in objects:
        field_name = dataclasses.fields(obj)[0].name
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, field_name, None)


def test_basket_filter_fields_default_to_none():
    basket_filter = BasketFilter()

    assert all(getattr(basket_filter, f.name) is None for f in dataclasses.fields(basket_filter))
    assert [f.name for f in dataclasses.fields(basket_filter)] == [
        "member_id",
        "item_contains",
        "date_from",
        "date_to",
        "year",
        "month",
        "min_size",
        "max_size",
        "min_item_baskets",
    ]


def test_basket_line_fields_match_the_view_columns():
    assert [f.name for f in dataclasses.fields(BasketLine)] == [
        "basket_id",
        "basket_key",
        "member_id",
        "basket_date",
        "item_id",
        "item_name",
        "quantity",
    ]


def test_cleaning_report_derived_counts():
    report = make_report()

    assert report.rejected_rows == 4
    assert report.units == 7
    assert report.units + report.rejected_rows == report.raw_rows
    assert report.normalised_name_count == 1
