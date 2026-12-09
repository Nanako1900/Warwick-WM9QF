"""Cleaning the raw basket rows (docs/03 §1, FR-2.2 to FR-2.7).

``DataCleaner.clean`` runs seven steps in a fixed order. Each step is a public method that
takes a data frame and returns a new one (steps 2 to 4 also return the rows they
quarantine); no step modifies its input. Quarantined rows keep their original three values
plus a ``reason`` and are never silently dropped.
"""

from dataclasses import dataclass

import pandas as pd

from basket_analytics.ingestion.loader import (
    DATE_COLUMN,
    ITEM_COLUMN,
    MEMBER_COLUMN,
    REQUIRED_COLUMNS,
    require_columns,
)
from basket_analytics.models import CleaningReport, StepRowCount
from basket_analytics.validation import ISO_DATE_FORMAT, normalise_item_name, parse_positive_int

DEFAULT_DATE_FORMAT = "%d-%m-%Y"

MISSING_VALUE = "missing_value"
INVALID_MEMBER = "invalid_member"
INVALID_DATE = "invalid_date"

REASON = "reason"
BASKET_KEY = "basket_key"
MEMBER_ID = "member_id"
BASKET_DATE = "basket_date"
ITEM_NAME = "item_name"
QUANTITY = "quantity"

REJECT_COLUMNS = (*REQUIRED_COLUMNS, REASON)
"""Columns of the quarantine output (``rejected_rows.csv``)."""

CLEAN_COLUMNS = (BASKET_KEY, MEMBER_ID, BASKET_DATE, ITEM_NAME, QUANTITY)
"""Columns of the cleaned output (``cleaned_basket_lines.csv``)."""

STEP_NAMES = (
    "validate_columns",
    "reject_missing_values",
    "parse_member_ids",
    "parse_dates",
    "normalise_item_names",
    "merge_duplicates",
    "add_basket_keys",
)

BASKET_KEY_SEPARATOR = "_"
_LINE_KEYS = [MEMBER_ID, BASKET_DATE, ITEM_NAME]
_OUTPUT_ORDER = [BASKET_DATE, MEMBER_ID, ITEM_NAME]


@dataclass(frozen=True)
class CleaningResult:
    """Everything the cleaning pipeline produces.

    Attributes:
        cleaned: One row per basket and item, with columns :data:`CLEAN_COLUMNS`, sorted by
            date, member and item. ``member_id`` and ``quantity`` are integers and
            ``basket_date`` is an ISO ``YYYY-MM-DD`` string, ready to be written to
            ``cleaned_basket_lines.csv`` or loaded into the database.
        rejected: Quarantined rows with columns :data:`REJECT_COLUMNS`, holding the original
            text values, ready to be written to ``rejected_rows.csv``.
        report: Counts for every step and every kind of problem.

    The data frames are mutable objects inside a frozen container; treat them as read-only.
    """

    cleaned: pd.DataFrame
    rejected: pd.DataFrame
    report: CleaningReport


class DataCleaner:
    """Turns raw text rows into validated, de-duplicated basket lines."""

    def __init__(self, date_format: str = DEFAULT_DATE_FORMAT) -> None:
        """Create a cleaner.

        Args:
            date_format: ``strptime`` format of the source dates. It must be explicit: letting
                pandas guess would read ``05-01-2015`` as 1 May instead of 5 January.
        """
        self._date_format = date_format

    def clean(self, raw: pd.DataFrame) -> CleaningResult:
        """Run all seven cleaning steps.

        Args:
            raw: Text rows as produced by :class:`~basket_analytics.ingestion.loader.DataLoader`.
                It is not modified.

        Returns:
            The cleaned lines, the quarantined rows and the cleaning report.

        Raises:
            MissingColumnsError: If a required column is absent.
        """
        validated = self.validate_columns(raw)
        present, missing = self.reject_missing_values(validated)
        with_members, bad_members = self.parse_member_ids(present)
        dated, bad_dates = self.parse_dates(with_members)
        named = self.normalise_item_names(dated)
        merged = self.merge_duplicates(named)
        cleaned = self.add_basket_keys(merged)

        stages = (raw, validated, present, with_members, dated, named, merged, cleaned)
        report = CleaningReport(
            raw_rows=len(raw),
            basket_lines=len(cleaned),
            steps=tuple(
                StepRowCount(name, len(before), len(after))
                for name, before, after in zip(STEP_NAMES, stages[:-1], stages[1:], strict=True)
            ),
            missing_values=len(missing),
            invalid_members=len(bad_members),
            invalid_dates=len(bad_dates),
            duplicate_groups=int((merged[QUANTITY] > 1).sum()),
            merged_duplicates=len(named) - len(merged),
            normalised_names=_name_changes(named),
            quantity_distribution=_quantity_distribution(merged),
        )
        rejected = pd.concat([missing, bad_members, bad_dates], ignore_index=True)
        return CleaningResult(cleaned=cleaned, rejected=rejected, report=report)

    def validate_columns(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Step 1: check the three required columns and keep only them, as text.

        Column names are compared after stripping surrounding whitespace.

        Raises:
            MissingColumnsError: If a required column is absent.
        """
        checked = require_columns(frame, REQUIRED_COLUMNS)
        return checked.loc[:, list(REQUIRED_COLUMNS)].astype(str).reset_index(drop=True)

    def reject_missing_values(self, frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Step 2: quarantine rows where any required value is empty or only whitespace.

        Returns:
            The remaining rows and the quarantined rows (reason ``missing_value``).
        """
        blank = pd.Series(False, index=frame.index)
        for column in REQUIRED_COLUMNS:
            values = frame[column]
            blank = blank | values.isna() | values.str.strip().eq("")
        return _split(frame, blank, MISSING_VALUE)

    def parse_member_ids(self, frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Step 3: convert member numbers to positive integers in a ``member_id`` column.

        Returns:
            The remaining rows and the quarantined rows (reason ``invalid_member``).
        """
        parsed = [
            parse_positive_int(value) if isinstance(value, str) else None
            for value in frame[MEMBER_COLUMN].tolist()
        ]
        # The nullable Int64 type keeps every value exact; float64 would round large numbers.
        member_ids = pd.Series(pd.array(parsed, dtype="Int64"), index=frame.index)
        kept, rejected = _split(
            frame.assign(**{MEMBER_ID: member_ids}), member_ids.isna(), INVALID_MEMBER
        )
        return kept.astype({MEMBER_ID: "int64"}), rejected

    def parse_dates(self, frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Step 4: parse dates with the explicit format into an ISO ``basket_date`` column.

        Like ``strptime``, the parser accepts day and month without zero padding
        (``5-1-2015``). No plausibility range is enforced: any real calendar date matching
        the format is accepted, for example ``01-01-1500``.

        Returns:
            The remaining rows and the quarantined rows (reason ``invalid_date``).
        """
        parsed = pd.to_datetime(
            frame[DATE_COLUMN].str.strip(), format=self._date_format, errors="coerce"
        )
        iso_dates = parsed.dt.strftime(ISO_DATE_FORMAT)
        kept, rejected = _split(
            frame.assign(**{BASKET_DATE: iso_dates}), parsed.isna(), INVALID_DATE
        )
        return kept.astype({BASKET_DATE: str}), rejected

    def normalise_item_names(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Step 5: add an ``item_name`` column: trimmed, single-spaced and lower-case."""
        names = frame[ITEM_COLUMN].map(normalise_item_name, na_action="ignore")
        return frame.assign(**{ITEM_NAME: names})

    def merge_duplicates(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Step 6: merge rows with the same member, date and item into one with a quantity."""
        counts = frame.groupby(_LINE_KEYS, sort=True).size()
        return counts.reset_index(name=QUANTITY)

    def add_basket_keys(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Step 7: add ``basket_key`` (``member_date``) and put the output in its final shape.

        The result has the columns :data:`CLEAN_COLUMNS`, sorted by date, member and item so
        that the output file is stable from run to run.
        """
        keys = frame[MEMBER_ID].astype(str) + BASKET_KEY_SEPARATOR + frame[BASKET_DATE]
        with_keys = frame.assign(**{BASKET_KEY: keys}).sort_values(_OUTPUT_ORDER)
        return with_keys.loc[:, list(CLEAN_COLUMNS)].reset_index(drop=True)


def _split(
    frame: pd.DataFrame, reject: "pd.Series[bool]", reason: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Partition ``frame`` into kept rows and quarantined rows labelled with ``reason``."""
    kept = frame.loc[~reject].reset_index(drop=True)
    rejected = frame.loc[reject, list(REQUIRED_COLUMNS)].assign(**{REASON: reason})
    return kept, rejected.reset_index(drop=True)


def _name_changes(named: pd.DataFrame) -> tuple[tuple[str, str], ...]:
    """Distinct ``(original, normalised)`` item-name pairs that differ, sorted."""
    pairs = named.loc[:, [ITEM_COLUMN, ITEM_NAME]].drop_duplicates()
    changed = pairs.loc[pairs[ITEM_COLUMN] != pairs[ITEM_NAME]]
    return tuple(
        sorted(zip(changed[ITEM_COLUMN].tolist(), changed[ITEM_NAME].tolist(), strict=True))
    )


def _quantity_distribution(merged: pd.DataFrame) -> tuple[tuple[int, int], ...]:
    """``(quantity, number of lines)`` pairs in ascending quantity order."""
    counts = merged[QUANTITY].value_counts().sort_index()
    quantities: list[int] = counts.index.astype(int).tolist()
    lines: list[int] = counts.astype(int).tolist()
    return tuple(zip(quantities, lines, strict=True))
