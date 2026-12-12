"""The ``benchmark`` subcommand: timing experiments on the graph, the heap and the database.

Runs :class:`~basket_analytics.analytics.benchmark_service.BenchmarkService` with the
``[benchmark]`` settings of the configuration (FR-5.6, FR-3.14, NFR-11) and prints four tables,
with times in milliseconds: graph construction, the bounded heap against a full sort (with the
candidates in random and in ascending order), the lookups with and without their indexes, and
the SQL self-join Q08 against reading the baskets from the database and building the graph
from them. The evidence directories are checked before anything is timed, so one that cannot
be written fails at once.

Files under ``<evidence_dir>/algorithms/``:

- ``benchmark_graph_build.csv`` and ``benchmark_top_k.csv``: the two in-memory experiments;
- ``benchmark_graph_vs_sql.png`` and ``benchmark_heap_vs_sort.png``: their charts;
- ``benchmark_summary.md``: the assumption behind the synthetic data, every table, what the
  measurements show (:mod:`~basket_analytics.ui.cli_benchmark_findings`), and the exact SQL of
  each lookup variant and of Q08 with its query plan at the first scale, ready for the
  report's appendix.

Files under ``<evidence_dir>/sql/``:

- ``benchmark_lookups.csv``: each lookup at each scale, with and without its index, the
  speed-up and both query plans;
- ``benchmark_pairs.csv``: Q08, reading the baskets and building the graph at each scale,
  and whether Q08 and the graph agree.

The CSV files hold times in seconds at full precision.
"""

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TextIO

import pandas as pd

from basket_analytics.algorithms.benchmark import GraphBuildTiming, TopKTiming
from basket_analytics.analytics.benchmark_service import (
    BenchmarkReport,
    BenchmarkService,
    ScaleResult,
)
from basket_analytics.config import AppConfig, BenchmarkSettings
from basket_analytics.exceptions import ExportError
from basket_analytics.export.exporters import CsvExporter, prepare_directory
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import QueryLibrary
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.sql_benchmark import LOOKUP_STATEMENTS, PAIR_QUERY, LookupTiming
from basket_analytics.ui.cli_benchmark_findings import findings_markdown
from basket_analytics.ui.cli_common import (
    EXIT_SUCCESS,
    LEFT,
    RIGHT,
    aligned,
    column_alignment,
    display_path,
    format_cell,
    run_recorded,
    table_lines,
)
from basket_analytics.visualisation.benchmark_charts import graph_vs_sql_chart, heap_vs_sort_chart
from basket_analytics.visualisation.style import save_figure

BENCHMARK = "benchmark"
ALGORITHMS_DIR = "algorithms"
SQL_DIR = "sql"
GRAPH_BUILD_CSV = "benchmark_graph_build.csv"
TOP_K_CSV = "benchmark_top_k.csv"
GRAPH_VS_SQL_PNG = "benchmark_graph_vs_sql.png"
HEAP_VS_SORT_PNG = "benchmark_heap_vs_sort.png"
SUMMARY_MARKDOWN = "benchmark_summary.md"
LOOKUPS_CSV = "benchmark_lookups.csv"
PAIRS_CSV = "benchmark_pairs.csv"
FILE_ENCODING = "utf-8"
MS_PER_SECOND = 1_000

GRAPH_TITLE = "Graph construction"
TOP_K_TITLE = "Top-k: bounded heap against a full sort"
LOOKUPS_TITLE = "Lookups with and without indexes"
PAIRS_TITLE = "Item pairs: SQL self-join (Q08) against reading the baskets and building the graph"
SYNTHETIC_NOTE = (
    "Every experiment runs on synthetic baskets. At scale s there are s times as many baskets "
    "of each size as the real data has, so the basket sizes follow the real distribution, and "
    "each basket's items are drawn by the real item frequencies (the number of baskets holding "
    "each item). The baskets form s copies of the real (member, date) keys: the first copy "
    "keeps the real members, every further copy gives its baskets new member numbers, and all "
    "keep the real dates. A date range and an item are therefore in about s times as many "
    "baskets at scale s, while each member, the busiest included, has the same number at "
    "every scale. "
    "The generator assumes that items are independent of each other given the basket size, "
    "so popular items stay popular but the real associations between items are not "
    "reproduced, and the pair counts differ from those of the real data."
)
PLANS_NOTE = (
    "Each lookup runs once through its index and once without it: `NOT INDEXED` on `baskets`, "
    "and a unary `+` on `basket_items.item_id`, because `NOT INDEXED` has no effect on that "
    "WITHOUT ROWID table."
)


@dataclass(frozen=True)
class BenchmarkRun:
    """The measurements and every file ``benchmark`` wrote."""

    report: BenchmarkReport
    files: tuple[Path, ...]


@dataclass(frozen=True)
class _Table:
    """One table of the output: its title, column names and rows of values."""

    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]


def run_benchmark(config: AppConfig, stdout: TextIO) -> int:
    """Run every timing experiment with the configured settings, save and print the results."""
    repository = BasketRepository(DatabaseManager(config.paths.database))
    settings = config.benchmark
    params = {
        "database": config.paths.database.name,
        "seed": settings.seed,
        "repeats": settings.repeats,
        "top_k": settings.top_k,
        "scales": list(settings.scales),
        "candidate_counts": list(settings.candidate_counts),
    }
    run = run_recorded(
        config,
        BENCHMARK,
        params,
        lambda: benchmark_and_save(repository, config),
        lambda done: _agreement(done.report),
    )
    stdout.write(format_benchmark_report(run))
    return EXIT_SUCCESS


def benchmark_and_save(repository: BasketRepository, config: AppConfig) -> BenchmarkRun:
    """Run the experiments, then write the CSV files, the charts and the summary.

    Raises:
        StorageError: If no data have been imported yet or a database cannot be used.
        InvalidInputError: If a ``[benchmark]`` setting is impossible for the data.
        ExportError: If a file cannot be written.
    """
    service = BenchmarkService(repository, config.benchmark)
    service.require_data()
    algorithms = prepare_directory(config.paths.evidence_dir / ALGORITHMS_DIR)
    sql = prepare_directory(config.paths.evidence_dir / SQL_DIR)
    report = service.run()
    csv = CsvExporter()
    files = [
        *csv.export({"graph_build": _frame(report.graph_build)}, algorithms / GRAPH_BUILD_CSV),
        *csv.export({"top_k": _frame(report.top_k)}, algorithms / TOP_K_CSV),
        save_figure(graph_vs_sql_chart(report), algorithms / GRAPH_VS_SQL_PNG),
        save_figure(heap_vs_sort_chart(report), algorithms / HEAP_VS_SORT_PNG),
        _write_text(algorithms / SUMMARY_MARKDOWN, render_markdown(report)),
        *csv.export({"lookups": _lookup_frame(report)}, sql / LOOKUPS_CSV),
        *csv.export({"pairs": _pairs_frame(report)}, sql / PAIRS_CSV),
    ]
    return BenchmarkRun(report, tuple(files))


def format_benchmark_report(run: BenchmarkRun) -> str:
    """Render the settings, the four tables and the files as plain text."""
    sections = [
        [_settings_line(run.report.settings)],
        *([table.title, *table_lines(table.columns, table.rows)] for table in _tables(run.report)),
        [f"Wrote {len(run.files)} files:", *aligned([(display_path(p),) for p in run.files], LEFT)],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def render_markdown(report: BenchmarkReport) -> str:
    """The four tables, the findings and the query plans as a Markdown document."""
    sections = [
        "# Performance benchmark",
        f"Generated by `basket-analytics {BENCHMARK}`. {_settings_line(report.settings)} "
        "Times are in milliseconds.",
        f"## Synthetic data\n\n{SYNTHETIC_NOTE}",
        *(f"## {table.title}\n\n{_markdown_table(table)}" for table in _tables(report)),
        findings_markdown(report),
        *_sql_sections(report),
    ]
    return "\n\n".join(sections) + "\n"


def _settings_line(settings: BenchmarkSettings) -> str:
    scales = ", ".join(str(scale) for scale in settings.scales)
    counts = ", ".join(str(count) for count in settings.candidate_counts)
    runs = "1 run" if settings.repeats == 1 else f"{settings.repeats} runs"
    return (
        f"Synthetic data with {scales} times as many baskets as the real data, following its "
        f"basket sizes and item frequencies; top-k over n = {counts} candidates with "
        f"k = {settings.top_k}; best of {runs} (median for the lookups); seed {settings.seed}."
    )


def _tables(report: BenchmarkReport) -> list[_Table]:
    """The four tables of the output, times converted to milliseconds."""
    return [
        _graph_table(report.graph_build),
        _top_k_table(report.top_k),
        _lookups_table(report.scales),
        _pairs_table(report.scales),
    ]


def _graph_table(rows: Sequence[GraphBuildTiming]) -> _Table:
    columns = ("scale", "baskets", "weight_updates", "ms")
    values = tuple((r.scale, r.baskets, r.weight_updates, _ms(r.seconds)) for r in rows)
    return _Table(GRAPH_TITLE, columns, values)


def _top_k_table(rows: Sequence[TopKTiming]) -> _Table:
    columns = (
        "order",
        "candidates",
        "k",
        "heap_ms",
        "sort_ms",
        "heap_peak_bytes",
        "sort_peak_bytes",
    )
    values = tuple(
        (
            r.order,
            r.candidates,
            r.k,
            _ms(r.heap_seconds),
            _ms(r.sort_seconds),
            r.heap_peak_bytes,
            r.sort_peak_bytes,
        )
        for r in rows
    )
    return _Table(TOP_K_TITLE, columns, values)


def _lookups_table(scales: Sequence[ScaleResult]) -> _Table:
    columns = ("scale", "lookup", "parameter", "rows", "indexed_ms", "unindexed_ms", "speed_up")
    values = tuple(
        (
            row.scale,
            t.lookup,
            t.parameter,
            t.rows,
            _ms(t.indexed_seconds),
            _ms(t.unindexed_seconds),
            _speed_up(t),
        )
        for row in scales
        for t in row.lookups
    )
    return _Table(LOOKUPS_TITLE, columns, values)


def _pairs_table(scales: Sequence[ScaleResult]) -> _Table:
    columns = ("scale", "baskets", "basket_lines", "pairs", "sql_ms", "read_ms", "graph_ms")
    values = tuple(
        (
            r.scale,
            r.baskets,
            r.sql.basket_lines,
            r.sql.pairs,
            _ms(r.sql.seconds),
            _ms(r.read_seconds),
            _ms(r.graph.seconds),
            "yes" if r.agrees else "no",
        )
        for r in scales
    )
    return _Table(PAIRS_TITLE, (*columns, "agrees"), values)


def _sql_sections(report: BenchmarkReport) -> list[str]:
    """The SQL and plan of each lookup variant and of Q08 at the first scale."""
    if not report.scales:
        return []
    first = report.scales[0]
    pair_query = QueryLibrary().get(PAIR_QUERY)
    return [
        f"## SQL and query plans at scale {first.scale}\n\n{PLANS_NOTE}",
        *(_lookup_section(timing) for timing in first.lookups),
        f"### {PAIR_QUERY} {pair_query.title}, n = {report.settings.top_k}\n\n"
        f"{_code_block('sql', pair_query.sql)}\n\n{_plan_block(first.pair_plan)}",
    ]


def _lookup_section(timing: LookupTiming) -> str:
    """One lookup's statement and plan with its index, then without it."""
    sql = LOOKUP_STATEMENTS[timing.lookup]
    return (
        f"### {timing.lookup}: {timing.parameter}\n\n"
        f"With the index:\n\n{_code_block('sql', sql.indexed)}\n\n"
        f"{_plan_block(timing.indexed_plan)}\n\n"
        f"Without it:\n\n{_code_block('sql', sql.unindexed)}\n\n"
        f"{_plan_block(timing.unindexed_plan)}"
    )


def _frame(rows: Sequence[GraphBuildTiming] | Sequence[TopKTiming]) -> pd.DataFrame:
    """One row per result, one column per field, in field order."""
    return pd.DataFrame([asdict(row) for row in rows])


def _lookup_frame(report: BenchmarkReport) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "scale": row.scale,
                "lookup": timing.lookup,
                "parameter": timing.parameter,
                "rows": timing.rows,
                "indexed_seconds": timing.indexed_seconds,
                "unindexed_seconds": timing.unindexed_seconds,
                "speed_up": _speed_up(timing),
                "indexed_plan": timing.indexed_plan,
                "unindexed_plan": timing.unindexed_plan,
            }
            for row in report.scales
            for timing in row.lookups
        ]
    )


def _pairs_frame(report: BenchmarkReport) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "scale": row.scale,
                "baskets": row.baskets,
                "basket_lines": row.sql.basket_lines,
                "pairs": row.sql.pairs,
                "sql_seconds": row.sql.seconds,
                "read_seconds": row.read_seconds,
                "graph_seconds": row.graph.seconds,
                "agrees": row.agrees,
            }
            for row in report.scales
        ]
    )


def _agreement(report: BenchmarkReport) -> str:
    """Whether the graph and Q08 found the same pairs at every scale, for the activity log."""
    differing = [str(row.scale) for row in report.scales if not row.agrees]
    if differing:
        return f"the graph and Q08 differ at scales {', '.join(differing)}"
    return f"{len(report.scales)} scales; the graph and Q08 agree at every scale"


def _speed_up(timing: LookupTiming) -> float:
    """How many times faster the lookup is with its index; infinite if it took no time."""
    if timing.indexed_seconds <= 0:
        return math.inf
    return timing.unindexed_seconds / timing.indexed_seconds


def _ms(seconds: float) -> float:
    return seconds * MS_PER_SECOND


def _markdown_table(table: _Table) -> str:
    alignment = column_alignment(table.rows, len(table.columns))
    rule = "|" + "|".join("---:" if align == RIGHT else "---" for align in alignment) + "|"
    cells = [
        [format_cell(value, column) for value, column in zip(row, table.columns, strict=True)]
        for row in table.rows
    ]
    return "\n".join([_markdown_row(table.columns), rule, *(_markdown_row(row) for row in cells)])


def _markdown_row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _plan_block(plan: str) -> str:
    return _code_block("text", plan.replace("; ", "\n"))


def _code_block(language: str, text: str) -> str:
    return f"```{language}\n{text.strip()}\n```"


def _write_text(path: Path, text: str) -> Path:
    try:
        path.write_text(text, encoding=FILE_ENCODING)
    except OSError as error:
        raise ExportError(f"Cannot write {display_path(path)}: {error.strerror}") from error
    return path
