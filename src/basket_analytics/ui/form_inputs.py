"""Turning what the user typed into checked values for the services (docs/02 §6 rule 1, EXT-4).

Every page passes its raw widget values through these functions before calling a service.
Values are checked and normalised by :class:`~basket_analytics.validation.InputValidator`;
what that class does not cover (a value that must be given, a range whose ends are reversed)
is checked here with the same exception, :class:`InvalidInputError`, so the page shows one
kind of message for every input problem. The module does not import Streamlit.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import TypeVar

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import BasketFilter, SqlValue
from basket_analytics.validation import InputValidator

FIRST_PAGE = 1
ITEM_PARAMETER = "item"
LIMIT_PARAMETER = "n"

_Value = TypeVar("_Value")
_Ordered = TypeVar("_Ordered", date, int)


@dataclass(frozen=True)
class FilterInputs:
    """The raw values of the Browse page's filter form; ``""`` and ``None`` mean "not set".

    Text fields come from text boxes and are checked here; the numbers come from number
    boxes that already restrict them to whole numbers in range.
    """

    member: str = ""
    item_contains: str = ""
    date_from: str = ""
    date_to: str = ""
    year: int | None = None
    month: int | None = None
    min_size: int | None = None
    max_size: int | None = None
    min_item_baskets: int | None = None


def basket_filter(inputs: FilterInputs, validator: InputValidator) -> BasketFilter:
    """Check the six filter criteria of FR-4.8 and FR-4.9 and combine them into a filter.

    Raises:
        InvalidInputError: If a member number, item text or date is not valid, or a range
            ends before it starts.
    """
    member = optional_text(inputs.member)
    item = optional_text(inputs.item_contains)
    first = _optional_date(inputs.date_from, validator)
    last = _optional_date(inputs.date_to, validator)
    _check_order(first, last, "The 'from' date {low} is after the 'to' date {high}.")
    _check_order(
        inputs.min_size,
        inputs.max_size,
        "The smallest basket size {low} is larger than the largest basket size {high}.",
    )
    return BasketFilter(
        member_id=None if member is None else validator.validate_member_id(member),
        item_contains=None if item is None else validator.validate_item_name(item),
        date_from=first,
        date_to=last,
        year=inputs.year,
        month=inputs.month,
        min_size=inputs.min_size,
        max_size=inputs.max_size,
        min_item_baskets=inputs.min_item_baskets,
    )


def chosen_item(
    existing: str | None, new_item: bool, new_name: str, validator: InputValidator
) -> str:
    """The item a form refers to: one picked from the list, or a new one typed by the user.

    Args:
        existing: The item picked from the list of existing items, if any.
        new_item: Whether the user ticked "new item" (docs/02 §5.1).
        new_name: The name typed for a new item; used only if ``new_item`` is set.
        validator: Normalises the typed name.

    Raises:
        InvalidInputError: If no item was picked, or the new name is not valid.
    """
    if new_item:
        return validator.validate_item_name(new_name)
    return required(existing, "Choose an item from the list, or tick 'New item' and type a name.")


def query_parameters(raw: Mapping[str, SqlValue], validator: InputValidator) -> dict[str, SqlValue]:
    """Check the parameters of a named query as typed on the SQL page.

    An item name is normalised like everywhere else, and the number of rows ``n`` is checked
    as k; the other parameters come from boxes that only offer valid values.

    Raises:
        InvalidInputError: If the item name or ``n`` is not valid.
    """
    checked = dict(raw)
    item = checked.get(ITEM_PARAMETER)
    if isinstance(item, str):
        checked[ITEM_PARAMETER] = validator.validate_item_name(item)
    limit = checked.get(LIMIT_PARAMETER)
    if isinstance(limit, int):
        checked[LIMIT_PARAMETER] = validator.validate_top_k(limit)
    return checked


def required(value: _Value | None, message: str) -> _Value:
    """Return ``value``, or raise :class:`InvalidInputError` with ``message`` if it is missing."""
    if value is None:
        raise InvalidInputError(message)
    return value


def optional_text(text: str) -> str | None:
    """Text with surrounding whitespace removed, or ``None`` if nothing is left."""
    stripped = text.strip()
    return stripped or None


def page_count(total: int, page_size: int) -> int:
    """Number of pages needed for ``total`` rows; at least one, so an empty table has a page."""
    return max(FIRST_PAGE, math.ceil(total / page_size))


def page_offset(page: int, page_size: int) -> int:
    """Rows to skip to reach the first row of ``page`` (counted from 1)."""
    return (page - FIRST_PAGE) * page_size


def _optional_date(text: str, validator: InputValidator) -> date | None:
    stripped = optional_text(text)
    return None if stripped is None else validator.validate_date(stripped)


def _check_order(low: _Ordered | None, high: _Ordered | None, message: str) -> None:
    """Raise ``message`` (with ``{low}`` and ``{high}`` filled in) if the range is reversed."""
    if low is not None and high is not None and low > high:
        raise InvalidInputError(message.format(low=low, high=high))
