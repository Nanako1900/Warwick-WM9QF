"""Command-line interface (docs/02 §5.3, FR-6.11).

The subcommands reproduce results and generate evidence without opening the dashboard.
Milestone M1 provides ``ingest``. Domain errors are reported as one line on standard error
with a non-zero exit status; their full traceback goes to the activity log instead.
"""

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import TextIO

from basket_analytics.activity_log import ActivityLogger
from basket_analytics.config import CONFIG_ENV_VAR, AppConfig
from basket_analytics.exceptions import BasketSystemError
from basket_analytics.ingestion.cleaner import INVALID_DATE, INVALID_MEMBER, MISSING_VALUE
from basket_analytics.models import CleaningReport
from basket_analytics.pipeline import IngestionPipeline, IngestionResult

PROGRAM_NAME = "basket-analytics"
EXIT_SUCCESS = 0
EXIT_FAILURE = 1
INGEST = "ingest"

_INDENT = "  "
_COLUMN_GAP = "  "
_LEFT = "<"
_RIGHT = ">"

Command = Callable[[AppConfig], int]


class CommandLineInterface:
    """Parses command-line arguments, runs the requested command and reports the outcome."""

    def __init__(self, stdout: TextIO | None = None, stderr: TextIO | None = None) -> None:
        """Create the interface.

        Args:
            stdout: Stream for normal output; the current ``sys.stdout`` if omitted.
            stderr: Stream for error messages; the current ``sys.stderr`` if omitted.
        """
        self._stdout = stdout if stdout is not None else sys.stdout
        self._stderr = stderr if stderr is not None else sys.stderr
        self._parser = _build_parser()
        self._commands: Mapping[str, Command] = {INGEST: self._ingest}

    def run(self, argv: Sequence[str] | None = None) -> int:
        """Run one command.

        Args:
            argv: Arguments without the program name; ``sys.argv[1:]`` if omitted.

        Returns:
            The process exit status: 0 on success, 1 if the command failed, 2 for bad usage.
        """
        try:
            arguments = self._parser.parse_args(argv)
        except SystemExit as request:  # argparse exits after printing usage or help
            return _exit_status(request.code)
        config_path: Path | None = arguments.config
        command: str = arguments.command
        try:
            return self._commands[command](AppConfig.load(config_path))
        except BasketSystemError as error:
            self._stderr.write(f"Error: {' '.join(str(error).split())}\n")
            return EXIT_FAILURE

    def _ingest(self, config: AppConfig) -> int:
        source = config.paths.raw_csv
        params = {"source": source.name, "database": config.paths.database.name}
        with closing(ActivityLogger(config.paths.log_file)) as activity:
            try:
                result = IngestionPipeline.from_config(config).run(source)
            except BasketSystemError as error:
                activity.record_failure(INGEST, error, params)
                raise
            report = result.report
            activity.record_success(
                INGEST,
                params,
                f"{report.raw_rows} raw rows -> {report.basket_lines} basket lines, "
                f"{report.rejected_rows} rejected",
            )
        self._stdout.write(format_ingest_report(result))
        return EXIT_SUCCESS


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``basket-analytics`` and ``python -m basket_analytics``."""
    return CommandLineInterface().run(argv)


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
        ],
        ["Cleaning report", *_aligned(_summary_rows(report), _LEFT + _RIGHT)],
        ["Rows per step", *_aligned(_step_rows(report), _LEFT + _RIGHT * 3)],
        ["Quantity distribution", *_aligned(_quantity_rows(report), _LEFT + _RIGHT)],
        [
            f"Normalised item names ({report.normalised_name_count})",
            *_aligned(_name_rows(report), _LEFT * 3),
        ],
        [
            "Database tables",
            *_aligned([(t, f"{n:,}") for t, n in result.table_counts.items()], _LEFT + _RIGHT),
        ],
        ["Outputs", *_aligned(_output_rows(result), _LEFT * 2)],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM_NAME,
        description="Supermarket basket data management and AI-ready analytics.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help=f"configuration file (default: ${CONFIG_ENV_VAR}, then ./config.toml)",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser(INGEST, help="load, clean and store the dataset; print the report")
    return parser


def _exit_status(code: str | int | None) -> int:
    if code is None:
        return EXIT_SUCCESS
    if isinstance(code, int):
        return code
    return EXIT_FAILURE


def _summary_rows(report: CleaningReport) -> list[tuple[str, ...]]:
    return [
        ("Raw rows", f"{report.raw_rows:,}"),
        (f"Rejected: {MISSING_VALUE}", f"{report.missing_values:,}"),
        (f"Rejected: {INVALID_MEMBER}", f"{report.invalid_members:,}"),
        (f"Rejected: {INVALID_DATE}", f"{report.invalid_dates:,}"),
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
        ("Database", _display_path(result.database)),
        ("Cleaned lines", _display_path(result.cleaned_csv)),
        ("Rejected rows", _display_path(result.rejects_csv)),
    ]


def _display_path(path: Path) -> str:
    """Show paths under the working directory relative to it, to keep home paths out."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def _aligned(rows: Sequence[tuple[str, ...]], alignment: str) -> list[str]:
    """Format rows as indented columns; ``alignment`` holds one ``<`` or ``>`` per column."""
    widths = [max((len(row[index]) for row in rows), default=0) for index in range(len(alignment))]
    return [
        _INDENT
        + _COLUMN_GAP.join(
            f"{cell:{align}{width}}"
            for cell, align, width in zip(row, alignment, widths, strict=True)
        ).rstrip()
        for row in rows
    ]
