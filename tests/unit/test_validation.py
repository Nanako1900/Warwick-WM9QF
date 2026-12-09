"""Tests for InputValidator and the shared normalisation helpers (EXT-4, T-VAL-01)."""

from datetime import date, datetime

import pytest

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.validation import (
    MAX_ITEM_NAME_LENGTH,
    SQLITE_MAX_INTEGER,
    InputValidator,
    normalise_item_name,
    parse_positive_int,
)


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


@pytest.mark.parametrize(("raw", "expected"), [("3", 3), (1, 1), (" 12 ", 12)])
def test_quantity_accepts_positive_whole_numbers(
    validator: InputValidator, raw: str | int, expected: int
):
    assert validator.validate_quantity(raw) == expected


@pytest.mark.parametrize("raw", ["0", 0, -1, "x", "2.5", False])
def test_quantity_rejects_invalid(validator: InputValidator, raw: str | int):
    with pytest.raises(InvalidInputError, match="Quantity"):
        validator.validate_quantity(raw)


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


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("12", 12), (" 12 ", 12), ("0", None), ("-1", None), ("abc", None), ("", None), ("+4", None)],
)
def test_parse_positive_int(raw: str, expected: int | None):
    assert parse_positive_int(raw) == expected


def test_parse_positive_int_rejects_values_beyond_sqlite_integer():
    assert parse_positive_int(str(SQLITE_MAX_INTEGER)) == SQLITE_MAX_INTEGER
    assert parse_positive_int(str(SQLITE_MAX_INTEGER + 1)) is None
