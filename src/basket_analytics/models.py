"""Immutable domain objects shared by every layer.

All classes are frozen dataclasses and depend only on the standard library, so they can be
used by the data layer, the services and the pure-Python algorithms alike.
"""

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class BasketLine:
    """One item in one basket, with its quantity (mirrors the ``v_basket_lines`` view)."""

    basket_id: int
    basket_key: str
    member_id: int
    basket_date: date
    item_id: int
    item_name: str
    quantity: int


@dataclass(frozen=True)
class Basket:
    """Everything one member bought on one day."""

    basket_id: int
    member_id: int
    basket_date: date
    lines: tuple[BasketLine, ...]


@dataclass(frozen=True)
class BasketItems:
    """One basket reduced to the set of distinct item names it contains.

    Quantities are left out: co-occurrence and the AI-ready transaction list count each item
    once per basket.
    """

    basket_id: int
    basket_key: str
    member_id: int
    basket_date: date
    items: frozenset[str]


@dataclass(frozen=True)
class MemberItems:
    """Every distinct item one member bought, over all of their baskets (FR-4.15)."""

    member_id: int
    items: frozenset[str]


SqlValue = int | float | str | bytes | None
"""A value SQLite can store, bind as a parameter or return in a result row."""


@dataclass(frozen=True)
class QueryResult:
    """The column names and rows returned by a query."""

    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]


@dataclass(frozen=True)
class BasketFilter:
    """Search criteria for basket lines; ``None`` means "do not filter on this field".

    All criteria are combined with logical AND, and the result is always basket lines.

    Attributes:
        member_id: Lines of this member.
        item_contains: Lines whose item name contains this text; the other lines of the same
            basket are not returned.
        date_from: Lines on or after this date.
        date_to: Lines on or before this date.
        year: Lines in this year.
        month: Lines in this month of ``year``; a month needs a year.
        min_size: Lines of baskets with at least this many distinct items. The size counts the
            whole basket, whatever the other criteria.
        max_size: Lines of baskets with at most this many distinct items.
        min_item_baskets: Lines whose item is in at least this many baskets of all the data.
    """

    member_id: int | None = None
    item_contains: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    year: int | None = None
    month: int | None = None
    min_size: int | None = None
    max_size: int | None = None
    min_item_baskets: int | None = None


@dataclass(frozen=True)
class StepRowCount:
    """Row counts before and after one cleaning step."""

    step: str
    rows_before: int
    rows_after: int


@dataclass(frozen=True)
class CleaningReport:
    """What the cleaning pipeline found and changed.

    Attributes:
        raw_rows: Rows in the input, before any step.
        basket_lines: Rows in the cleaned output (one per basket and item).
        steps: Row counts before and after each step, in execution order.
        missing_values: Rows quarantined because a required value was empty.
        invalid_members: Rows quarantined because the member number was not a positive integer.
        invalid_dates: Rows quarantined because the date did not match the expected format.
        invalid_items: Rows quarantined because the item name held a control character or
            the basket separator ``;``.
        duplicate_groups: (member, date, item) groups that occurred more than once.
        merged_duplicates: Rows removed by merging duplicates into a quantity.
        normalised_names: ``(original, normalised)`` pairs for every item name that changed.
        quantity_distribution: ``(quantity, basket_lines)`` pairs in ascending quantity order.
    """

    raw_rows: int
    basket_lines: int
    steps: tuple[StepRowCount, ...]
    missing_values: int
    invalid_members: int
    invalid_dates: int
    invalid_items: int
    duplicate_groups: int
    merged_duplicates: int
    normalised_names: tuple[tuple[str, str], ...]
    quantity_distribution: tuple[tuple[int, int], ...]

    @property
    def rejected_rows(self) -> int:
        """Total number of quarantined rows."""
        return self.missing_values + self.invalid_members + self.invalid_dates + self.invalid_items

    @property
    def units(self) -> int:
        """Total quantity across all cleaned lines (equals the accepted raw rows)."""
        return sum(quantity * lines for quantity, lines in self.quantity_distribution)

    @property
    def normalised_name_count(self) -> int:
        """Number of distinct item names that normalisation changed."""
        return len(self.normalised_names)


@dataclass(frozen=True)
class DatasetSummary:
    """Headline figures for the stored dataset."""

    units: int
    basket_lines: int
    members: int
    items: int
    baskets: int
    first_date: date | None
    last_date: date | None


@dataclass(frozen=True)
class Recommendation:
    """An item suggested alongside another one.

    Attributes:
        item: Name of the recommended item.
        together: Number of baskets containing both items.
        confidence: ``together`` divided by the number of baskets containing the query item.
        lift: Observed co-occurrence relative to what independence would predict.
    """

    item: str
    together: int
    confidence: float
    lift: float


@dataclass(frozen=True)
class ImportRunInfo:
    """What one import read and stored (one row of ``import_runs``, FR-3.12).

    Attributes:
        source_file: Name of the source file (the name only, so no local path is stored).
        source_md5: Hex MD5 digest of the source file's bytes.
        imported_at: When the import ran (timezone-aware).
        raw_rows: Rows in the source file.
        rejected_rows: Rows quarantined by the cleaner.
        merged_duplicates: Rows merged into quantities.
        basket_lines: Lines written to ``basket_items``.
    """

    source_file: str
    source_md5: str
    imported_at: datetime
    raw_rows: int
    rejected_rows: int
    merged_duplicates: int
    basket_lines: int


@dataclass(frozen=True)
class ImportRun:
    """A stored import record: the database's ``run_id`` plus what was imported."""

    run_id: int
    info: ImportRunInfo


@dataclass(frozen=True)
class DataVersion:
    """Identifies the state of the transaction data.

    Attributes:
        instance_id: Random identifier written once when the database file is created; it
            changes only if the file is deleted and rebuilt.
        data_version: Counter maintained by triggers; every change to ``basket_items`` and
            every item rename increases it.
    """

    instance_id: str
    data_version: int


@dataclass(frozen=True)
class ConsoleResult(QueryResult):
    """A result from the SQL console, which returns at most ``row_limit`` rows.

    Attributes:
        truncated: True if the statement produced more than ``row_limit`` rows; only the
            first ``row_limit`` of them are in ``rows``.
        row_limit: The cap on the number of rows that applied.
    """

    truncated: bool
    row_limit: int
