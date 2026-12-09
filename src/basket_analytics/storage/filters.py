"""Turning a :class:`BasketFilter` into a SQL ``WHERE`` clause (docs/03 §6, FR-3.9).

Every field that is set contributes one fixed SQL fragment with ``?`` placeholders; values
supplied by the user only ever appear in the parameter list, never in the SQL text. The
fragments refer to the columns of the ``v_basket_lines`` view, and the conditions are
combined with ``AND`` in the order of the fields of :class:`BasketFilter`.

Two choices follow from measured query plans (docs/03 §4 and §6):

- the item-name match finds the matching items first (``item_id IN (SELECT ... LIKE ?)``).
  Matching ``item_name LIKE ?`` on the view directly gives the same rows, but with the fixed
  ``ORDER BY basket_date`` of ``find_lines`` SQLite then walks every basket in date order
  (``SCAN b USING INDEX idx_baskets_date``) instead of using ``idx_basket_items_item``;
- a year or month becomes a date range computed here, so it can use ``idx_baskets_date``;
  ``strftime('%m', basket_date) = ?`` compares text with an integer and is always false.
"""

import calendar
from dataclasses import dataclass
from datetime import date

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import BasketFilter, SqlValue

LIKE_ESCAPE = "\\"
"""Escape character declared in the ``LIKE ... ESCAPE`` clause."""

_LIKE_WILDCARDS = ("%", "_")
_LIKE_ANY = "%"
_WHERE = "WHERE "
_AND = " AND "
_JANUARY = 1
_DECEMBER = 12
_FIRST_DAY = 1

_MEMBER = "member_id = ?"
_ITEM_CONTAINS = "item_id IN (SELECT item_id FROM items WHERE name LIKE ? ESCAPE '\\')"
_ITEM_IN_BASKETS = (
    "item_id IN (SELECT item_id FROM basket_items GROUP BY item_id HAVING COUNT(*) >= ?)"
)


@dataclass(frozen=True)
class _RangeFragments:
    """The three fixed fragments for a closed range with optional ends."""

    between: str
    at_least: str
    at_most: str


_DATE_RANGE = _RangeFragments(
    between="basket_date BETWEEN ? AND ?",
    at_least="basket_date >= ?",
    at_most="basket_date <= ?",
)
_SIZE_RANGE = _RangeFragments(
    between=(
        "basket_id IN (SELECT basket_id FROM v_basket_summary WHERE distinct_items BETWEEN ? AND ?)"
    ),
    at_least="basket_id IN (SELECT basket_id FROM v_basket_summary WHERE distinct_items >= ?)",
    at_most="basket_id IN (SELECT basket_id FROM v_basket_summary WHERE distinct_items <= ?)",
)

_Condition = tuple[str, tuple[SqlValue, ...]]


@dataclass(frozen=True)
class WhereClause:
    """A ``WHERE`` clause and the values for its placeholders.

    Attributes:
        sql: ``"WHERE ..."``, or an empty string when nothing is filtered.
        parameters: One value per ``?`` in ``sql``, in order.
    """

    sql: str
    parameters: tuple[SqlValue, ...]


def build_where(basket_filter: BasketFilter) -> WhereClause:
    """Translate ``basket_filter`` into a ``WHERE`` clause over ``v_basket_lines``.

    Raises:
        InvalidInputError: If a month is given without a year, or the year or month is not
            a real one.
    """
    calendar_range = _calendar_range(basket_filter.year, basket_filter.month)
    optional_conditions = [
        _equals(_MEMBER, basket_filter.member_id),
        _item_contains(basket_filter.item_contains),
        _range(_DATE_RANGE, _iso(basket_filter.date_from), _iso(basket_filter.date_to)),
        _range(_DATE_RANGE, *calendar_range) if calendar_range else None,
        _range(_SIZE_RANGE, basket_filter.min_size, basket_filter.max_size),
        _equals(_ITEM_IN_BASKETS, basket_filter.min_item_baskets),
    ]
    conditions = [condition for condition in optional_conditions if condition is not None]
    if not conditions:
        return WhereClause("", ())
    return WhereClause(
        _WHERE + _AND.join(fragment for fragment, _ in conditions),
        tuple(value for _, values in conditions for value in values),
    )


def like_pattern(text: str) -> str:
    """Return a ``LIKE`` pattern matching any text that contains ``text`` literally.

    The escape character and the wildcards ``%`` and ``_`` in ``text`` are escaped with
    :data:`LIKE_ESCAPE`, so they match only themselves.
    """
    escaped = text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
    for wildcard in _LIKE_WILDCARDS:
        escaped = escaped.replace(wildcard, LIKE_ESCAPE + wildcard)
    return f"{_LIKE_ANY}{escaped}{_LIKE_ANY}"


def _equals(fragment: str, value: int | None) -> _Condition | None:
    return None if value is None else (fragment, (value,))


def _item_contains(text: str | None) -> _Condition | None:
    return None if text is None else (_ITEM_CONTAINS, (like_pattern(text),))


def _range(
    fragments: _RangeFragments, low: SqlValue | None, high: SqlValue | None
) -> _Condition | None:
    if low is not None and high is not None:
        return fragments.between, (low, high)
    if low is not None:
        return fragments.at_least, (low,)
    if high is not None:
        return fragments.at_most, (high,)
    return None


def _iso(day: date | None) -> str | None:
    # Bind ISO text: the column holds ISO text, and sqlite3's implicit date adapter is
    # deprecated since Python 3.12.
    return None if day is None else day.isoformat()


def _calendar_range(year: int | None, month: int | None) -> tuple[str, str] | None:
    """Return the first and last ISO day of the year, or of the month within it."""
    if year is None:
        if month is not None:
            raise InvalidInputError(f"A month filter needs a year as well, got month {month}.")
        return None
    if month is not None and not _JANUARY <= month <= _DECEMBER:
        raise InvalidInputError(f"Month must be between {_JANUARY} and {_DECEMBER}, got {month}.")
    first_month, last_month = (month, month) if month is not None else (_JANUARY, _DECEMBER)
    try:
        last_day = calendar.monthrange(year, last_month)[1]
        first = date(year, first_month, _FIRST_DAY)
        last = date(year, last_month, last_day)
    except (ValueError, OverflowError) as error:
        raise InvalidInputError(f"The year {year} is not a valid calendar year.") from error
    return first.isoformat(), last.isoformat()
