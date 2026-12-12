"""Tests for DataCleaner (FR-2.2 to FR-2.7, NFR-10)."""

from pathlib import Path

import pandas as pd
import pytest

from basket_analytics.exceptions import InvalidInputError, MissingColumnsError
from basket_analytics.ingestion.cleaner import (
    CLEAN_COLUMNS,
    INVALID_DATE,
    INVALID_ITEM,
    INVALID_MEMBER,
    MISSING_VALUE,
    REJECT_COLUMNS,
    CleaningResult,
    DataCleaner,
)
from basket_analytics.ingestion.loader import DataLoader
from basket_analytics.models import StepRowCount
from basket_analytics.validation import MAX_QUANTITY

SOURCE_COLUMNS = ["Member_number", "Date", "itemDescription"]


def raw(*rows: tuple[str | None, str | None, str | None]) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=SOURCE_COLUMNS, dtype="str")


def clean(*rows: tuple[str | None, str | None, str | None]) -> CleaningResult:
    return DataCleaner().clean(raw(*rows))


def reasons(result: CleaningResult) -> list[str]:
    return result.rejected["reason"].tolist()


def records(frame: pd.DataFrame) -> list[tuple[object, ...]]:
    return [tuple(row) for row in frame.itertuples(index=False)]


@pytest.fixture
def cleaner() -> DataCleaner:
    return DataCleaner()


# --------------------------------------------------------------------------- step 1: columns


def test_missing_column_raises_naming_it(cleaner: DataCleaner):
    frame = pd.DataFrame({"Member_number": ["1"], "itemDescription": ["milk"]})

    with pytest.raises(MissingColumnsError, match="'Date'"):
        cleaner.clean(frame)


def test_column_names_are_stripped_and_extra_columns_dropped(cleaner: DataCleaner):
    frame = pd.DataFrame(
        {" Member_number ": ["1"], "Date ": ["05-01-2015"], "itemDescription": ["milk"], "x": ["y"]}
    )

    validated = cleaner.validate_columns(frame)

    assert list(validated.columns) == SOURCE_COLUMNS


# --------------------------------------------------------------------------- step 2: missing


@pytest.mark.parametrize(
    "row",
    [
        ("1", "05-01-2015", ""),
        ("1", "05-01-2015", "   "),
        ("", "05-01-2015", "milk"),
        ("1", " ", "milk"),
        ("1", "05-01-2015", None),
        (None, None, None),
    ],
)
def test_clean_01_empty_values_are_quarantined_as_missing(
    row: tuple[str | None, str | None, str | None],
):
    result = clean(row, ("2", "05-01-2015", "milk"))

    assert reasons(result) == [MISSING_VALUE]
    assert result.report.missing_values == 1
    assert len(result.cleaned) == 1


def test_clean_01_quarantined_row_keeps_original_values():
    result = clean(("4", "05-01-2015", "   "))

    assert list(result.rejected.columns) == list(REJECT_COLUMNS)
    assert records(result.rejected) == [("4", "05-01-2015", "   ", MISSING_VALUE)]


# --------------------------------------------------------------------------- step 3: member


@pytest.mark.parametrize("member", ["abc", "0", "-1", "1.5", "1e3", "12a"])
def test_clean_02_invalid_member_is_quarantined(member: str):
    result = clean((member, "05-01-2015", "milk"))

    assert reasons(result) == [INVALID_MEMBER]
    assert result.report.invalid_members == 1
    assert result.cleaned.empty


def test_member_number_with_surrounding_spaces_and_leading_zeros_is_accepted():
    result = clean((" 0042 ", "05-01-2015", "milk"))

    assert result.cleaned["member_id"].tolist() == [42]


# --------------------------------------------------------------------------- step 4: dates


def test_clean_03_invalid_dates_are_quarantined():
    result = clean(("1", "31-02-2015", "milk"), ("2", "2015/01/05", "milk"))

    assert reasons(result) == [INVALID_DATE, INVALID_DATE]
    assert result.report.invalid_dates == 2


def test_clean_04_dates_are_day_first_and_iso_formatted():
    result = clean(("1", "05-01-2015", "milk"), ("2", "12-01-2015", "milk"))

    assert sorted(result.cleaned["basket_date"].tolist()) == ["2015-01-05", "2015-01-12"]


def test_date_format_is_configurable():
    result = DataCleaner(date_format="%Y-%m-%d").clean(raw(("1", "2015-01-05", "milk")))

    assert result.cleaned["basket_date"].tolist() == ["2015-01-05"]


@pytest.mark.parametrize("date_format", ["%Q", "%d-%m", "%Y", "%H:%M"])
def test_a_date_format_that_cannot_read_a_full_date_is_refused(date_format: str):
    with pytest.raises(InvalidInputError, match="day, month and year"):
        DataCleaner(date_format)


@pytest.mark.parametrize("day", [" 05-01-2015 ", "05-01-2015\t", "  5-1-2015"])
def test_spaces_around_a_date_are_ignored(day: str):
    result = clean(("1", day, "milk"))

    assert result.rejected.empty
    assert result.cleaned["basket_date"].tolist() == ["2015-01-05"]


def test_dates_without_zero_padding_are_accepted():
    result = clean(("1", "5-1-2015", "milk"))

    assert result.cleaned["basket_date"].tolist() == ["2015-01-05"]


def test_no_plausibility_range_is_enforced_on_dates():
    result = clean(("1", "01-01-1500", "milk"))

    assert result.cleaned["basket_date"].tolist() == ["1500-01-01"]


def test_row_failing_two_checks_is_rejected_by_the_first():
    result = clean(("abc", "31-02-2015", "milk"))

    assert reasons(result) == [INVALID_MEMBER]


# --------------------------------------------------------------------------- step 5: names


def test_clean_05_item_names_are_normalised():
    result = clean(("1", "05-01-2015", " Whole  Milk "))

    assert result.cleaned["item_name"].tolist() == ["whole milk"]
    assert result.report.normalised_names == ((" Whole  Milk ", "whole milk"),)


@pytest.mark.parametrize("name", ["bell\x07", "nul\x00 char", " \x1b[31mred", "milk;bread"])
def test_item_names_with_a_control_character_or_the_separator_are_quarantined(name: str):
    result = clean(("1", "05-01-2015", name), ("2", "05-01-2015", "milk"))

    assert records(result.rejected) == [("1", "05-01-2015", name, INVALID_ITEM)]
    assert result.report.invalid_items == 1
    assert result.report.rejected_rows == 1
    assert result.cleaned["item_name"].tolist() == ["milk"]
    assert result.report.steps[4] == StepRowCount("normalise_item_names", 2, 1)


def test_tabs_and_line_breaks_inside_a_name_become_one_space():
    result = clean(("1", "05-01-2015", "whole\tmilk\r\n"))

    assert result.cleaned["item_name"].tolist() == ["whole milk"]
    assert result.rejected.empty


# --------------------------------------------------------------------------- step 6: duplicates


def test_clean_06_three_identical_rows_merge_into_quantity_three():
    row = ("1", "05-01-2015", "milk")

    result = clean(row, row, row)

    assert records(result.cleaned) == [("1_2015-01-05", 1, "2015-01-05", "milk", 3)]
    assert result.report.merged_duplicates == 2
    assert result.report.duplicate_groups == 1
    assert result.report.quantity_distribution == ((3, 1),)


def test_clean_07_rows_duplicated_only_after_normalisation_are_merged():
    result = clean(("1", "05-01-2015", "milk"), ("1", "05-01-2015", " MILK "))

    assert records(result.cleaned) == [("1_2015-01-05", 1, "2015-01-05", "milk", 2)]


def test_as_many_identical_rows_as_the_largest_quantity_merge_into_one_line():
    row = ("1", "05-01-2015", "milk")

    result = clean(*[row] * MAX_QUANTITY)

    assert records(result.cleaned) == [("1_2015-01-05", 1, "2015-01-05", "milk", MAX_QUANTITY)]


def test_more_identical_rows_than_one_line_may_hold_stop_the_import_naming_the_line():
    # Every row is valid on its own, so none is quarantined; the merged line cannot be stored.
    rows = [("7", "05-01-2015", "milk")] * (MAX_QUANTITY + 1) + [("8", "05-01-2015", "jam")]

    with pytest.raises(
        InvalidInputError,
        match=r"1,001 rows for member 7, 2015-01-05, 'milk'.*at most 1,000.*Nothing was imported",
    ):
        clean(*rows)


def test_every_line_over_the_limit_is_counted_in_the_message():
    rows = [("7", "05-01-2015", "milk"), ("7", "05-01-2015", "jam")] * (MAX_QUANTITY + 1)

    with pytest.raises(InvalidInputError, match=r"'jam', .* \(2 lines are over it\)"):
        clean(*rows)


def test_same_item_on_another_day_or_member_is_not_merged():
    result = clean(
        ("1", "05-01-2015", "milk"), ("1", "06-01-2015", "milk"), ("2", "05-01-2015", "milk")
    )

    assert result.cleaned["quantity"].tolist() == [1, 1, 1]
    assert result.report.merged_duplicates == 0


# --------------------------------------------------------------------------- step 7: keys


def test_clean_08_basket_key_combines_member_and_iso_date():
    result = clean(
        ("1808", "21-07-2015", "milk"),
        ("1808", "21-07-2015", "bread"),
        ("1808", "22-07-2015", "jam"),
    )

    keys = dict(zip(result.cleaned["item_name"], result.cleaned["basket_key"], strict=True))
    assert keys == {"bread": "1808_2015-07-21", "milk": "1808_2015-07-21", "jam": "1808_2015-07-22"}


# --------------------------------------------------------------------------- whole pipeline


def test_clean_09_input_frame_is_not_modified(cleaner: DataCleaner, tiny_dirty_csv: Path):
    frame = DataLoader().load(tiny_dirty_csv).frame
    before = frame.copy(deep=True)

    cleaner.clean(frame)

    pd.testing.assert_frame_equal(frame, before)


def test_clean_09_individual_steps_do_not_modify_their_input(cleaner: DataCleaner):
    frame = raw(("1", "05-01-2015", " Milk "), ("x", "05-01-2015", ""))
    before = frame.copy(deep=True)

    kept, _ = cleaner.reject_missing_values(cleaner.validate_columns(frame))
    kept_before = kept.copy(deep=True)
    cleaner.parse_member_ids(kept)

    pd.testing.assert_frame_equal(frame, before)
    pd.testing.assert_frame_equal(kept, kept_before)


def test_clean_10_accepted_plus_rejected_equals_input(cleaner: DataCleaner, tiny_dirty_csv: Path):
    result = cleaner.clean(DataLoader().load(tiny_dirty_csv).frame)

    assert result.cleaned["quantity"].sum() + len(result.rejected) == 24
    assert result.report.units + result.report.rejected_rows == result.report.raw_rows


def test_output_columns_and_types(cleaner: DataCleaner, tiny_clean_csv: Path):
    cleaned = cleaner.clean(DataLoader().load(tiny_clean_csv).frame).cleaned

    assert list(cleaned.columns) == list(CLEAN_COLUMNS)
    assert pd.api.types.is_integer_dtype(cleaned["member_id"])
    assert pd.api.types.is_integer_dtype(cleaned["quantity"])
    assert pd.api.types.is_string_dtype(cleaned["basket_date"])
    assert list(cleaned.index) == list(range(len(cleaned)))


def test_output_is_sorted_by_date_member_and_item(cleaner: DataCleaner, tiny_clean_csv: Path):
    cleaned = cleaner.clean(DataLoader().load(tiny_clean_csv).frame).cleaned

    order = cleaned[["basket_date", "member_id", "item_name"]].values.tolist()
    assert order == sorted(order)


def test_header_only_input_gives_empty_outputs(cleaner: DataCleaner):
    result = cleaner.clean(raw())

    assert result.cleaned.empty
    assert list(result.cleaned.columns) == list(CLEAN_COLUMNS)
    assert result.rejected.empty
    assert result.report.raw_rows == 0
    assert result.report.basket_lines == 0
    assert result.report.quantity_distribution == ()


def test_tiny_clean_fixture(cleaner: DataCleaner, tiny_clean_csv: Path):
    result = cleaner.clean(DataLoader().load(tiny_clean_csv).frame)
    report = result.report

    assert (report.raw_rows, report.rejected_rows, report.basket_lines) == (12, 0, 11)
    assert report.normalised_names == ()
    assert (report.duplicate_groups, report.merged_duplicates) == (1, 1)
    assert report.quantity_distribution == ((1, 10), (2, 1))
    assert result.cleaned["basket_key"].nunique() == 4
    assert result.cleaned["member_id"].nunique() == 3
    assert sorted(result.cleaned["item_name"].unique()) == [
        "bread",
        "butter",
        "eggs",
        "jam",
        "milk",
    ]
    assert result.cleaned["basket_date"].min() == "2015-01-05"
    assert result.cleaned["basket_date"].max() == "2015-07-21"


def test_tiny_dirty_fixture_counts(cleaner: DataCleaner, tiny_dirty_csv: Path):
    report = cleaner.clean(DataLoader().load(tiny_dirty_csv).frame).report

    assert report.raw_rows == 24
    assert (report.missing_values, report.invalid_members, report.invalid_dates) == (3, 2, 2)
    assert report.invalid_items == 0
    assert report.rejected_rows == 7
    assert report.normalised_names == (
        (" Bread ", "bread"),
        (" Whole  Milk ", "whole milk"),
        ("MILK", "milk"),
        ("NA", "na"),
        ("milk ", "milk"),
    )
    assert (report.duplicate_groups, report.merged_duplicates) == (3, 4)
    assert report.quantity_distribution == ((1, 10), (2, 2), (3, 1))
    assert report.basket_lines == 13
    assert report.steps == (
        StepRowCount("validate_columns", 24, 24),
        StepRowCount("reject_missing_values", 24, 21),
        StepRowCount("parse_member_ids", 21, 19),
        StepRowCount("parse_dates", 19, 17),
        StepRowCount("normalise_item_names", 17, 17),
        StepRowCount("merge_duplicates", 17, 13),
        StepRowCount("add_basket_keys", 13, 13),
    )


def test_tiny_dirty_fixture_outputs(cleaner: DataCleaner, tiny_dirty_csv: Path):
    result = cleaner.clean(DataLoader().load(tiny_dirty_csv).frame)

    assert records(result.rejected) == [
        ("4", "05-01-2015", "", MISSING_VALUE),
        ("", "12-01-2015", "milk", MISSING_VALUE),
        ("5", "   ", "bread", MISSING_VALUE),
        ("abc", "12-01-2015", "milk", INVALID_MEMBER),
        ("0", "12-01-2015", "milk", INVALID_MEMBER),
        ("6", "31-02-2015", "milk", INVALID_DATE),
        ("7", "2015/01/05", "milk", INVALID_DATE),
    ]
    quantities = {
        (key, item): quantity
        for key, item, quantity in result.cleaned[["basket_key", "item_name", "quantity"]].values
    }
    assert quantities[("1_2015-01-05", "bread")] == 2
    assert quantities[("1_2015-01-05", "milk")] == 2
    assert quantities[("2_2015-01-05", "milk")] == 3
    assert quantities[("8_2015-07-21", "whole milk")] == 1
    assert quantities[("8_2015-07-21", "na")] == 1
    assert result.cleaned["basket_key"].nunique() == 5
    assert result.cleaned["member_id"].nunique() == 4
    assert result.cleaned["item_name"].nunique() == 7


def test_blank_lines_are_not_rows_and_short_rows_are_quarantined(
    cleaner: DataCleaner, tmp_path: Path
):
    path = tmp_path / "gaps.csv"
    path.write_text(
        "Member_number,Date,itemDescription\n1,05-01-2015,milk\n\n2,05-01-2015\n",
        encoding="utf-8",
    )

    result = cleaner.clean(DataLoader().load(path).frame)

    assert result.report.raw_rows == 2
    assert records(result.rejected) == [("2", "05-01-2015", "", MISSING_VALUE)]
    assert result.report.basket_lines == 1
