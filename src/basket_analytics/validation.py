"""Validation and normalisation of user-supplied values (EXT-4).

The module-level helpers hold the single definition of "a valid member number" and
"a normalised item name"; :class:`~basket_analytics.ingestion.cleaner.DataCleaner` uses the
same helpers, so data typed into the user interface obeys exactly the same rules as data
loaded from the CSV.
"""

import re
import unicodedata
import warnings
from datetime import date, datetime

from basket_analytics.exceptions import InvalidInputError

SQLITE_MAX_INTEGER = 2**63 - 1
"""Largest value an SQLite ``INTEGER`` column can hold."""

MAX_ITEM_NAME_LENGTH = 100
"""Upper bound on item-name length; the longest name in the dataset has 25 characters."""

MAX_QUANTITY = 1_000
"""Largest quantity of one basket line: one item for one member on one day.

The real data hold at most 4 of an item in a basket, and a thousand units of one item in a
single supermarket shopping trip is already implausible, so no real line is refused. The limit
matters because every unit becomes a raw row when the null model shuffles the data
(``AlgorithmService.validate_associations``): without it one line typed with a huge quantity
could need more rows than memory holds, and repeated additions could overflow SQLite's integer.
``storage/schema.sql`` enforces the same limit with a ``CHECK`` constraint, written there as the
literal 1000."""

ISO_DATE_FORMAT = "%Y-%m-%d"

MIN_BASKET_DATE = date(2000, 1, 1)
"""Earliest day of a basket typed by hand: an earlier year is a typing error, as 0215 for 2015."""

ITEM_SEPARATOR = ";"
"""Joins the item names of one basket in the AI-ready transaction list, so no name holds it."""

CONTROL_CATEGORY = "Cc"
"""Unicode category of control characters, which an Excel sheet cannot hold."""

DATE_FORMAT_PROBE = date(2015, 7, 21)
"""A date whose day, month and year all differ from those ``strptime`` fills in by itself
(1 January 1900), so a format that leaves one of them out cannot read it back."""

_DIGITS = re.compile(r"[0-9]+")
_WHITESPACE_RUN = re.compile(r"\s+")


def parse_positive_int(text: str) -> int | None:
    """Parse a string of ASCII digits into a positive SQLite-compatible integer.

    Surrounding whitespace is ignored. Signs, decimal points, exponents and non-ASCII digits
    are rejected.

    Args:
        text: The raw value.

    Returns:
        The integer, or ``None`` if the text is not a whole number between 1 and
        :data:`SQLITE_MAX_INTEGER`.
    """
    stripped = text.strip()
    if not _DIGITS.fullmatch(stripped):
        return None
    value = int(stripped)
    if value < 1 or value > SQLITE_MAX_INTEGER:
        return None
    return value


def normalise_item_name(name: str) -> str:
    """Return the canonical form of an item name.

    Leading and trailing whitespace is removed, internal runs of whitespace become a single
    space and the result is lower-cased (the rule of step 5 of ``DataCleaner.clean``).
    """
    return _WHITESPACE_RUN.sub(" ", name.strip()).lower()


def has_forbidden_character(name: str) -> bool:
    """Whether an item name holds a control character or :data:`ITEM_SEPARATOR`.

    Tabs and line breaks are not counted: :func:`normalise_item_name` turns them into spaces.
    Such a name could not be written to an Excel sheet, or would make the AI-ready transaction
    list ambiguous, so neither the cleaner nor :class:`InputValidator` lets it through.
    """
    return any(
        char == ITEM_SEPARATOR or unicodedata.category(char) == CONTROL_CATEGORY for char in name
    )


def check_date_format(date_format: str) -> None:
    """Check that a ``strptime`` format writes and reads back a whole calendar date.

    :data:`DATE_FORMAT_PROBE` is written with the format and read back with it; a format with
    an unknown directive, or without the day, the month or the year, fails. From Python 3.13
    ``strptime`` warns about a format with a day and no year; that format is refused here by
    the comparison below, so the warning is not passed on.

    Raises:
        InvalidInputError: If the format cannot hold a whole date.
    """
    problem = f"{date_format!r} is not a date format with day, month and year"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            read_back = datetime.strptime(DATE_FORMAT_PROBE.strftime(date_format), date_format)
    except ValueError as error:
        raise InvalidInputError(f"{problem}: {error}.") from error
    if read_back.date() != DATE_FORMAT_PROBE:
        raise InvalidInputError(f"{problem}: it does not read back the date it writes.")


class InputValidator:
    """Checks and normalises values entered by a user before they reach the services.

    Every method returns the normalised value or raises
    :class:`~basket_analytics.exceptions.InvalidInputError` with a message that says what is
    wrong and what is expected.
    """

    def validate_member_id(self, value: str | int) -> int:
        """Return a member number as a positive integer."""
        return _positive_int(value, "Member number")

    def validate_quantity(self, value: str | int) -> int:
        """Return a quantity as a whole number from 1 to :data:`MAX_QUANTITY`."""
        quantity = None if isinstance(value, bool) else _parse_whole(value)
        if quantity is None or quantity > MAX_QUANTITY:
            raise InvalidInputError(
                f"Quantity must be a whole number from 1 to {MAX_QUANTITY:,} (the largest "
                f"quantity of one basket line), got {value!r}."
            )
        return quantity

    def validate_top_k(self, value: str | int) -> int:
        """Return the number of results to show (k) as an integer of at least 1."""
        return _positive_int(value, "k (number of results)")

    def validate_date(self, value: str | date) -> date:
        """Return a calendar date from a ``date`` object or an ISO ``YYYY-MM-DD`` string."""
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return datetime.strptime(value.strip(), ISO_DATE_FORMAT).date()
        except ValueError as error:
            message = f"Date must be a real calendar date in the form YYYY-MM-DD, got {value!r}."
            raise InvalidInputError(message) from error

    def validate_basket_date(self, value: str | date, today: date | None = None) -> date:
        """Return the day of a basket typed by hand, from :data:`MIN_BASKET_DATE` to today.

        A day after today has not happened yet. ``today`` defaults to the current date; tests
        pass it so that they never depend on the clock.
        """
        day = self.validate_date(value)
        latest = date.today() if today is None else today
        if not MIN_BASKET_DATE <= day <= latest:
            raise InvalidInputError(
                f"Basket date must be from {MIN_BASKET_DATE.isoformat()} to today "
                f"({latest.isoformat()}), got {day.isoformat()}."
            )
        return day

    def validate_item_name(self, value: str) -> str:
        """Return the normalised form of an item name."""
        normalised = normalise_item_name(value)
        if not normalised:
            raise InvalidInputError("Item name must not be empty.")
        if has_forbidden_character(normalised):
            raise InvalidInputError(
                f"Item name must not contain a control character or '{ITEM_SEPARATOR}', which "
                f"separates the items of a basket in the exports; got {value!r}."
            )
        if len(normalised) > MAX_ITEM_NAME_LENGTH:
            raise InvalidInputError(
                f"Item name must be at most {MAX_ITEM_NAME_LENGTH} characters long, "
                f"got {len(normalised)}."
            )
        return normalised


def _positive_int(value: str | int, label: str) -> int:
    parsed = None if isinstance(value, bool) else _parse_whole(value)
    if parsed is None:
        raise InvalidInputError(f"{label} must be a positive whole number, got {value!r}.")
    return parsed


def _parse_whole(value: str | int) -> int | None:
    """A whole number from 1 to :data:`SQLITE_MAX_INTEGER`, or ``None``; not for booleans."""
    if isinstance(value, int):
        return value if 1 <= value <= SQLITE_MAX_INTEGER else None
    return parse_positive_int(value)
