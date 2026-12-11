"""Validation and normalisation of user-supplied values (EXT-4).

The module-level helpers hold the single definition of "a valid member number" and
"a normalised item name"; :class:`~basket_analytics.ingestion.cleaner.DataCleaner` uses the
same helpers, so data typed into the user interface obeys exactly the same rules as data
loaded from the CSV.
"""

import re
from datetime import date, datetime

from basket_analytics.exceptions import InvalidInputError

SQLITE_MAX_INTEGER = 2**63 - 1
"""Largest value an SQLite ``INTEGER`` column can hold."""

MAX_ITEM_NAME_LENGTH = 100
"""Upper bound on item-name length; the longest name in the dataset has 25 characters."""

ISO_DATE_FORMAT = "%Y-%m-%d"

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
        """Return a quantity as an integer of at least 1."""
        return _positive_int(value, "Quantity")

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

    def validate_item_name(self, value: str) -> str:
        """Return the normalised form of an item name."""
        normalised = normalise_item_name(value)
        if not normalised:
            raise InvalidInputError("Item name must not be empty.")
        if len(normalised) > MAX_ITEM_NAME_LENGTH:
            raise InvalidInputError(
                f"Item name must be at most {MAX_ITEM_NAME_LENGTH} characters long, "
                f"got {len(normalised)}."
            )
        return normalised


def _positive_int(value: str | int, label: str) -> int:
    if isinstance(value, bool):
        parsed = None
    elif isinstance(value, int):
        parsed = value if 1 <= value <= SQLITE_MAX_INTEGER else None
    else:
        parsed = parse_positive_int(value)
    if parsed is None:
        raise InvalidInputError(f"{label} must be a positive whole number, got {value!r}.")
    return parsed
