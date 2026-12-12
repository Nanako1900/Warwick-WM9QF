"""Configuration, services and shared rendering for the dashboard pages.

The entry script reads the configuration once per run with :func:`load_dashboard_config`
and keeps it in the session state; every page takes it from there with
:func:`current_config` and builds the services it needs with the functions below.

Connections and caching: no SQLite connection is ever cached, because a
Streamlit rerun may run on another thread. Repositories and the SQL console are cheap and are
built on every run; each of their operations opens and closes its own connection. The only
cached object is the :class:`AlgorithmService`, which holds the co-occurrence graphs and
checks the data version on every call, so a cached graph is never used for changed data.
"""

# The signature of ``st.dataframe`` names pandas' ``Styler``, whose stub leaves part of its type
# unknown, so pyright's strict mode reports the call as "partially unknown". Only that one rule
# is relaxed, and only in this module, which is the only one that shows tables.
# pyright: reportUnknownMemberType=false

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd
import streamlit as st
from matplotlib.figure import Figure
from streamlit.column_config import NumberColumn, TextColumn

from basket_analytics.analytics.algorithm_service import AlgorithmService
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.analytics.validation_store import ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import ConfigError, ExportError, NoDataError
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import frames
from basket_analytics.ui.cli_common import IDENTIFIER_SUFFIX
from basket_analytics.ui.web_feedback import guarded, message_of
from basket_analytics.visualisation.charts import VisualisationService

CONFIG_KEY = "app_config"
CONFIG_ERROR_KEY = "app_config_error"
CONFIG_OPTION = "--config"
DATA_PAGE = "web_pages/data.py"
"""The Data page, relative to the entry script as ``st.page_link`` expects."""

WHOLE_NUMBER_FORMAT = "localized"
"""Display format of whole numbers in tables: with the reader's thousands separator."""

DOWNLOAD_TYPES = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
"""Media type of each kind of exported file, for the browser's download."""

NO_DATA_MESSAGE = (
    "No data has been imported yet. Go to the Data page and load the dataset first; every "
    "other page works on the imported data."
)


def load_dashboard_config(argv: Sequence[str]) -> AppConfig | None:
    """Read the configuration and keep it, or the reason it could not be read, for the pages.

    The file is looked up as on the command line: ``--config PATH`` after
    ``--`` on the ``streamlit run`` command line, then ``BASKET_CONFIG``, then ``config.toml``
    in the working directory. Arguments the dashboard does not know are ignored.

    Returns:
        The configuration, or ``None`` if it could not be read; every page then says why.
    """
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument(CONFIG_OPTION, type=Path, default=None)
    arguments, _ = parser.parse_known_args(list(argv))
    explicit: Path | None = arguments.config
    try:
        config = AppConfig.load(explicit)
    except ConfigError as error:
        st.session_state.pop(CONFIG_KEY, None)
        st.session_state[CONFIG_ERROR_KEY] = message_of(error)
        return None
    st.session_state.pop(CONFIG_ERROR_KEY, None)
    st.session_state[CONFIG_KEY] = config
    return config


def current_config() -> AppConfig:
    """The configuration the entry script read on this run.

    If it could not be read, the page says why and stops here: nothing works without it.
    """
    config = st.session_state.get(CONFIG_KEY)
    if not isinstance(config, AppConfig):
        reason = st.session_state.get(CONFIG_ERROR_KEY, "it was not read")
        st.error(f"The dashboard cannot read its configuration: {reason}")
        st.stop()
    return config


def repository(config: AppConfig) -> BasketRepository:
    """A repository on the configured database; it opens a connection per operation."""
    return BasketRepository(DatabaseManager(config.paths.database))


def analytics(config: AppConfig) -> BasketAnalytics:
    """The statistics service on the configured database."""
    return BasketAnalytics(repository(config))


def algorithms(config: AppConfig) -> AlgorithmService:
    """The algorithm service for the configured database, shared by every session."""
    return _cached_algorithms(str(config.paths.database))


def visualisation(config: AppConfig) -> VisualisationService:
    """The chart service, drawing from the statistics and the shared algorithm service."""
    return VisualisationService(analytics(config), algorithms(config), config.analytics)


def sql_console(config: AppConfig) -> SqlConsole:
    """A console with the configured row and time limits; it opens a connection per query."""
    database = DatabaseManager(config.paths.database)
    return SqlConsole(
        database, row_limit=config.ui.sql_row_limit, timeout_secs=config.ui.sql_timeout_secs
    )


def validation_store(config: AppConfig) -> ValidationStore:
    """The saved null-model results in the configured evidence directory."""
    return ValidationStore(config.paths.evidence_dir)


def has_data(config: AppConfig) -> bool:
    """Whether an import has filled the database (its file exists and records an import).

    A file that cannot be reached raises :class:`StorageError` with the reason, rather than
    counting as missing.
    """
    try:
        return bool(repository(config).recent_import_runs(1))
    except NoDataError:
        return False


def require_data(config: AppConfig) -> bool:
    """Whether the page can show data; if not, say why and link to the Data page."""
    present = guarded(config, "check_data", {}, lambda: has_data(config), on_render=True)
    if present is None:
        return False
    if not present:
        st.info(NO_DATA_MESSAGE)
        st.page_link(DATA_PAGE, label="Go to the Data page", icon=":material/arrow_forward:")
    return present


def show_table(
    frame: pd.DataFrame,
    empty_message: str = "Nothing to show.",
    formats: Mapping[str, str] | None = None,
    fitted: Sequence[str] = (),
) -> None:
    """Show a table without the row index, or ``empty_message`` if it has no rows.

    Whole numbers get thousands separators, as on the command line, except identifiers;
    ``formats`` gives a printf-style display format for particular columns. A column with a
    missing value is written out as text with ``NULL`` for it (:func:`frames.with_visible_nulls`),
    numbers aligned to the right, and every text column is as wide as its longest text
    (:func:`frames.text_column_widths`), except that the text columns in ``fitted`` are cut
    so that the table fits the page.
    """
    if frame.empty:
        st.caption(empty_message)
        return
    styles = formats or {}
    shown, numeric_text = frames.with_visible_nulls(frame, styles)
    columns = {
        str(column): NumberColumn(format=WHOLE_NUMBER_FORMAT)
        for column in shown.columns
        if pd.api.types.is_integer_dtype(shown[column])
        and not str(column).endswith(IDENTIFIER_SUFFIX)
    }
    columns.update(
        {name: NumberColumn(format=style) for name, style in styles.items() if name in shown}
    )
    columns.update(
        {
            name: TextColumn(width=width, alignment="right" if name in numeric_text else None)
            for name, width in frames.text_column_widths(shown, fitted).items()
        }
    )
    st.dataframe(shown, hide_index=True, width="content", column_config=columns)


def show_figure(figure: Figure, description: str) -> None:
    """Show a chart, described for screen readers by ``description``."""
    st.pyplot(figure, alt=description)


def offer_download(config: AppConfig, path: Path) -> None:
    """A download button for a file the page has exported (the file stays in ``export_dir``)."""
    content = guarded(
        config, "download", {"file": path.name}, lambda: _file_bytes(path), on_render=True
    )
    if content is None:
        return
    st.download_button(
        f"Download {path.name}",
        data=content,
        file_name=path.name,
        mime=DOWNLOAD_TYPES.get(path.suffix),
        on_click="ignore",
        key=f"download_{path.name}",
        icon=":material/file_download:",
    )


def _file_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise ExportError(f"Cannot read the exported file {path}: {error.strerror}") from error


@st.cache_resource(show_spinner=False)
def _cached_algorithms(database: str) -> AlgorithmService:
    """One algorithm service per database file, kept across reruns and sessions."""
    return AlgorithmService(BasketRepository(DatabaseManager(Path(database))))
