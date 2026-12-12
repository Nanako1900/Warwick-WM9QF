"""Activity log: when something was done, with what, and how it ended (EXT-3).

Each record is one line: timestamp, level, operation name, a parameter summary and the
result. A failure of the system additionally carries the full traceback on the following
lines; a refused request (an invalid value, a refused statement, no data yet) does not. Member
numbers in the dataset are pseudonymous, so the log contains no personal data; paths under
the working directory are written relative to it, and the other directories that would name
the user are shortened too (:mod:`basket_analytics.paths`).

:func:`read_recent_records` reads the newest records back for the dashboard's Activity log
page, leaving the tracebacks in the file.
"""

import logging
import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from basket_analytics.exceptions import (
    ConfigError,
    InvalidInputError,
    MissingColumnsError,
    NoDataError,
    QueryError,
    RecordConflictError,
    RecordNotFoundError,
)
from basket_analytics.paths import short_paths

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(message)s"
DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_BACKUP_COUNT = 3
MAX_PARAMS_LENGTH = 300
LOGGER_NAME = "basket_analytics.activity"
REFUSED_REQUESTS = (
    InvalidInputError,
    RecordNotFoundError,
    RecordConflictError,
    QueryError,
    NoDataError,
    MissingColumnsError,
)
"""Errors that refuse what the user asked for, or follow from a mistake of theirs: an invalid
value, a record that does not exist, a change that would break a uniqueness rule, a statement
the SQL page refuses, a command run before any data were loaded, or a file without the
required columns. The system worked as designed, so they are logged as warnings without a
traceback; every other failure is an error and keeps its traceback."""
_TRUNCATION_MARK = "..."
_NO_PARAMS = "-"
_LOG_ENCODING = "utf-8"
_RECORD_LINE = re.compile(
    r"(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) \| (?P<level>[A-Z]+) \| "
    r"operation=(?P<operation>.*?) \| params=(?P<params>.*?) \| "
    r"result=(?P<result>success|failure)(?: \| (?P<detail>.*))?"
)
"""One record line as :data:`LOG_FORMAT` and :func:`_format_record` write it.

The parameter summary is matched lazily up to the first `` | result=success`` or
`` | result=failure``, so a ``|`` inside a parameter value does not split the record.
"""


@dataclass(frozen=True)
class ActivityRecord:
    """One record of the activity log, without the traceback that follows a failure.

    Attributes:
        timestamp: Local time the record was written, as in the file.
        level: ``INFO`` for a success, ``WARNING`` for a refused request
            (:data:`REFUSED_REQUESTS`), ``ERROR`` for any other failure.
        operation: Name of the operation.
        params: The parameter summary, ``-`` if there were none.
        result: ``success`` or ``failure``.
        detail: Outcome summary or, for a failure, the exception type and message.
    """

    timestamp: str
    level: str
    operation: str
    params: str
    result: str
    detail: str


class _RelativePathFormatter(logging.Formatter):
    """Formats records as :data:`LOG_FORMAT`, with no absolute path of the user's directories.

    The whole text is shortened, the traceback of a failure included, because the exception
    messages and the frames in it name files by their absolute path: paths under the working
    directory become relative, and the environment, the Python installation and the home
    directory become placeholders (:func:`~basket_analytics.paths.short_paths`).
    """

    def format(self, record: logging.LogRecord) -> str:
        """Format ``record``, then shorten every path in it."""
        return short_paths(super().format(record))


class ActivityLogger:
    """Writes user operations and their outcomes to a size-rotated log file."""

    def __init__(
        self,
        log_file: Path,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backup_count: int = DEFAULT_BACKUP_COUNT,
    ) -> None:
        """Open (and if necessary create) the log file.

        Args:
            log_file: Where to write; missing parent directories are created.
            max_bytes: Size at which the file is rotated.
            backup_count: Number of rotated files to keep.

        Raises:
            ConfigError: If the file or its directory cannot be created.
        """
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
            )
        except OSError as error:
            raise ConfigError(f"Cannot open activity log {log_file}: {error.strerror}") from error
        handler.setFormatter(_RelativePathFormatter(LOG_FORMAT))
        # A private logger, deliberately not registered with logging.getLogger(): each
        # ActivityLogger owns exactly one handler, so constructing it again (for example on a
        # Streamlit rerun) can never stack duplicate handlers on a shared global logger.
        self._logger = logging.Logger(LOGGER_NAME, level=logging.INFO)
        self._logger.addHandler(handler)
        self._handler = handler

    def record_success(
        self, operation: str, params: Mapping[str, object] | None = None, detail: str = ""
    ) -> None:
        """Record an operation that completed normally.

        Args:
            operation: Short name of the operation, for example ``"ingest"``.
            params: The inputs that matter for reproducing the operation.
            detail: Optional summary of the outcome, for example a row count.
        """
        self._logger.info(_format_record(operation, params, "success", detail))

    def record_failure(
        self, operation: str, error: BaseException, params: Mapping[str, object] | None = None
    ) -> None:
        """Record an operation that failed; a failure of the system with its traceback.

        A refused request (:data:`REFUSED_REQUESTS`) is recorded as a warning without a
        traceback, any other failure as an error with one; both say ``result=failure``. The
        command line and the dashboard both record through here, so they use the same levels.

        Args:
            operation: Short name of the operation.
            error: The exception that ended it.
            params: The inputs that matter for reproducing the operation.
        """
        reason = f"{type(error).__name__}: {error}"
        record = _format_record(operation, params, "failure", reason)
        if isinstance(error, REFUSED_REQUESTS):
            self._logger.warning(record)
        else:
            self._logger.error(record, exc_info=error)

    def close(self) -> None:
        """Flush and close the log file."""
        self._logger.removeHandler(self._handler)
        self._handler.close()


def read_recent_records(log_file: Path, limit: int) -> list[ActivityRecord]:
    """Return the newest ``limit`` records of the current log file, newest first.

    Traceback lines and anything else that is not a record line are skipped, so the result can
    be shown to a user. Rotated files (``activity.log.1`` and so on) are not read.

    Args:
        log_file: The log file an :class:`ActivityLogger` writes.
        limit: Largest number of records to return, at least 1.

    Returns:
        The records, newest first; empty if the file does not exist yet.

    Raises:
        InvalidInputError: If ``limit`` is less than 1.
        ConfigError: If the file exists but cannot be read.
    """
    if limit < 1:
        raise InvalidInputError(f"limit must be at least 1, got {limit}")
    if not log_file.exists():
        return []
    newest: deque[ActivityRecord] = deque(maxlen=limit)
    try:
        with log_file.open(encoding=_LOG_ENCODING, errors="replace") as handle:
            for line in handle:
                match = _RECORD_LINE.fullmatch(line.rstrip("\n"))
                if match is not None:
                    newest.append(_record_from(match))
    except OSError as error:
        reason = error.strerror or str(error)
        raise ConfigError(f"Cannot read activity log {log_file}: {reason}") from error
    return list(reversed(newest))


def _record_from(match: re.Match[str]) -> ActivityRecord:
    return ActivityRecord(
        timestamp=match["timestamp"],
        level=match["level"],
        operation=match["operation"],
        params=match["params"],
        result=match["result"],
        detail=match["detail"] or "",
    )


def _format_record(
    operation: str, params: Mapping[str, object] | None, result: str, detail: str
) -> str:
    fields = [
        f"operation={_single_line(operation)}",
        f"params={_summarise(params)}",
        f"result={result}",
    ]
    if detail:
        fields.append(_single_line(detail))
    return " | ".join(fields)


def _summarise(params: Mapping[str, object] | None) -> str:
    if not params:
        return _NO_PARAMS
    summary = ", ".join(f"{key}={value!r}" for key, value in params.items())
    if len(summary) <= MAX_PARAMS_LENGTH:
        return summary
    return summary[: MAX_PARAMS_LENGTH - len(_TRUNCATION_MARK)] + _TRUNCATION_MARK


def _single_line(text: str) -> str:
    """Escape line breaks so one record cannot masquerade as several (log injection)."""
    return text.replace("\r", "\\r").replace("\n", "\\n")
