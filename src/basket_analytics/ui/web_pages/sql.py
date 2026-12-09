"""The SQL page: named queries and the user's own read-only statements (FR-6.3, docs/01 §3).

Statements run in the restricted :class:`SqlConsole`: a new read-only connection per
statement, an authorizer that allows only reading, no attached databases, a size and a time
limit, and at most ``ui.sql_row_limit`` rows, with a notice when there were more. A statement
the console refuses shows its reason, and nothing in the database changes. The named queries
are those of the :class:`QueryLibrary`, with the example parameters of the ``queries``
command filled in. This page writes no SQL of its own.
"""

from collections.abc import Callable

import streamlit as st

from basket_analytics.config import RANKING_METRICS, AppConfig
from basket_analytics.models import ConsoleResult, SqlValue
from basket_analytics.storage.queries import NamedQuery, QueryLibrary
from basket_analytics.ui import frames, wording
from basket_analytics.ui.cli_queries import example_parameters
from basket_analytics.ui.form_inputs import (
    ITEM_PARAMETER,
    optional_text,
    query_parameters,
    required,
)
from basket_analytics.ui.web_feedback import Params, recorded
from basket_analytics.ui.web_services import current_config, require_data, show_table, sql_console
from basket_analytics.validation import InputValidator

RUN_NAMED = "sql_named_query"
RUN_OWN = "sql_statement"
EXPLAIN = "sql_explain"
NAMED = "Named query"
OWN = "Your own statement"
STATEMENT_HEIGHT = 160
LOGGED_SQL_LENGTH = 200  # characters of a typed statement kept in the activity log

_TEXT_PARAMETERS = frozenset({ITEM_PARAMETER})
_CHOICE_PARAMETERS = {"metric": RANKING_METRICS}


def render() -> None:
    """Draw the SQL page."""
    config = current_config()
    st.title("SQL")
    st.caption(
        "Run one of the named queries, or type one statement that reads data. Statements "
        f"that would change anything are refused; at most {config.ui.sql_row_limit:,} rows "
        f"are shown and each statement may run for {config.ui.sql_timeout_secs:g} seconds."
    )
    if not require_data(config):
        return
    mode = st.radio("Query", [NAMED, OWN], horizontal=True, key="sql_mode")
    if mode == NAMED:
        _named_query(config)
    else:
        _own_statement(config)


def _named_query(config: AppConfig) -> None:
    """Pick a query of the library, see its SQL, adjust its parameters, run or explain it."""
    queries = list(QueryLibrary())
    query = st.selectbox(
        "Named query",
        queries,
        format_func=lambda named: f"{named.query_id} {named.title}",
        key="sql_query",
    )
    st.caption(query.purpose)
    st.code(query.sql.strip(), language="sql")
    raw = _parameters(config, query)
    buttons = st.container(horizontal=True)
    console = sql_console(config)
    validator = InputValidator()
    logged = {"query": query.query_id, **raw}
    if buttons.button("Run query", key="sql_run_named", type="primary"):
        _show(
            config,
            RUN_NAMED,
            logged,
            lambda: console.run_named(query.query_id, query_parameters(raw, validator)),
        )
    if buttons.button("Explain query plan", key="sql_explain_named"):
        _show(
            config,
            EXPLAIN,
            logged,
            lambda: console.explain(query.sql, query.bind(query_parameters(raw, validator))),
        )


def _parameters(config: AppConfig, query: NamedQuery) -> dict[str, SqlValue]:
    """One input per parameter of ``query``, starting from the example values."""
    examples = example_parameters(query, config.analytics)
    values: dict[str, SqlValue] = {}
    columns = st.columns(max(len(examples), 1))
    for column, (name, example) in zip(columns, examples.items(), strict=False):
        key = f"sql_{query.query_id}_{name}"
        if name in _CHOICE_PARAMETERS:
            options = _CHOICE_PARAMETERS[name]
            values[name] = column.selectbox(
                name, options, index=options.index(str(example)), key=key
            )
        elif name in _TEXT_PARAMETERS:
            values[name] = column.text_input(name, value=str(example), key=key)
        else:
            values[name] = int(
                column.number_input(name, min_value=1, value=int(str(example)), key=key)
            )
    return values


def _own_statement(config: AppConfig) -> None:
    """Type one statement; run it or show its query plan."""
    text = st.text_area(
        "Statement",
        height=STATEMENT_HEIGHT,
        key="sql_text",
        placeholder="One statement that reads data, for example from the items table.",
    )
    buttons = st.container(horizontal=True)
    console = sql_console(config)
    logged = {"sql": text[:LOGGED_SQL_LENGTH]}
    if buttons.button("Run statement", key="sql_run_own", type="primary"):
        _show(config, RUN_OWN, logged, lambda: console.execute(_statement(text)))
    if buttons.button("Explain query plan", key="sql_explain_own"):
        _show(config, EXPLAIN, logged, lambda: console.explain(_statement(text)))


def _statement(text: str) -> str:
    """The typed statement, which must not be empty."""
    return required(optional_text(text), "Type a statement first.")


def _show(
    config: AppConfig,
    operation: str,
    params: Params,
    run: Callable[[], ConsoleResult],
) -> None:
    """Run the request, record it, and show the rows or the reason it was refused."""
    result = recorded(config, operation, params, run, _describe)
    if result is None:
        return
    st.caption(f"{len(result.rows):,} rows, columns: {', '.join(result.columns)}.")
    if result.truncated:
        st.warning(wording.truncation_notice(result))
    show_table(frames.console_frame(result), "The query returned no rows.")


def _describe(result: ConsoleResult) -> str:
    more = ", more not shown" if result.truncated else ""
    return f"{len(result.rows)} rows{more}"


render()
