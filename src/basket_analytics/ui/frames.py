"""Tables for the dashboard and the command line, built from service results.

Every function turns domain objects into a :class:`pandas.DataFrame` whose columns are what
the user sees. Nothing here queries data or decides anything about it: the services have done
that, and these functions only choose the columns and their order. The module does not import
Streamlit, so every table is tested directly.
"""

from collections.abc import Mapping, Sequence
from dataclasses import asdict

import pandas as pd

from basket_analytics.activity_log import ActivityRecord
from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.graph import Edge
from basket_analytics.algorithms.recommend import HubItem, ItemTriple
from basket_analytics.algorithms.validation_results import IndicatorComparison, ValidationResult
from basket_analytics.analytics.algorithm_service import AnnotatedRecommendation, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.models import (
    BasketLine,
    CleaningReport,
    DatasetSummary,
    ImportRun,
    QueryResult,
)
from basket_analytics.ui.cli_common import NULL_TEXT, format_cell

LINE_COLUMNS = (
    "basket_id",
    "basket_key",
    "member_id",
    "basket_date",
    "item_id",
    "item_name",
    "quantity",
)
"""Columns of a table of basket lines, the fields of :class:`BasketLine` in order."""

NEAR_INDEPENDENCE_LOW = 0.9
NEAR_INDEPENDENCE_HIGH = 1.1
"""A lift from 0.9 to 1.1 is read as near independence (a lift of 1). Chosen by hand: within a
tenth of 1 the items are bought together hardly more or less often than if they were
independent, too little to call either way."""

ABOVE_INDEPENDENCE = "above independence"
NEAR_INDEPENDENCE = "near independence"
BELOW_INDEPENDENCE = "below independence"
NOT_VALIDATED = "not validated"
"""Shown in the verdict column when no validation result describes the current data."""

NOT_TESTED = "not tested"
"""Shown in the verdict column for a pair below the validation's frequent-pair threshold.

The threshold and its unit are given in the note under the table: with them in every cell the
column would make the widest recommendation tables (long item names, k = 50) wider than the
page at 1440 px, since :func:`text_column_widths` sizes a column by its longest text."""

INDICATOR_COLUMNS = (
    "measure",
    "real",
    "shuffled_min",
    "shuffled_mean",
    "shuffled_max",
    "percentile",
    "within_chance",
)
"""Columns of the table comparing the real data with the shuffles."""

RECOMMENDATION_FORMATS = {
    "confidence": "%.3f",
    "lift": "%.3f",
    "z_score": "%.2f",
    "adjusted_p": "%.3f",
}
"""Display precision of the recommendation table's fractions (printf style)."""

CHAR_WIDTH_PX = 8
"""Width allowed for one character of the table font, a little more than its average."""

CELL_PADDING_PX = 24
MAX_TEXT_WIDTH_PX = 500
"""The widest Streamlit makes a column by itself; longer texts are cut as before."""

PAGE_WIDTH_PX = 978
"""Width a table shows without scrolling sideways in a window 1440 px wide (the main column
inside the table's border, measured in the browser)."""

RECORD_FITTED_COLUMNS = ("params", "detail")
"""The activity-log columns cut to fit the page; the log file keeps every record in full."""

_TOGETHER = {Scope.BASKET: "baskets_together", Scope.MEMBER: "members_together"}
_SHORT_VERDICTS = {AdjustedPVerdict.BORDERLINE: "borderline"}
"""Name of the co-occurrence column in each scope: what one "basket" is (FR-4.15)."""


def lines_frame(lines: Sequence[BasketLine]) -> pd.DataFrame:
    """Basket lines in the columns of :data:`LINE_COLUMNS`, dates as ISO text."""
    rows = [{**asdict(line), "basket_date": line.basket_date.isoformat()} for line in lines]
    return pd.DataFrame(rows, columns=list(LINE_COLUMNS))


def overview_frame(summary: DatasetSummary) -> pd.DataFrame:
    """The headline figures as one row (FR-4.1)."""
    row = {
        **asdict(summary),
        "first_date": None if summary.first_date is None else summary.first_date.isoformat(),
        "last_date": None if summary.last_date is None else summary.last_date.isoformat(),
    }
    return pd.DataFrame([row])


def statistics_tables(analytics: BasketAnalytics, top_n: int) -> dict[str, pd.DataFrame]:
    """The statistics tables of the Analytics page, by name, for CSV and Excel (EXT-1, EXT-2).

    Rankings are cut to ``top_n`` rows; trends and distributions are complete.
    """
    return {
        "overview": overview_frame(analytics.summary()),
        "top_items": analytics.top_items(top_n),
        "bottom_items": analytics.bottom_items(top_n),
        "top_members": analytics.top_members(top_n),
        "repeat_purchasers": analytics.repeat_purchasers(top_n),
        "monthly_baskets": analytics.monthly_baskets(),
        "basket_sizes": analytics.basket_sizes(),
        "top_pairs": analytics.top_pairs(top_n),
    }


def table_counts_frame(counts: Mapping[str, int]) -> pd.DataFrame:
    """Rows per database table."""
    return pd.DataFrame(list(counts.items()), columns=["table", "rows"])


def import_sources_frame(runs: Sequence[ImportRun]) -> pd.DataFrame:
    """When each import ran and which file it read, one row each, in the order given.

    With :func:`import_counts_frame` it makes up the import record (FR-3.12), split in two
    so that each table fits the width of the page.
    """
    rows = [
        (
            run.run_id,
            run.info.imported_at.strftime("%Y-%m-%d %H:%M:%S"),
            run.info.source_file,
            run.info.source_md5,
        )
        for run in runs
    ]
    return pd.DataFrame(rows, columns=["run_id", "imported_at_utc", "source_file", "source_md5"])


def import_counts_frame(runs: Sequence[ImportRun]) -> pd.DataFrame:
    """How many rows each import read, rejected, merged and stored, in the order given."""
    columns = ["run_id", "raw_rows", "rejected_rows", "merged_duplicates", "basket_lines"]
    rows = [
        (
            run.run_id,
            run.info.raw_rows,
            run.info.rejected_rows,
            run.info.merged_duplicates,
            run.info.basket_lines,
        )
        for run in runs
    ]
    return pd.DataFrame(rows, columns=columns)


def cleaning_summary_frame(report: CleaningReport) -> pd.DataFrame:
    """The counts of a cleaning report, one figure per row (FR-2.2)."""
    figures = [
        ("Raw rows", report.raw_rows),
        ("Rejected: missing value", report.missing_values),
        ("Rejected: invalid member number", report.invalid_members),
        ("Rejected: invalid date", report.invalid_dates),
        ("Rejected: invalid item name", report.invalid_items),
        ("Duplicate groups", report.duplicate_groups),
        ("Merged duplicate rows", report.merged_duplicates),
        ("Basket lines", report.basket_lines),
        ("Units (sum of quantity)", report.units),
    ]
    return pd.DataFrame(figures, columns=["figure", "value"])


def cleaning_steps_frame(report: CleaningReport) -> pd.DataFrame:
    """Rows before and after each cleaning step, in the order the steps ran."""
    return pd.DataFrame([asdict(step) for step in report.steps])


def quantity_frame(report: CleaningReport) -> pd.DataFrame:
    """How many basket lines have each quantity after duplicates were merged."""
    return pd.DataFrame(list(report.quantity_distribution), columns=["quantity", "basket_lines"])


def normalised_names_frame(report: CleaningReport) -> pd.DataFrame:
    """Every item name that normalisation changed, with its new form, both quoted.

    Quoted as on the command line, so that a removed leading or trailing space can be seen.
    """
    rows = [(repr(original), repr(new)) for original, new in report.normalised_names]
    return pd.DataFrame(rows, columns=["original", "normalised"])


def recommendation_frame(rows: Sequence[AnnotatedRecommendation], scope: Scope) -> pd.DataFrame:
    """The recommendation table, each row compared with chance.

    Every row has the co-occurrence count, confidence, lift and how the lift compares with
    independence, then the z-score, family-wise adjusted p-value and verdict of the pair; the
    last three are empty (verdict :data:`NOT_VALIDATED`) without a current validation. A pair
    below the validation's threshold keeps its z-score but has no adjusted p-value, and its
    verdict is :data:`NOT_TESTED`.
    """
    records = [
        {
            "item": row.recommendation.item,
            _TOGETHER[scope]: row.recommendation.together,
            "confidence": row.recommendation.confidence,
            "lift": row.recommendation.lift,
            "lift_reading": lift_reading(row.recommendation.lift),
            "z_score": None if row.deviation is None else row.deviation.z_score,
            "adjusted_p": row.adjusted_p,
            "verdict": _verdict_text(row),
        }
        for row in rows
    ]
    columns = ["item", _TOGETHER[scope], "confidence", "lift", "lift_reading"]
    return pd.DataFrame(records, columns=[*columns, "z_score", "adjusted_p", "verdict"])


def verdict_label(verdict: AdjustedPVerdict) -> str:
    """The verdict as the table shows it: short, explained in full under the table."""
    return _SHORT_VERDICTS.get(verdict, verdict.value)


def _verdict_text(row: AnnotatedRecommendation) -> str:
    if row.verdict is not None:
        return verdict_label(row.verdict)
    return NOT_VALIDATED if row.pair_threshold is None else NOT_TESTED


def lift_reading(lift: float) -> str:
    """Whether a lift is above, near or below that of independent items."""
    if lift > NEAR_INDEPENDENCE_HIGH:
        return ABOVE_INDEPENDENCE
    return NEAR_INDEPENDENCE if lift >= NEAR_INDEPENDENCE_LOW else BELOW_INDEPENDENCE


def hubs_frame(hubs: Sequence[HubItem]) -> pd.DataFrame:
    """Items by weighted degree (ALG-3)."""
    return pd.DataFrame(
        [asdict(hub) for hub in hubs], columns=["item", "weighted_degree", "degree"]
    )


def pairs_frame(edges: Sequence[Edge], scope: Scope) -> pd.DataFrame:
    """Item pairs by co-occurrence (ALG-2)."""
    rows = [(edge.first, edge.second, edge.weight) for edge in edges]
    return pd.DataFrame(rows, columns=["item_a", "item_b", _TOGETHER[scope]])


def triples_frame(triples: Sequence[ItemTriple], scope: Scope) -> pd.DataFrame:
    """Three-item combinations by co-occurrence (ALG-5)."""
    rows = [(*triple.items, triple.together) for triple in triples]
    return pd.DataFrame(rows, columns=["item_a", "item_b", "item_c", _TOGETHER[scope]])


def reach_frame(hops: Mapping[str, int]) -> pd.DataFrame:
    """Items reachable from a start item and the steps to each, nearest first (ALG-4).

    Args:
        hops: Each item reached mapped to its distance in steps, the start item at 0, as
            :meth:`AlgorithmService.related_within` returns them.

    Returns:
        One row per item other than the start, by steps and then by name.
    """
    rows = sorted((steps, item) for item, steps in hops.items() if steps > 0)
    return pd.DataFrame([(item, steps) for steps, item in rows], columns=["item", "steps"])


def indicator_frame(result: ValidationResult) -> pd.DataFrame:
    """The global indicators and basket-composition measures, real against shuffled."""
    comparisons = [*result.comparisons, *result.composition]
    return pd.DataFrame(
        [_indicator_row(comparison) for comparison in comparisons],
        columns=list(INDICATOR_COLUMNS),
    )


def console_frame(result: QueryResult) -> pd.DataFrame:
    """A query result with its own column names; duplicated names are kept apart.

    A column that holds a NULL keeps its values as they came, so whole numbers stay whole
    instead of becoming fractions next to the missing value.
    """
    columns = _distinct(result.columns)
    frame = pd.DataFrame([list(row) for row in result.rows], columns=columns)
    for index, name in enumerate(columns):
        values = [row[index] for row in result.rows]
        if None in values:
            frame[name] = pd.Series(values, dtype=object)
    return frame


def with_visible_nulls(
    frame: pd.DataFrame, formats: Mapping[str, str]
) -> tuple[pd.DataFrame, list[str]]:
    """The table with every column that holds a missing value written out as text.

    A dashboard table can only show a missing value as "None". The columns that hold one are
    therefore written out as text: ``NULL`` for a missing value, and the numbers as the command
    line writes them, whole numbers with thousands separators (except identifiers), fractions
    with four decimals, or the printf-style format of the column in ``formats``.

    Returns:
        The table (the same object if nothing is missing, otherwise a copy) and the names of
        the columns written out that hold numbers, to be aligned to the right.
    """
    missing = [str(column) for column in frame.columns if frame[column].isna().any()]
    if not missing:
        return frame, []
    shown = frame.copy()
    for column in missing:
        style = formats.get(column)
        shown[column] = [_cell_text(value, column, style) for value in frame[column]]
    numeric = [
        column
        for column in missing
        if all(_is_number(value) for value in frame[column] if not pd.isna(value))
    ]
    return shown, numeric


def records_frame(records: Sequence[ActivityRecord]) -> pd.DataFrame:
    """Activity-log records, one row each, in the order given, the outcome before the inputs."""
    columns = ["timestamp", "level", "operation", "result", "params", "detail"]
    return pd.DataFrame([asdict(record) for record in records], columns=columns)


def _indicator_row(comparison: IndicatorComparison) -> tuple[object, ...]:
    return (
        comparison.name,
        comparison.observed,
        comparison.shuffled_min,
        comparison.shuffled_mean,
        comparison.shuffled_max,
        comparison.percentile,
        comparison.within_chance,
    )


def text_column_widths(frame: pd.DataFrame, fitted: Sequence[str] = ()) -> dict[str, int]:
    """A display width in pixels for every text column, wide enough for its longest text.

    Streamlit sizes a column by measuring some of its cells, and it cut "not above
    independence" to "not above independen". Each text column therefore gets an explicit
    width from its longest text or header, up to :data:`MAX_TEXT_WIDTH_PX`. The columns in
    ``fitted`` share what the other text columns leave of :data:`PAGE_WIDTH_PX`, narrowest
    first, so that their long texts are cut rather than push the columns after them off the
    page; none becomes narrower than its header.
    """
    widths: dict[str, int] = {}
    for column in frame.columns:
        values = frame[column]
        if not (pd.api.types.is_string_dtype(values) or pd.api.types.is_object_dtype(values)):
            continue
        longest = max([len(str(column)), *(len(str(value)) for value in values)])
        widths[str(column)] = min(longest * CHAR_WIDTH_PX + CELL_PADDING_PX, MAX_TEXT_WIDTH_PX)
    shared = sorted((name for name in fitted if name in widths), key=widths.__getitem__)
    remaining = PAGE_WIDTH_PX - sum(widths[name] for name in widths if name not in shared)
    for index, name in enumerate(shared):
        share = remaining // (len(shared) - index)
        widths[name] = max(min(widths[name], share), len(name) * CHAR_WIDTH_PX + CELL_PADDING_PX)
        remaining -= widths[name]
    return widths


def _cell_text(value: object, column: str, style: str | None) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return NULL_TEXT
    if style is not None and _is_number(value):
        return style % value
    return format_cell(value, column)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _distinct(columns: Sequence[str]) -> list[str]:
    """Column names made unique with a numbered suffix, as a table needs distinct names."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for name in columns:
        seen[name] = seen.get(name, 0) + 1
        result.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return result
