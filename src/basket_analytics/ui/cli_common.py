"""Helpers shared by the command-line subcommands: exit codes, activity records and tables."""

import numbers
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import TypeVar

from basket_analytics.activity_log import ActivityLogger
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import BasketSystemError
from basket_analytics.paths import relative_paths

EXIT_SUCCESS = 0
EXIT_FAILURE = 1
DECIMAL_PLACES = 4
"""Digits after the point for fractional values such as confidence and lift."""
SECONDS_DECIMALS = 2
"""Digits after the point of a duration in seconds, such as the time an ingest took."""
NULL_TEXT = "NULL"
"""How a dashboard table shows a missing value (Streamlit would show "None")."""
MISSING_TEXT = "-"
"""How the command line's tables and the evidence files show a missing value."""
IDENTIFIER_SUFFIX = "_id"
"""Columns ending like this hold identifiers, shown without thousands separators."""
LEFT = "<"
RIGHT = ">"

_INDENT = "  "
_COLUMN_GAP = "  "

_Result = TypeVar("_Result")


def run_recorded(
    config: AppConfig,
    operation: str,
    params: Mapping[str, object],
    action: Callable[[], _Result],
    describe: Callable[[_Result], str],
) -> _Result:
    """Run ``action`` and record its outcome in the activity log (EXT-3).

    Args:
        config: Supplies the location of the log file.
        operation: The subcommand's name, recorded as the operation.
        params: The inputs worth recording.
        action: The work; domain errors it raises are recorded with their traceback and
            raised again.
        describe: Summarises the result for the success record.

    Returns:
        Whatever ``action`` returned.
    """
    with closing(ActivityLogger(config.paths.log_file)) as activity:
        try:
            result = action()
        except BasketSystemError as error:
            activity.record_failure(operation, error, params)
            raise
        activity.record_success(operation, params, describe(result))
    return result


def message_of(error: BasketSystemError) -> str:
    """The error's message on one line, files named relative to the working directory.

    The command line prints it after ``Error:`` and the dashboard shows it in an error box,
    so both say the same. The layers below name files by absolute path; see
    :mod:`basket_analytics.paths`.
    """
    return relative_paths(" ".join(str(error).split()))


def seconds_text(seconds: float) -> str:
    """A duration as the command line prints it and the dashboard shows it: ``0.21 seconds``."""
    return f"{seconds:.{SECONDS_DECIMALS}f} seconds"


def display_path(path: Path) -> str:
    """Show paths under the working directory relative to it, to keep home paths out."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def aligned(rows: Sequence[tuple[str, ...]], alignment: str) -> list[str]:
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


def format_cell(value: object, column: str) -> str:
    """Render one value of the column ``column`` for a table.

    Whole numbers get thousands separators unless the column holds identifiers, fractions get
    :data:`DECIMAL_PLACES` digits, and a missing value (SQL ``NULL``) is
    :data:`MISSING_TEXT`.
    """
    if value is None:
        return MISSING_TEXT
    if isinstance(value, numbers.Integral):
        number = int(value)
        return str(number) if column.endswith(IDENTIFIER_SUFFIX) else f"{number:,}"
    if isinstance(value, numbers.Real):
        return f"{float(value):.{DECIMAL_PLACES}f}"
    return str(value)


def column_alignment(rows: Sequence[Sequence[object]], column_count: int) -> str:
    """``>`` for columns whose values are all numbers or missing, ``<`` for the others."""
    return "".join(
        RIGHT
        if all(row[index] is None or isinstance(row[index], numbers.Real) for row in rows)
        else LEFT
        for index in range(column_count)
    )


def table_lines(columns: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    """An aligned plain-text table with a header line; numbers are right-aligned."""
    values = [tuple(row) for row in rows]
    cells = [
        tuple(format_cell(value, column) for value, column in zip(row, columns, strict=True))
        for row in values
    ]
    alignment = column_alignment(values, len(columns))
    return aligned([tuple(columns), *cells], alignment)
