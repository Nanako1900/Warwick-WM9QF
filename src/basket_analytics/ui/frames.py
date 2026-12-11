"""Tables for the dashboard and the command line, built from service results (docs/02 §5).

Every function turns domain objects into a :class:`pandas.DataFrame` whose columns are what
the user sees. Nothing here queries data or decides anything about it: the services have done
that, and these functions only choose the columns and their order. The module does not import
Streamlit, so every table is tested directly.
"""

from collections.abc import Mapping, Sequence
from dataclasses import asdict

import pandas as pd

from basket_analytics.activity_log import ActivityRecord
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

INDEPENDENT_LIFT = 1.0
"""Lift of two items bought independently of each other (docs/04 §4)."""

ABOVE_INDEPENDENCE = "above independence"
AT_OR_BELOW_INDEPENDENCE = "not above independence"
NOT_VALIDATED = "not validated"
"""Shown in the verdict column when no validation result describes the current data."""

INDICATOR_COLUMNS = (
    "measure",
    "real",
    "shuffled_min",
    "shuffled_mean",
    "shuffled_max",
    "percentile",
    "within_chance",
)
"""Columns of the table comparing the real data with the shuffles (docs/04 §7.2)."""

RECOMMENDATION_FORMATS = {
    "confidence": "%.3f",
    "lift": "%.3f",
    "z_score": "%.2f",
    "adjusted_p": "%.3f",
}
"""Display precision of the recommendation table's fractions (printf style)."""

_TOGETHER = {Scope.BASKET: "baskets_together", Scope.MEMBER: "members_together"}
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


def import_runs_frame(runs: Sequence[ImportRun]) -> pd.DataFrame:
    """Import records, one row each, in the order given (FR-3.12)."""
    rows = [
        {
            "run_id": run.run_id,
            "imported_at_utc": run.info.imported_at.strftime("%Y-%m-%d %H:%M:%S"),
            "source_file": run.info.source_file,
            "source_md5": run.info.source_md5,
            "raw_rows": run.info.raw_rows,
            "rejected_rows": run.info.rejected_rows,
            "merged_duplicates": run.info.merged_duplicates,
            "basket_lines": run.info.basket_lines,
        }
        for run in runs
    ]
    return pd.DataFrame(rows)


def cleaning_summary_frame(report: CleaningReport) -> pd.DataFrame:
    """The counts of a cleaning report, one figure per row (FR-2)."""
    figures = [
        ("Raw rows", report.raw_rows),
        ("Rejected: missing value", report.missing_values),
        ("Rejected: invalid member number", report.invalid_members),
        ("Rejected: invalid date", report.invalid_dates),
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
    """Every item name that normalisation changed, with its new form."""
    return pd.DataFrame(list(report.normalised_names), columns=["original", "normalised"])


def recommendation_frame(rows: Sequence[AnnotatedRecommendation], scope: Scope) -> pd.DataFrame:
    """The recommendation table of docs/04 §4 with the statistical annotation of §7.4.

    Every row has the co-occurrence count, confidence, lift and how the lift compares with
    independence, then the z-score, family-wise adjusted p-value and verdict of the pair; the
    last three are empty (verdict :data:`NOT_VALIDATED`) without a current validation.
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
            "verdict": NOT_VALIDATED if row.verdict is None else row.verdict.value,
        }
        for row in rows
    ]
    columns = ["item", _TOGETHER[scope], "confidence", "lift", "lift_reading"]
    return pd.DataFrame(records, columns=[*columns, "z_score", "adjusted_p", "verdict"])


def lift_reading(lift: float) -> str:
    """Whether a lift is above that of independent items (docs/04 §4)."""
    return ABOVE_INDEPENDENCE if lift > INDEPENDENT_LIFT else AT_OR_BELOW_INDEPENDENCE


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
    """A query result with its own column names; duplicated names are kept apart."""
    columns = _distinct(result.columns)
    return pd.DataFrame([list(row) for row in result.rows], columns=columns)


def records_frame(records: Sequence[ActivityRecord]) -> pd.DataFrame:
    """Activity-log records, one row each, in the order given."""
    columns = ["timestamp", "level", "operation", "params", "result", "detail"]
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


def _distinct(columns: Sequence[str]) -> list[str]:
    """Column names made unique with a numbered suffix, as a table needs distinct names."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for name in columns:
        seen[name] = seen.get(name, 0) + 1
        result.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return result
