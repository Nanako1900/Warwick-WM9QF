"""The ``summary`` subcommand: overview figures and rankings as aligned tables (FR-6.11).

The figures come from :class:`BasketAnalytics` (FR-4.1 to FR-4.3), the same service the
dashboard's Analytics page uses; ``analytics.default_top_n`` in the configuration sets the
length of each ranking.
"""

from typing import TextIO

import pandas as pd

from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.config import AppConfig
from basket_analytics.models import DatasetSummary
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui.cli_common import (
    EXIT_SUCCESS,
    LEFT,
    RIGHT,
    aligned,
    format_cell,
    run_recorded,
    table_lines,
)

SUMMARY = "summary"


def run_summary(config: AppConfig, stdout: TextIO) -> int:
    """Print the dataset overview and the item and member rankings."""
    analytics = BasketAnalytics(BasketRepository(DatabaseManager(config.paths.database)))
    top_n = config.analytics.default_top_n
    params = {"database": config.paths.database.name, "n": top_n}
    report = run_recorded(
        config,
        SUMMARY,
        params,
        lambda: format_summary(analytics, top_n),
        lambda _: f"overview and three rankings of {top_n}",
    )
    stdout.write(report)
    return EXIT_SUCCESS


def format_summary(analytics: BasketAnalytics, top_n: int) -> str:
    """Render the overview and the rankings of most and least purchased items and of members."""
    sections = [
        ["Dataset overview", *aligned(_overview_rows(analytics.summary()), LEFT + RIGHT)],
        [f"Most purchased items (top {top_n} by units)", *_frame_lines(analytics.top_items(top_n))],
        [
            f"Least purchased items (bottom {top_n} by units)",
            *_frame_lines(analytics.bottom_items(top_n)),
        ],
        [
            f"Most active members (top {top_n} by baskets)",
            *_frame_lines(analytics.top_members(top_n)),
        ],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def _overview_rows(summary: DatasetSummary) -> list[tuple[str, ...]]:
    figures: list[tuple[str, object]] = [
        ("Units", summary.units),
        ("Basket lines", summary.basket_lines),
        ("Members", summary.members),
        ("Items", summary.items),
        ("Baskets", summary.baskets),
        ("First basket date", summary.first_date),
        ("Last basket date", summary.last_date),
    ]
    return [(label, format_cell(value, label)) for label, value in figures]


def _frame_lines(frame: pd.DataFrame) -> list[str]:
    columns = [str(column) for column in frame.columns]
    return table_lines(columns, frame.itertuples(index=False, name=None))
