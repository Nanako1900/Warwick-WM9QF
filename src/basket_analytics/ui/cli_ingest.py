"""The ``ingest`` subcommand: load, clean and store the dataset, then print the report.

The headline of the report includes the time the pipeline took (NFR-2), and the activity log
record repeats it.
"""

from typing import TextIO

from basket_analytics.config import AppConfig
from basket_analytics.ingestion.cleaner import (
    INVALID_DATE,
    INVALID_ITEM,
    INVALID_MEMBER,
    MISSING_VALUE,
)
from basket_analytics.models import CleaningReport
from basket_analytics.pipeline import IngestionPipeline, IngestionResult
from basket_analytics.ui.cli_common import (
    EXIT_SUCCESS,
    LEFT,
    RIGHT,
    aligned,
    display_path,
    run_recorded,
    seconds_text,
)

INGEST = "ingest"


def run_ingest(config: AppConfig, stdout: TextIO) -> int:
    """Rebuild the database from the configured CSV and print the cleaning report."""
    source = config.paths.raw_csv
    params = {"source": source.name, "database": config.paths.database.name}
    result = run_recorded(
        config,
        INGEST,
        params,
        lambda: IngestionPipeline.from_config(config).run(source),
        _describe,
    )
    stdout.write(format_ingest_report(result))
    return EXIT_SUCCESS


def format_ingest_report(result: IngestionResult) -> str:
    """Render the outcome of an ingest as aligned plain-text tables."""
    report = result.report
    info = result.import_run.info
    sections = [
        [
            f"Ingested {info.source_file} (MD5 {info.source_md5})",
            f"{report.raw_rows:,} raw rows -> {report.basket_lines:,} basket lines "
            f"({report.merged_duplicates:,} duplicate rows merged, "
            f"{report.rejected_rows:,} rejected)",
            f"Loaded, cleaned and stored in {seconds_text(result.elapsed_seconds)}",
        ],
        ["Cleaning report", *aligned(_summary_rows(report), LEFT + RIGHT)],
        ["Rows per step", *aligned(_step_rows(report), LEFT + RIGHT * 3)],
        ["Quantity distribution", *aligned(_quantity_rows(report), LEFT + RIGHT)],
        [
            f"Normalised item names ({report.normalised_name_count})",
            *aligned(_name_rows(report), LEFT * 3),
        ],
        [
            "Database tables",
            *aligned([(t, f"{n:,}") for t, n in result.table_counts.items()], LEFT + RIGHT),
        ],
        ["Outputs", *aligned(_output_rows(result), LEFT * 2)],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def _describe(result: IngestionResult) -> str:
    report = result.report
    return (
        f"{report.raw_rows} raw rows -> {report.basket_lines} basket lines, "
        f"{report.rejected_rows} rejected, in {seconds_text(result.elapsed_seconds)}"
    )


def _summary_rows(report: CleaningReport) -> list[tuple[str, ...]]:
    return [
        ("Raw rows", f"{report.raw_rows:,}"),
        (f"Rejected: {MISSING_VALUE}", f"{report.missing_values:,}"),
        (f"Rejected: {INVALID_MEMBER}", f"{report.invalid_members:,}"),
        (f"Rejected: {INVALID_DATE}", f"{report.invalid_dates:,}"),
        (f"Rejected: {INVALID_ITEM}", f"{report.invalid_items:,}"),
        ("Duplicate groups", f"{report.duplicate_groups:,}"),
        ("Merged duplicate rows", f"{report.merged_duplicates:,}"),
        ("Basket lines", f"{report.basket_lines:,}"),
        ("Units (sum of quantity)", f"{report.units:,}"),
    ]


def _step_rows(report: CleaningReport) -> list[tuple[str, ...]]:
    return [
        (step.step, f"{step.rows_before:,}", "->", f"{step.rows_after:,}") for step in report.steps
    ]


def _quantity_rows(report: CleaningReport) -> list[tuple[str, ...]]:
    return [(f"quantity {q}", f"{lines:,}") for q, lines in report.quantity_distribution]


def _name_rows(report: CleaningReport) -> list[tuple[str, ...]]:
    return [(repr(original), "->", repr(new)) for original, new in report.normalised_names]


def _output_rows(result: IngestionResult) -> list[tuple[str, ...]]:
    return [
        ("Database", display_path(result.database)),
        ("Cleaned lines", display_path(result.cleaned_csv)),
        ("Rejected rows", display_path(result.rejects_csv)),
    ]
