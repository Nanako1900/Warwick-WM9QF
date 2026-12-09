"""Activity log: when something was done, with what, and how it ended (EXT-3).

Each record is one line: timestamp, level, operation name, a parameter summary and the
result. Failures additionally carry the full traceback on the following lines. Member
numbers in the dataset are pseudonymous, so the log contains no personal data.
"""

import logging
from collections.abc import Mapping
from logging.handlers import RotatingFileHandler
from pathlib import Path

from basket_analytics.exceptions import ConfigError

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(message)s"
DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_BACKUP_COUNT = 3
MAX_PARAMS_LENGTH = 300
LOGGER_NAME = "basket_analytics.activity"
_TRUNCATION_MARK = "..."
_NO_PARAMS = "-"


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
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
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
        """Record an operation that failed, including the exception's traceback.

        Args:
            operation: Short name of the operation.
            error: The exception that ended it.
            params: The inputs that matter for reproducing the operation.
        """
        reason = f"{type(error).__name__}: {error}"
        self._logger.error(_format_record(operation, params, "failure", reason), exc_info=error)

    def close(self) -> None:
        """Flush and close the log file."""
        self._logger.removeHandler(self._handler)
        self._handler.close()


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
