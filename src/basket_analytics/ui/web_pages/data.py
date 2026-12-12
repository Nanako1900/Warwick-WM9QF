"""The Data page: load or refresh the dataset, the cleaning report and the database (FR-6.1).

Loading rebuilds the database from the configured CSV file through
:class:`IngestionPipeline`. Once data exist, that overwrites every change made on the Manage
page, so a refresh asks for confirmation first and says how much is stored.
The full cleaning report comes back from the pipeline, so it is shown right after a load in
this session, with the time the load took (NFR-2); the import records in the database keep its
headline figures.
"""

from functools import partial

import streamlit as st

from basket_analytics.config import AppConfig
from basket_analytics.pipeline import IngestionPipeline, IngestionResult
from basket_analytics.ui import frames, wording
from basket_analytics.ui.cli_common import display_path, seconds_text
from basket_analytics.ui.web_feedback import (
    PendingAction,
    ask_to_confirm,
    confirmation,
    guarded,
    is_pending,
    run_and_rerun,
    show_flash,
)
from basket_analytics.ui.web_services import current_config, has_data, repository, show_table

LOAD = "load_dataset"
RECENT_RUNS = 5  # import records listed on the page, newest first

# Session key of the latest IngestionResult, for its cleaning report.
_LAST_RESULT = "data_last_ingest"


def render() -> None:
    """Draw the Data page."""
    config = current_config()
    st.title("Data")
    st.caption(
        "Load the supermarket basket dataset, clean it and store it in the database. "
        f"Source file: {config.paths.raw_csv.name}; database: {config.paths.database.name}."
    )
    present = guarded(config, "check_data", {}, lambda: has_data(config), on_render=True)
    if present is None:
        return
    _load_controls(config, present)
    _cleaning_report()
    if present:
        _database_contents(config)


def _load_controls(config: AppConfig, present: bool) -> None:
    """The load or refresh button, its confirmation and the outcome of the last load."""
    show_flash(LOAD)
    confirmation(config, LOAD)
    if is_pending(LOAD):
        return
    if not present:
        st.info("No data has been imported yet. Load the dataset to start.")
    label = "Refresh dataset" if present else "Load dataset"
    if not st.button(label, key="load_dataset", type="primary", icon=":material/upload:"):
        return
    params = {"source": config.paths.raw_csv.name}
    if not present:
        run_and_rerun(config, LOAD, LOAD, params, partial(_load, config))
    counts = guarded(config, LOAD, params, lambda: repository(config).table_counts())
    if counts is not None:
        question = wording.refresh_question(config.paths.raw_csv.name, counts)
        confirm = "Refresh and lose manual changes"
        ask_to_confirm(LOAD, PendingAction(LOAD, question, confirm, partial(_load, config), params))


def _load(config: AppConfig) -> str:
    """Run the pipeline, keep its result for the cleaning report and summarise it."""
    result = IngestionPipeline.from_config(config).run(config.paths.raw_csv)
    st.session_state[_LAST_RESULT] = result
    report = result.report
    return (
        f"Loaded {result.import_run.info.source_file}: {report.raw_rows:,} raw rows became "
        f"{report.basket_lines:,} basket lines "
        f"({wording.count_of(report.merged_duplicates, 'duplicate row')} merged, "
        f"{report.rejected_rows:,} rejected) in {seconds_text(result.elapsed_seconds)}."
    )


def _cleaning_report() -> None:
    """The cleaning report of the load made in this session, if there was one."""
    result = st.session_state.get(_LAST_RESULT)
    if not isinstance(result, IngestionResult):
        return
    report = result.report
    st.subheader("Cleaning report of the last load")
    summary_column, steps_column = st.columns(2)
    with summary_column:
        show_table(frames.cleaning_summary_frame(report))
    with steps_column:
        show_table(frames.cleaning_steps_frame(report))
        show_table(frames.quantity_frame(report))
    st.markdown(f"**Item names changed by normalisation** ({report.normalised_name_count})")
    show_table(frames.normalised_names_frame(report), "No item name needed normalising.")
    st.caption(
        f"Loaded, cleaned and stored in {seconds_text(result.elapsed_seconds)}. "
        f"Cleaned lines: {display_path(result.cleaned_csv)}. "
        f"Rejected rows, with the reason for each: {display_path(result.rejects_csv)}."
    )


def _database_contents(config: AppConfig) -> None:
    """Rows per table and the most recent imports."""
    store = repository(config)
    counts = guarded(config, "table_counts", {}, store.table_counts, on_render=True)
    runs = guarded(
        config, "import_runs", {}, lambda: store.recent_import_runs(RECENT_RUNS), on_render=True
    )
    st.subheader("Database tables")
    if counts is not None:
        show_table(frames.table_counts_frame(counts))
    st.subheader("Recent imports")
    if runs is not None:
        show_table(frames.import_sources_frame(runs))
        show_table(frames.import_counts_frame(runs))
        st.caption(
            "Each import records the source file, its MD5 checksum, when it ran (in UTC) and "
            "how many rows it read, rejected, merged and stored; both tables list the same "
            "imports, newest first."
        )


render()
