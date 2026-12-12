"""The Browse page: the cleaned basket lines, six filters, paging and CSV export.

Covers FR-6.2 (view cleaned records), FR-6.4 (filter, FR-4.8 and FR-4.9) and FR-6.8 with
EXT-1 (export the filtered lines). The filter semantics are those of ``BasketFilter``; the lines
come one page at a time from :meth:`BasketReader.find_lines`, ``ui.page_size`` lines a page.
"""

from pathlib import Path

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from basket_analytics.config import AppConfig
from basket_analytics.export.exporters import CsvExporter
from basket_analytics.models import BasketFilter
from basket_analytics.ui import frames, wording
from basket_analytics.ui.cli_common import display_path
from basket_analytics.ui.form_inputs import (
    FIRST_PAGE,
    FilterInputs,
    basket_filter,
    page_count,
    page_offset,
)
from basket_analytics.ui.web_feedback import flash, guarded, perform, show_flash
from basket_analytics.ui.web_services import (
    current_config,
    offer_download,
    repository,
    require_data,
    show_table,
)
from basket_analytics.validation import InputValidator

FILTER = "filter_lines"
EXPORT = "export_filtered_csv"
# Name of the exported file in export_dir; each export replaces the previous one.
EXPORT_FILE = "filtered_basket_lines.csv"

LAST_MONTH = 12
LAST_YEAR = 9999

_FILTER_KEY = "browse_filter"
_PAGE_KEY = "browse_page"
_EXPORTED_KEY = "browse_exported"
_INPUT_KEYS = (
    "browse_member",
    "browse_item",
    "browse_from",
    "browse_to",
    "browse_year",
    "browse_month",
    "browse_min_size",
    "browse_max_size",
    "browse_min_item_baskets",
)


def render() -> None:
    """Draw the Browse page."""
    config = current_config()
    st.title("Browse")
    st.caption(
        "The cleaned basket lines: one row per item in a basket, with its quantity. "
        "Filters combine with AND; the table is in date, member and item order."
    )
    if not require_data(config):
        return
    _filter_form(config)
    current = st.session_state.get(_FILTER_KEY, BasketFilter())
    if not isinstance(current, BasketFilter):
        current = BasketFilter()
    st.caption(wording.filter_description(current))
    _lines_table(config, current)
    _export(config, current)


def _filter_form(config: AppConfig) -> None:
    """The six filters of FR-4.8 and FR-4.9; applying them goes back to the first page."""
    with st.form("browse_filters"):
        member_column, item_column, from_column, to_column = st.columns(4)
        member = member_column.text_input("Member number", key=_INPUT_KEYS[0])
        item = item_column.text_input("Item name contains", key=_INPUT_KEYS[1])
        date_from = from_column.text_input("From date (YYYY-MM-DD)", key=_INPUT_KEYS[2])
        date_to = to_column.text_input("To date (YYYY-MM-DD)", key=_INPUT_KEYS[3])
        year_column, month_column, low_column, high_column, often_column = st.columns(5)
        inputs = FilterInputs(
            member=member,
            item_contains=item,
            date_from=date_from,
            date_to=date_to,
            year=_whole(year_column, "Year", 1, LAST_YEAR, _INPUT_KEYS[4]),
            month=_whole(month_column, "Month (needs a year)", 1, LAST_MONTH, _INPUT_KEYS[5]),
            min_size=_whole(low_column, "Basket size from", 1, None, _INPUT_KEYS[6]),
            max_size=_whole(high_column, "Basket size to", 1, None, _INPUT_KEYS[7]),
            min_item_baskets=_whole(
                often_column, "Item in at least N baskets", 1, None, _INPUT_KEYS[8]
            ),
        )
        buttons = st.container(horizontal=True)
        applied = buttons.form_submit_button("Apply filters", type="primary", key="browse_apply")
        buttons.form_submit_button("Clear filters", on_click=_clear_filters, key="browse_clear")
    if applied:
        _apply(config, inputs)


def _whole(
    column: DeltaGenerator,
    label: str,
    low: int,
    high: int | None,
    key: str,
) -> int | None:
    """An optional whole-number box; empty means "do not filter on this"."""
    value = column.number_input(label, min_value=low, max_value=high, value=None, step=1, key=key)
    return None if value is None else int(value)


def _apply(config: AppConfig, inputs: FilterInputs) -> None:
    """Check the inputs and count the matches; keep the filter only if both succeed."""
    params = {"inputs": inputs}
    validator = InputValidator()

    def checked() -> BasketFilter:
        chosen = basket_filter(inputs, validator)
        repository(config).count_lines(chosen)  # also checks the year and month
        return chosen

    chosen = guarded(config, FILTER, params, checked)
    if chosen is not None:
        st.session_state[_FILTER_KEY] = chosen
        st.session_state[_PAGE_KEY] = FIRST_PAGE
        st.session_state.pop(_EXPORTED_KEY, None)


def _clear_filters() -> None:
    """Empty every filter box and show every line again."""
    for key in _INPUT_KEYS:
        st.session_state[key] = "" if key in _INPUT_KEYS[:4] else None
    st.session_state[_FILTER_KEY] = BasketFilter()
    st.session_state[_PAGE_KEY] = FIRST_PAGE
    st.session_state.pop(_EXPORTED_KEY, None)


def _lines_table(config: AppConfig, current: BasketFilter) -> None:
    """One page of the matching lines, with the page picker and the match count."""
    store = repository(config)
    total = guarded(
        config, FILTER, {"filter": current}, lambda: store.count_lines(current), on_render=True
    )
    if total is None:
        return
    size = config.ui.page_size
    pages = page_count(total, size)
    if st.session_state.get(_PAGE_KEY, FIRST_PAGE) > pages:
        st.session_state[_PAGE_KEY] = FIRST_PAGE
    page = int(
        st.number_input(
            f"Page (of {pages:,})", min_value=FIRST_PAGE, max_value=pages, step=1, key=_PAGE_KEY
        )
    )
    st.caption(wording.page_caption(page, pages, size, total))
    if total == 0:  # the caption has said so; an empty table would say it again
        return
    lines = guarded(
        config,
        FILTER,
        {"filter": current, "page": page},
        lambda: store.find_lines(current, limit=size, offset=page_offset(page, size)),
        on_render=True,
    )
    if lines is not None:
        show_table(frames.lines_frame(lines), "No basket line matches these filters.")


def _export(config: AppConfig, current: BasketFilter) -> None:
    """Write every matching line to a CSV file and offer it for download (EXT-1)."""
    st.subheader("Export")
    show_flash(EXPORT)
    destination = config.paths.export_dir / EXPORT_FILE
    if st.button("Export filtered CSV", key="export_filtered", icon=":material/download:"):

        def export() -> str:
            lines = repository(config).find_lines(current)
            [path] = CsvExporter().export(
                {"filtered_lines": frames.lines_frame(lines)}, destination
            )
            st.session_state[_EXPORTED_KEY] = path
            return f"Exported {len(lines):,} lines to {display_path(path)}."

        flash(EXPORT, perform(config, EXPORT, {"filter": current}, export))
        st.rerun()
    exported = st.session_state.get(_EXPORTED_KEY)
    if isinstance(exported, Path):
        offer_download(config, exported)


render()
