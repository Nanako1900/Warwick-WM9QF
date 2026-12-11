"""Command-line interface (FR-6.11).

The subcommands reproduce results and generate evidence without opening the dashboard. Each
one is a handler function in its own ``ui/cli_*.py`` module, registered in
:data:`SUBCOMMANDS`: adding a subcommand means writing its handler and adding one entry here.
Domain errors are reported as one line on standard error with a non-zero exit status; their
full traceback goes to the activity log instead.
"""

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from basket_analytics.config import CONFIG_ENV_VAR, AppConfig
from basket_analytics.exceptions import BasketSystemError
from basket_analytics.ui.cli_benchmark import BENCHMARK, run_benchmark
from basket_analytics.ui.cli_charts import CHARTS, run_charts
from basket_analytics.ui.cli_common import EXIT_FAILURE, EXIT_SUCCESS, message_of
from basket_analytics.ui.cli_dashboard import DASHBOARD, run_dashboard
from basket_analytics.ui.cli_ingest import INGEST, run_ingest
from basket_analytics.ui.cli_queries import QUERIES, run_queries
from basket_analytics.ui.cli_summary import SUMMARY, run_summary
from basket_analytics.ui.cli_validate import VALIDATE, run_validate

PROGRAM_NAME = "basket-analytics"

Handler = Callable[[AppConfig, TextIO], int]
"""Runs one subcommand with the loaded configuration, writing its normal output to the stream.

Returns the exit status. Domain errors are raised, not printed: the interface reports them.
"""


@dataclass(frozen=True)
class Subcommand:
    """One entry of the command line: its name, its help text and the function that runs it."""

    name: str
    description: str
    handler: Handler


SUBCOMMANDS = (
    Subcommand(INGEST, "load, clean and store the dataset; print the report", run_ingest),
    Subcommand(SUMMARY, "print the overview figures and the item and member rankings", run_summary),
    Subcommand(
        QUERIES,
        "run the named queries and three query plans; save them under <evidence_dir>/sql/",
        run_queries,
    ),
    Subcommand(
        VALIDATE,
        "test the associations against shuffled data; save the result under "
        "<evidence_dir>/algorithms/ (run it before charts)",
        run_validate,
    ),
    Subcommand(
        CHARTS,
        "save charts CH-1 to CH-7 as PNG files under <evidence_dir>/charts/; CH-7 needs a "
        "validate result for this database",
        run_charts,
    ),
    Subcommand(
        BENCHMARK,
        "time the graph, the heap and the SQL lookups and pair query at several data sizes; "
        "save the results under <evidence_dir>/algorithms/ and <evidence_dir>/sql/",
        run_benchmark,
    ),
    Subcommand(DASHBOARD, "start the Streamlit dashboard", run_dashboard),
)
"""Every subcommand, in the order ``--help`` lists them."""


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
        self._parser = _build_parser(SUBCOMMANDS)
        self._handlers: Mapping[str, Handler] = {
            subcommand.name: subcommand.handler for subcommand in SUBCOMMANDS
        }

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
            return self._handlers[command](AppConfig.load(config_path), self._stdout)
        except BasketSystemError as error:
            self._stderr.write(f"Error: {message_of(error)}\n")
            return EXIT_FAILURE


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``basket-analytics`` and ``python -m basket_analytics``."""
    return CommandLineInterface().run(argv)


def _build_parser(subcommands: Sequence[Subcommand]) -> argparse.ArgumentParser:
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
    for subcommand in subcommands:
        commands.add_parser(subcommand.name, help=subcommand.description)
    return parser


def _exit_status(code: str | int | None) -> int:
    if code is None:
        return EXIT_SUCCESS
    if isinstance(code, int):
        return code
    return EXIT_FAILURE
