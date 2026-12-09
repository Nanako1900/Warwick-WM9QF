"""The ``queries`` subcommand: the query library and three query plans as evidence (FR-6.11).

Runs every query of the :class:`QueryLibrary` with example parameters, and asks for the plan
of the three indexed retrievals of docs/03 §4, through the same restricted
:class:`SqlConsole` as the dashboard's SQL page (the exception written into docs/02 §1). The
SQL text shown comes from the library and from :func:`find_lines_query`; none is written here.

Files under ``<evidence_dir>/sql/`` (docs/06 §4, Appendix C):

- ``named_queries.md``: identifier, title, purpose, parameters, SQL and first rows of each
  query, then the three plans, ready to paste into the appendix;
- ``Q01.csv`` to ``Q14.csv``: every row the console returned for each query;
- ``query_plans.csv``: the rows of the three plans.
"""

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TextIO

from basket_analytics.config import AnalyticsSettings, AppConfig
from basket_analytics.exceptions import ExportError
from basket_analytics.models import BasketFilter, ConsoleResult, SqlValue
from basket_analytics.storage.console import Parameters, SqlConsole
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import NamedQuery, QueryLibrary
from basket_analytics.storage.reader import find_lines_query
from basket_analytics.ui.cli_common import (
    EXIT_SUCCESS,
    LEFT,
    RIGHT,
    aligned,
    column_alignment,
    display_path,
    format_cell,
    run_recorded,
)

QUERIES = "queries"
SQL_EVIDENCE_DIR = "sql"
MARKDOWN_FILE = "named_queries.md"
PLANS_FILE = "query_plans.csv"
PLAN_COLUMNS = ("plan", "id", "parent", "detail")
PREVIEW_ROWS = 10
"""Rows of each result shown in the Markdown file; the CSV files hold all of them."""
EXAMPLE_ITEM = "sausage"
"""Item for Q09; docs/05 §3 lists its expected recommendations."""
RANKS_PER_MONTH = 3
"""Q11 lists the top three items of each month (docs/03 §5)."""
FILE_ENCODING = "utf-8"
CSV_LINE_TERMINATOR = "\n"

_MONTHLY_RANKS = "Q11"
_PLAN_INDENT = "  "


@dataclass(frozen=True)
class PlanExample:
    """One retrieval of docs/03 §4 whose query plan is part of the evidence."""

    title: str
    basket_filter: BasketFilter


PLAN_EXAMPLES = (
    PlanExample("Retrieval by member", BasketFilter(member_id=1808)),
    PlanExample(
        "Retrieval by date range",
        BasketFilter(date_from=date(2015, 1, 1), date_to=date(2015, 1, 31)),
    ),
    PlanExample("Retrieval by item", BasketFilter(item_contains="milk")),
)


@dataclass(frozen=True)
class QueryRun:
    """A named query, the parameters it ran with and its result."""

    query: NamedQuery
    params: Mapping[str, SqlValue]
    result: ConsoleResult


@dataclass(frozen=True)
class PlanRun:
    """A retrieval statement, its parameters and its ``EXPLAIN QUERY PLAN`` rows."""

    title: str
    sql: str
    params: tuple[SqlValue, ...]
    result: ConsoleResult


@dataclass(frozen=True)
class QueryEvidence:
    """Everything ``queries`` ran and wrote."""

    queries: tuple[QueryRun, ...]
    plans: tuple[PlanRun, ...]
    files: tuple[Path, ...]


def run_queries(config: AppConfig, stdout: TextIO) -> int:
    """Run the named queries and plans, write the evidence files and print a summary."""
    console = SqlConsole(
        DatabaseManager(config.paths.database),
        row_limit=config.ui.sql_row_limit,
        timeout_secs=config.ui.sql_timeout_secs,
    )
    directory = config.paths.evidence_dir / SQL_EVIDENCE_DIR
    evidence = run_recorded(
        config,
        QUERIES,
        {"database": config.paths.database.name},
        lambda: collect_evidence(console, config, directory),
        lambda done: (
            f"{len(done.queries)} queries, {len(done.plans)} plans, {len(done.files)} files"
        ),
    )
    stdout.write(format_queries_summary(evidence, directory, config.ui.sql_row_limit))
    return EXIT_SUCCESS


def example_parameters(query: NamedQuery, analytics: AnalyticsSettings) -> dict[str, SqlValue]:
    """Return example values for the parameters ``query`` declares.

    ``n`` is the configured default length of a ranking (three ranks for Q11), ``item`` is
    :data:`EXAMPLE_ITEM`, ``min_count`` is the configured minimum of shared baskets and
    ``metric`` the configured default ranking metric.
    """
    examples: dict[str, SqlValue] = {
        "n": RANKS_PER_MONTH if query.query_id == _MONTHLY_RANKS else analytics.default_top_n,
        "item": EXAMPLE_ITEM,
        "min_count": analytics.min_pair_count,
        "metric": analytics.default_metric,
    }
    return {name: examples[name] for name in query.parameters}


def collect_evidence(console: SqlConsole, config: AppConfig, directory: Path) -> QueryEvidence:
    """Run every named query and plan, then write the files; nothing is written on failure."""
    queries = tuple(_run_query(console, query, config.analytics) for query in QueryLibrary())
    plans = tuple(_run_plan(console, example, config.ui.page_size) for example in PLAN_EXAMPLES)
    return QueryEvidence(queries, plans, write_evidence(directory, queries, plans))


def write_evidence(
    directory: Path, queries: Sequence[QueryRun], plans: Sequence[PlanRun]
) -> tuple[Path, ...]:
    """Write the Markdown file and the CSV files; return their paths.

    Raises:
        ExportError: If the directory or a file cannot be written.
    """
    try:
        directory.mkdir(parents=True, exist_ok=True)
        markdown = directory / MARKDOWN_FILE
        markdown.write_text(render_markdown(queries, plans), encoding=FILE_ENCODING)
        csv_files = [
            _write_csv(directory / f"{run.query.query_id}.csv", run.result.columns, run.result.rows)
            for run in queries
        ]
        plan_file = _write_csv(directory / PLANS_FILE, PLAN_COLUMNS, _plan_rows(plans))
    except OSError as error:
        message = f"Cannot write the SQL evidence to {display_path(directory)}: {error.strerror}"
        raise ExportError(message) from error
    return (markdown, *csv_files, plan_file)


def render_markdown(queries: Sequence[QueryRun], plans: Sequence[PlanRun]) -> str:
    """Render the queries and plans as one Markdown document for Appendix C."""
    header = (
        "# Named queries and query plans\n\n"
        f"Generated by `basket-analytics {QUERIES}` through the restricted SQL console. Each "
        f"result shows its first {PREVIEW_ROWS} rows; the CSV file of the same name holds every "
        "row the console returned."
    )
    plans_header = (
        "## Query plans for retrieval by member, date range and item\n\n"
        "The statement is the one the Browse page runs for one page of results."
    )
    sections = [
        header,
        *(_query_section(run) for run in queries),
        plans_header,
        *(_plan_section(run) for run in plans),
    ]
    return "\n\n".join(sections) + "\n"


def format_queries_summary(evidence: QueryEvidence, directory: Path, row_limit: int) -> str:
    """Render what ``queries`` ran and wrote as short plain-text tables."""
    query_rows = [
        (
            run.query.query_id,
            run.query.title,
            f"{len(run.result.rows):,}",
            "truncated" if run.result.truncated else "",
        )
        for run in evidence.queries
    ]
    plan_rows = [(run.title, "; ".join(_plan_lines(run.result, ""))) for run in evidence.plans]
    sections = [
        [
            f"Named queries (rows returned; the SQL console stops at {row_limit:,})",
            *aligned(query_rows, LEFT + LEFT + RIGHT + LEFT),
        ],
        ["Query plans", *aligned(plan_rows, LEFT + LEFT)],
        [
            f"Wrote {len(evidence.files)} files to {display_path(directory)}: {MARKDOWN_FILE} "
            f"for the appendix, {PLANS_FILE} and one CSV file per query",
        ],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def _run_query(console: SqlConsole, query: NamedQuery, analytics: AnalyticsSettings) -> QueryRun:
    params = example_parameters(query, analytics)
    return QueryRun(query, params, console.run_named(query.query_id, params))


def _run_plan(console: SqlConsole, example: PlanExample, page_size: int) -> PlanRun:
    sql, params = find_lines_query(example.basket_filter, limit=page_size, offset=0)
    return PlanRun(example.title, sql, params, console.explain(sql, params))


def _query_section(run: QueryRun) -> str:
    query, result = run.query, run.result
    return "\n\n".join(
        [
            f"## {query.query_id} {query.title}",
            query.purpose,
            f"Parameters: {_describe_params(run.params)}",
            _code_block("sql", query.sql),
            _row_count(run),
            *_markdown_table(result.columns, result.rows[:PREVIEW_ROWS]),
        ]
    )


def _plan_section(run: PlanRun) -> str:
    return "\n\n".join(
        [
            f"### {run.title}",
            f"Parameters: {_describe_params(run.params)}",
            _code_block("sql", run.sql),
            _code_block("text", "\n".join(_plan_lines(run.result, _PLAN_INDENT))),
        ]
    )


def _describe_params(params: Parameters) -> str:
    if not params:
        return "none"
    if isinstance(params, Mapping):
        return ", ".join(f"`:{name}` = `{value!r}`" for name, value in params.items())
    return ", ".join(f"`{value!r}`" for value in params)


def _code_block(language: str, text: str) -> str:
    return f"```{language}\n{text.strip()}\n```"


def _row_count(run: QueryRun) -> str:
    result = run.result
    shown = min(len(result.rows), PREVIEW_ROWS)
    if result.truncated:
        return (
            f"Rows: more than {result.row_limit:,}; the SQL console stopped at its limit of "
            f"{result.row_limit:,} rows (first {shown} shown, {len(result.rows):,} in "
            f"`{run.query.query_id}.csv`)."
        )
    preview = f" (first {shown} shown)" if len(result.rows) > PREVIEW_ROWS else ""
    return f"Rows: {len(result.rows):,}{preview}."


def _markdown_table(columns: Sequence[str], rows: Sequence[Sequence[SqlValue]]) -> list[str]:
    """A Markdown table as one string in a list, or nothing for a result without rows."""
    if not rows:
        return []
    alignment = column_alignment(rows, len(columns))
    rule = "|" + "|".join("---:" if align == RIGHT else "---" for align in alignment) + "|"
    lines = [_markdown_row(columns), rule]
    lines.extend(
        _markdown_row(
            [format_cell(value, column) for value, column in zip(row, columns, strict=True)]
        )
        for row in rows
    )
    return ["\n".join(lines)]


def _markdown_row(cells: Iterable[str]) -> str:
    return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"


def _plan_lines(result: ConsoleResult, indent: str) -> list[str]:
    """The ``detail`` of each plan step, indented by its depth in the plan tree."""
    depths: dict[SqlValue, int] = {}
    lines: list[str] = []
    for step, parent, *_, detail in result.rows:
        depth = depths.get(parent, -1) + 1  # top-level steps have parent 0, which is no step
        depths[step] = depth
        lines.append(indent * depth + str(detail))
    return lines


def _plan_rows(plans: Sequence[PlanRun]) -> list[tuple[SqlValue, ...]]:
    return [(run.title, row[0], row[1], row[-1]) for run in plans for row in run.result.rows]


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[Sequence[SqlValue]]) -> Path:
    with path.open("w", newline="", encoding=FILE_ENCODING) as handle:
        writer = csv.writer(handle, lineterminator=CSV_LINE_TERMINATOR)
        writer.writerow(columns)
        writer.writerows(rows)
    return path
