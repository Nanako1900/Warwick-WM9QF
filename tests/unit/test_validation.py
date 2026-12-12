"""Tests for InputValidator and the shared normalisation helpers (EXT-4)."""

from datetime import date, datetime

import pytest

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.validation import (
    MAX_ITEM_NAME_LENGTH,
    MAX_QUANTITY,
    MIN_BASKET_DATE,
    SQLITE_MAX_INTEGER,
    InputValidator,
    normalise_item_name,
    parse_positive_int,
)

TODAY = date(2016, 3, 1)  # a fixed "today", so the basket-date tests never read the clock


@pytest.fixture
def validator() -> InputValidator:
    return InputValidator()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1808", 1808), (" 42 ", 42), (7, 7), ("007", 7), (SQLITE_MAX_INTEGER, SQLITE_MAX_INTEGER)],
)
def test_member_id_accepts_and_normalises(validator: InputValidator, raw: str | int, expected: int):
    assert validator.validate_member_id(raw) == expected


@pytest.mark.parametrize(
    "raw", ["abc", "", "   ", "0", "-3", "1.5", "1e3", "١٢", 0, -1, True, SQLITE_MAX_INTEGER + 1]
)
def test_member_id_rejects_invalid(validator: InputValidator, raw: str | int):
    with pytest.raises(InvalidInputError, match="Member number"):
        validator.validate_member_id(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2015-01-05", date(2015, 1, 5)),
        (" 2015-12-30 ", date(2015, 12, 30)),
        (date(2014, 1, 1), date(2014, 1, 1)),
        (datetime(2014, 1, 1, 13, 30), date(2014, 1, 1)),
    ],
)
def test_date_accepts_iso_and_date_objects(
    validator: InputValidator, raw: str | date, expected: date
):
    result = validator.validate_date(raw)

    assert result == expected
    assert type(result) is date


@pytest.mark.parametrize("raw", ["2015-02-30", "05-01-2015", "2015/01/05", "", "tomorrow"])
def test_date_rejects_invalid(validator: InputValidator, raw: str):
    with pytest.raises(InvalidInputError, match="Date"):
        validator.validate_date(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (MIN_BASKET_DATE, date(2000, 1, 1)),
        ("2000-01-01", date(2000, 1, 1)),
        (date(2015, 7, 21), date(2015, 7, 21)),
        (TODAY, TODAY),
        (" 2016-03-01 ", TODAY),
    ],
    ids=["minimum", "minimum-as-text", "inside", "today", "today-as-text"],
)
def test_basket_date_accepts_every_day_from_the_minimum_to_today(
    validator: InputValidator, raw: str | date, expected: date
):
    assert validator.validate_basket_date(raw, today=TODAY) == expected


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        (date(1999, 12, 31), "1999-12-31"),
        ("1999-12-31", "1999-12-31"),
        (date(2016, 3, 2), "2016-03-02"),
        ("2016-03-02", "2016-03-02"),
        ("1900-01-01", "1900-01-01"),
        ("0215-01-05", "0215-01-05"),
        (date.max, "9999-12-31"),
    ],
    ids=[
        "day-before-minimum",
        "day-before-minimum-as-text",
        "day-after-today",
        "day-after-today-as-text",
        "1900",
        "year-typed-0215",
        "last-representable-day",
    ],
)
def test_basket_date_outside_the_minimum_and_today_is_refused_with_both_bounds(
    validator: InputValidator, raw: str | date, shown: str
):
    with pytest.raises(InvalidInputError) as refused:
        validator.validate_basket_date(raw, today=TODAY)

    assert str(refused.value) == (
        f"Basket date must be from 2000-01-01 to today (2016-03-01), got {shown}."
    )


@pytest.mark.parametrize("raw", ["2015-02-30", "05-01-2015", "", "tomorrow"])
def test_basket_date_that_is_not_a_date_keeps_the_calendar_date_message(
    validator: InputValidator, raw: str
):
    with pytest.raises(InvalidInputError, match="Date must be a real calendar date in the form"):
        validator.validate_basket_date(raw, today=TODAY)


@pytest.mark.parametrize(("raw", "expected"), [("3", 3), (1, 1), (" 12 ", 12)])
def test_quantity_accepts_positive_whole_numbers(
    validator: InputValidator, raw: str | int, expected: int
):
    assert validator.validate_quantity(raw) == expected


@pytest.mark.parametrize("raw", ["0", 0, -1, "x", "2.5", False])
def test_quantity_rejects_invalid(validator: InputValidator, raw: str | int):
    with pytest.raises(InvalidInputError, match="Quantity"):
        validator.validate_quantity(raw)


def test_quantity_accepts_the_largest_quantity_of_a_line(validator: InputValidator):
    assert validator.validate_quantity(MAX_QUANTITY) == MAX_QUANTITY
    assert validator.validate_quantity(f"{MAX_QUANTITY}") == MAX_QUANTITY


@pytest.mark.parametrize(
    "raw", [MAX_QUANTITY + 1, str(MAX_QUANTITY + 1), SQLITE_MAX_INTEGER, str(SQLITE_MAX_INTEGER)]
)
def test_quantity_above_the_largest_quantity_of_a_line_is_refused(
    validator: InputValidator, raw: str | int
):
    with pytest.raises(InvalidInputError, match="Quantity must be a whole number from 1 to 1,000"):
        validator.validate_quantity(raw)


def test_the_largest_quantity_of_a_line_is_far_above_the_real_data_and_small():
    # The real data hold at most 4 of one item in one basket; every unit of a line becomes a
    # row the null model shuffles, so the limit must stay small.
    assert 4 < MAX_QUANTITY <= 1_000


@pytest.mark.parametrize(("raw", "expected"), [("5", 5), (1, 1), (167, 167)])
def test_top_k_accepts_positive_whole_numbers(
    validator: InputValidator, raw: str | int, expected: int
):
    assert validator.validate_top_k(raw) == expected


@pytest.mark.parametrize("raw", ["0", 0, -2, "ten", ""])
def test_top_k_rejects_invalid(validator: InputValidator, raw: str | int):
    with pytest.raises(InvalidInputError, match="k"):
        validator.validate_top_k(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" Whole  Milk ", "whole milk"),
        ("UHT-milk", "uht-milk"),
        ("cream cheese ", "cream cheese"),
        ("rolls/buns", "rolls/buns"),
        ("tab\tand\nnewline", "tab and newline"),
    ],
)
def test_item_name_is_normalised(validator: InputValidator, raw: str, expected: str):
    assert validator.validate_item_name(raw) == expected
    assert normalise_item_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "x" * (MAX_ITEM_NAME_LENGTH + 1)])
def test_item_name_rejects_invalid(validator: InputValidator, raw: str):
    with pytest.raises(InvalidInputError, match="Item name"):
        validator.validate_item_name(raw)


@pytest.mark.parametrize("raw", ["bell\x07", "nul\x00", "\x1b[31mred", "del\x7f", "a;b", "milk;"])
def test_item_name_rejects_control_characters_and_the_basket_separator(
    validator: InputValidator, raw: str
):
    # A control character cannot be written to an Excel sheet, and ";" separates the items
    # of a basket in the AI-ready transaction list.
    with pytest.raises(InvalidInputError, match=r"control character or ';'"):
        validator.validate_item_name(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("12", 12), (" 12 ", 12), ("0", None), ("-1", None), ("abc", None), ("", None), ("+4", None)],
)
def test_parse_positive_int(raw: str, expected: int | None):
    assert parse_positive_int(raw) == expected


def test_parse_positive_int_rejects_values_beyond_sqlite_integer():
    assert parse_positive_int(str(SQLITE_MAX_INTEGER)) == SQLITE_MAX_INTEGER
    assert parse_positive_int(str(SQLITE_MAX_INTEGER + 1)) is None
