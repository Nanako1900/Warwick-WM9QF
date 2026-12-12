"""Domain exception hierarchy.

Every error the system raises on purpose derives from :class:`BasketSystemError`, so the
presentation layer can catch that one type, show a readable message and log the traceback.
Lower layers translate library exceptions (``OSError``, ``sqlite3.Error``, pandas parser
errors) into these types at their boundary.
"""

from collections.abc import Sequence


class BasketSystemError(Exception):
    """Base class for all errors raised deliberately by the basket analytics system."""


class ConfigError(BasketSystemError):
    """The configuration file is missing, malformed or lacks a required setting."""


class DataLoadError(BasketSystemError):
    """The source data file cannot be read or parsed."""


class MissingColumnsError(DataLoadError):
    """The source data lacks one or more required columns."""

    def __init__(self, missing: Sequence[str], source: str = "", hint: str = "") -> None:
        """Create the error.

        Args:
            missing: Names of the required columns that were not found.
            source: Optional description of where the data came from, such as a file path.
            hint: Optional sentence on what to do, added after the names.
        """
        self.missing: tuple[str, ...] = tuple(missing)
        location = f" in {source}" if source else ""
        names = ", ".join(repr(name) for name in self.missing)
        advice = f". {hint}" if hint else ""
        super().__init__(f"Missing required column(s){location}: {names}{advice}")


class InvalidInputError(BasketSystemError):
    """A value supplied by the user is not valid."""


class RecordNotFoundError(BasketSystemError):
    """The requested record does not exist."""


class RecordConflictError(BasketSystemError):
    """A write would violate a uniqueness or foreign-key constraint."""


class StorageError(BasketSystemError):
    """The database could not be opened, read or written (for example it is locked or corrupt).

    A type of its own because none of the others fits an I/O-level database failure, and
    reporting one as a conflict or a query error would mislead the user.
    """


class NoDataError(StorageError):
    """There is nothing to work on yet: no database file, or no basket in it.

    A mistake in the order of the user's steps (load the dataset first), not a failure of the
    system, unlike the other storage errors.
    """


class QueryError(BasketSystemError):
    """A SQL statement typed by the user was rejected, timed out or failed to execute.

    A failure of the database itself while the statement ran, such as a lock held by another
    program, is a :class:`StorageError` instead.
    """


class ExportError(BasketSystemError):
    """Results could not be written to the requested destination."""
