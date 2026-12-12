"""The Activity log page: the most recent operations and how they ended (EXT-3).

Records come from the activity log file through
:func:`~basket_analytics.activity_log.read_recent_records`, newest first. The tracebacks
that follow failures stay in the file for whoever maintains the system; the page shows only
the one-line records. This page works before any data has been imported.
"""

import streamlit as st

from basket_analytics.activity_log import read_recent_records
from basket_analytics.ui import frames
from basket_analytics.ui.cli_common import display_path
from basket_analytics.ui.web_feedback import guarded
from basket_analytics.ui.web_services import current_config, show_table

DEFAULT_RECORDS = 50
MAX_RECORDS = 1_000


def render() -> None:
    """Draw the Activity log page."""
    config = current_config()
    st.title("Activity log")
    log_file = config.paths.log_file
    st.caption(
        "What was done from the dashboard and the command line, with its inputs and outcome, "
        f"newest first. File: {display_path(log_file)} (failures also have their full "
        "technical details there)."
    )
    limit = st.number_input(
        "Records to show",
        min_value=1,
        max_value=MAX_RECORDS,
        value=DEFAULT_RECORDS,
        step=1,
        key="activity_limit",
    )
    records = guarded(
        config,
        "read_activity_log",
        {"limit": limit},
        lambda: read_recent_records(log_file, int(limit)),
        on_render=True,
    )
    if records is not None:
        show_table(
            frames.records_frame(records),
            "Nothing has been recorded yet.",
            fitted=frames.RECORD_FITTED_COLUMNS,
        )


render()
