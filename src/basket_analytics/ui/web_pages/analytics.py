"""The Analytics page: overview, rankings, trends, distributions, charts and exports.

Covers FR-6.6 (statistics, FR-4.1 to FR-4.5 and FR-4.10), FR-6.9 (charts CH-1 to CH-4 and
CH-6) and FR-6.8 (export): the statistics tables go to CSV (EXT-1) and to one Excel workbook
with a sheet per table (EXT-2), and the two AI-ready tables of FR-4.12 to CSV. Every figure
comes from :class:`BasketAnalytics` and every chart from :class:`VisualisationService`.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

import pandas as pd
import streamlit as st
from matplotlib.figure import Figure

from basket_analytics.config import AppConfig
from basket_analytics.export.exporters import (
    CsvExporter,
    ExcelExporter,
    ReportExporter,
    export_ai_ready,
)
from basket_analytics.models import DatasetSummary
from basket_analytics.ui import frames
from basket_analytics.ui.cli_common import display_path
from basket_analytics.ui.web_feedback import flash, guarded, perform, show_flash
from basket_analytics.ui.web_services import (
    analytics,
    current_config,
    offer_download,
    require_data,
    show_figure,
    show_table,
    visualisation,
)
from basket_analytics.validation import InputValidator

EXPORT_STATISTICS = "export_statistics"
EXPORT_AI_READY = "export_ai_ready"
STATISTICS_DIR = "statistics"
WORKBOOK_FILE = "basket_statistics.xlsx"
AI_READY_DIR = "ai_ready"
MAX_RANKING = 100  # longest ranking the page offers

_EXPORTED_KEY = "analytics_exported"


def render() -> None:
    """Draw the Analytics page."""
    config = current_config()
    st.title("Analytics")
    st.caption(
        "What customers bought: how much, how often and in which combinations. The dataset "
        "has no prices, so nothing here is about sales or revenue."
    )
    if not require_data(config):
        return
    _overview(config)
    top_n = _ranking_length(config)
    if top_n is None:
        return
    _rankings(config, top_n)
    _trends_and_distributions(config)
    _charts(config, top_n)
    _exports(config, top_n)


def _overview(config: AppConfig) -> None:
    """The four headline figures of FR-4.1."""
    summary = guarded(config, "overview", {}, lambda: analytics(config).summary(), on_render=True)
    if summary is None:
        return
    units, members, items, baskets = st.columns(4)
    units.metric("Units bought", f"{summary.units:,}")
    members.metric("Members", f"{summary.members:,}")
    items.metric("Items", f"{summary.items:,}")
    baskets.metric("Baskets", f"{summary.baskets:,}")
    st.caption(_overview_note(summary))


def _overview_note(summary: DatasetSummary) -> str:
    first = "-" if summary.first_date is None else summary.first_date.isoformat()
    last = "-" if summary.last_date is None else summary.last_date.isoformat()
    return (
        f"{summary.basket_lines:,} basket lines from {first} to {last}. Members and items are "
        "counted only if they appear in at least one basket; a basket is everything one "
        "member bought on one day."
    )


def _ranking_length(config: AppConfig) -> int | None:
    """How many rows each ranking shows, checked as k (EXT-4)."""
    value = st.number_input(
        "Rows per ranking",
        min_value=1,
        max_value=MAX_RANKING,
        value=config.analytics.default_top_n,
        step=1,
        key="analytics_top_n",
    )
    validator = InputValidator()
    return guarded(
        config,
        "rankings",
        {"n": value},
        lambda: validator.validate_top_k(int(value)),
        on_render=True,
    )


def _rankings(config: AppConfig, top_n: int) -> None:
    """Most and least purchased items, most active members and repeat purchasers."""
    service = analytics(config)
    st.subheader("Rankings")
    most, least = st.columns(2)
    with most:
        st.markdown(f"**Most purchased items** (top {top_n} by units)")
        _table(config, "top_items", lambda: service.top_items(top_n))
    with least:
        st.markdown(f"**Least purchased items** (bottom {top_n} by units, ties by name)")
        _table(config, "bottom_items", lambda: service.bottom_items(top_n))
    active, repeats = st.columns(2)
    with active:
        st.markdown(f"**Most active members** (top {top_n} by baskets, then units)")
        _table(config, "top_members", lambda: service.top_members(top_n))
    with repeats:
        st.markdown("**Repeat purchases** (members who bought an item in several baskets)")
        _table(config, "repeat_purchasers", lambda: service.repeat_purchasers(top_n))


def _trends_and_distributions(config: AppConfig) -> None:
    """Baskets per month and the distribution of basket sizes."""
    service = analytics(config)
    trends, sizes = st.columns(2)
    with trends:
        st.subheader("Baskets per month")
        _table(config, "monthly_baskets", service.monthly_baskets)
    with sizes:
        st.subheader("Basket sizes")
        st.caption("How many baskets hold each number of distinct items.")
        _table(config, "basket_sizes", service.basket_sizes)


def _charts(config: AppConfig, top_n: int) -> None:
    """CH-1 to CH-4 and CH-6, two to a row."""
    charts = visualisation(config)
    st.subheader("Charts")
    drawings: Sequence[tuple[str, Callable[[], Figure], str]] = (
        ("CH-1", lambda: charts.top_items(top_n), "Bar chart of the most purchased items."),
        ("CH-2", charts.monthly_baskets, "Line chart of the number of baskets per month."),
        ("CH-3", charts.basket_sizes, "Bar chart of how many baskets hold each number of items."),
        ("CH-4", lambda: charts.top_members(top_n), "Bar chart of the most active members."),
        ("CH-6", charts.weekday_baskets, "Bar chart of baskets on each day of the week."),
    )
    columns = st.columns(2)
    for index, (chart, draw, description) in enumerate(drawings):
        with columns[index % len(columns)]:
            figure = guarded(config, "chart", {"chart": chart}, draw, on_render=True)
            if figure is not None:
                show_figure(figure, description)


def _exports(config: AppConfig, top_n: int) -> None:
    """Statistics tables to CSV and Excel; the AI-ready tables to CSV (FR-6.8)."""
    st.subheader("Export")
    show_flash(EXPORT_STATISTICS)
    buttons = st.container(horizontal=True)
    if buttons.button("Export statistics (CSV and Excel)", key="export_statistics"):
        outcome = perform(config, EXPORT_STATISTICS, {"n": top_n}, _statistics(config, top_n))
        flash(EXPORT_STATISTICS, outcome)
        st.rerun()
    if buttons.button("Export AI-ready data (CSV)", key="export_ai_ready"):
        flash(EXPORT_STATISTICS, perform(config, EXPORT_AI_READY, {}, _ai_ready(config)))
        st.rerun()
    for path in _exported_files():
        offer_download(config, path)


def _statistics(config: AppConfig, top_n: int) -> Callable[[], str]:
    def export() -> str:
        tables = frames.statistics_tables(analytics(config), top_n)
        export_dir = config.paths.export_dir
        formats: tuple[tuple[ReportExporter, Path], ...] = (
            (CsvExporter(), export_dir / STATISTICS_DIR),
            (ExcelExporter(), export_dir / WORKBOOK_FILE),
        )
        csv_files, [workbook] = (exporter.export(tables, path) for exporter, path in formats)
        st.session_state[_EXPORTED_KEY] = (workbook, *csv_files)
        return (
            f"Exported {len(tables)} tables: one sheet each in {display_path(workbook)}, and "
            f"one CSV file each in {display_path(export_dir / STATISTICS_DIR)}."
        )

    return export


def _ai_ready(config: AppConfig) -> Callable[[], str]:
    def export() -> str:
        files = export_ai_ready(analytics(config), config.paths.export_dir / AI_READY_DIR)
        st.session_state[_EXPORTED_KEY] = tuple(files)
        names = " and ".join(display_path(path) for path in files)
        return f"Exported the AI-ready member features and basket transactions to {names}."

    return export


def _exported_files() -> list[Path]:
    """The files of the last export in this session, workbook first."""
    stored = st.session_state.get(_EXPORTED_KEY)
    if not isinstance(stored, tuple):
        return []
    return [item for item in cast("tuple[object, ...]", stored) if isinstance(item, Path)]


def _table(config: AppConfig, name: str, read: Callable[[], pd.DataFrame]) -> None:
    frame = guarded(config, name, {}, read, on_render=True)
    if frame is not None:
        show_table(frame)


render()
