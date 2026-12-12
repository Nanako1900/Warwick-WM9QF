"""Restricted execution of SQL typed by the user on the SQL page (FR-6.3).

:class:`SqlConsole` runs one statement at a time on a connection from
:meth:`DatabaseManager.open_restricted`: new, read-only, with an authorizer that allows only
reading, no attached databases, a size limit for each value and a time limit. The console
adds the last safeguard, the cap on the number of rows: it fetches one row more than the cap
to find out whether there were more, and says so in the result.

Only one statement is accepted: the ``sqlite3`` driver refuses text with a second statement
before running anything. The page also offers the queries of the
:class:`~basket_analytics.storage.queries.QueryLibrary` as examples; they run on the same
restricted connection.

Every failure of the statement itself, whether rejected by the authorizer, stopped by the
time or size limit, a syntax or binding error or a second statement, is raised as
:class:`QueryError` with the driver's or SQLite's own message in it. A failure of the database
itself (locked by another program, unreadable, full) is raised as :class:`StorageError`. No
``sqlite3`` exception leaves this module.
"""

import math
import sqlite3
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager

from basket_analytics.exceptions import InvalidInputError, QueryError, StorageError
from basket_analytics.models import ConsoleResult, SqlValue
from basket_analytics.storage.database import (
    MAX_VALUE_BYTES,
    DatabaseManager,
    failure_message,
    is_database_failure,
)
from basket_analytics.storage.queries import QueryLibrary

Parameters = Mapping[str, SqlValue] | Sequence[SqlValue]
"""Values for the placeholders: a mapping for ``:name`` placeholders, a sequence for ``?``."""

_EXPLAIN_QUERY_PLAN = "EXPLAIN QUERY PLAN "
_NO_PARAMETERS: tuple[SqlValue, ...] = ()


@contextmanager
def _translate_query_errors(timeout_secs: float) -> Generator[None, None, None]:
    """Re-raise what the driver raises for a statement as :class:`QueryError`.

    A failure of the database itself, such as a lock held by another program, is not the
    statement's fault and becomes a :class:`StorageError` instead. Domain exceptions, such as
    the one for a database that does not exist yet, pass through unchanged.
    """
    try:
        yield
    except sqlite3.Error as error:
        if is_database_failure(error):
            raise StorageError(failure_message("Running the query", error)) from error
        raise QueryError(_describe(error, timeout_secs)) from error
    except (OverflowError, UnicodeEncodeError) as error:
        # Raised by the driver before SQLite sees anything: an integer parameter too large for
        # SQLite, or text that cannot be encoded as UTF-8 (a lone surrogate).
        raise QueryError(f"The query could not be run: {error}") from error


def _describe(error: sqlite3.Error, timeout_secs: float) -> str:
    """Explain an error in the user's terms, keeping the original message."""
    code = getattr(error, "sqlite_errorcode", None)  # absent on errors raised by the driver
    if code == sqlite3.SQLITE_AUTH:
        return (
            "The statement was rejected: only queries that read data are allowed "
            f"(SQLite: {error})."
        )
    if code == sqlite3.SQLITE_TOOBIG:
        return (
            f"The query needs a value larger than the limit of {MAX_VALUE_BYTES:,} bytes "
            f"(SQLite: {error})."
        )
    if code == sqlite3.SQLITE_INTERRUPT:
        return (
            f"The query was stopped after the time limit of {timeout_secs:g} seconds "
            f"(SQLite: {error})."
        )
    return f"The query failed: {error}"


class SqlConsole:
    """Runs user-written and named queries on a restricted connection, with a cap on the rows."""

    def __init__(self, database: DatabaseManager, *, row_limit: int, timeout_secs: float) -> None:
        """Create a console; no connection is opened until a statement runs.

        Args:
            database: Supplies a new restricted connection for every statement.
            row_limit: Maximum number of rows returned (``ui.sql_row_limit`` in the
                configuration).
            timeout_secs: Time limit per statement in seconds (``ui.sql_timeout_secs``).

        Raises:
            InvalidInputError: If a limit is not positive, or the time limit is not a finite
                number (with ``nan`` the deadline would never be reached).
        """
        if row_limit < 1:
            raise InvalidInputError(f"row_limit must be at least 1, got {row_limit}")
        if not math.isfinite(timeout_secs) or timeout_secs <= 0:
            raise InvalidInputError(
                f"timeout_secs must be a finite number greater than 0, got {timeout_secs}"
            )
        self._database = database
        self._row_limit = row_limit
        self._timeout_secs = timeout_secs
        self._queries = QueryLibrary()

    def execute(self, sql: str, params: Parameters | None = None) -> ConsoleResult:
        """Run one statement that reads data and return at most ``row_limit`` of its rows.

        Args:
            sql: Exactly one statement; a trailing semicolon and comments are allowed.
            params: Values for its placeholders, if it has any.

        Returns:
            The column names and rows, with ``truncated`` set if there were more rows.

        Raises:
            QueryError: If the text holds no statement or more than one, if the statement does
                anything but read, runs past the time limit, needs a value larger than
                ``MAX_VALUE_BYTES``, or fails in SQLite. The message
                contains SQLite's (or the driver's) original text.
            StorageError: If the database does not exist yet or cannot be opened.
        """
        return self._run(sql, params)

    def run_named(
        self, query_id: str, params: Mapping[str, SqlValue] | None = None
    ) -> ConsoleResult:
        """Run a query of the :class:`QueryLibrary` on the restricted connection.

        Args:
            query_id: ``"Q01"`` to ``"Q14"``.
            params: A value for every parameter the query declares, and nothing else.

        Raises:
            InvalidInputError: If the query does not exist or the parameters do not match its
                declaration (checked before anything runs, as in ``BasketReader.run_named``).
            QueryError: As for :meth:`execute`, for example when the time limit is reached.
            StorageError: If the database does not exist yet or cannot be opened.
        """
        query = self._queries.get(query_id)
        return self._run(query.sql, query.bind(params))

    def explain(self, sql: str, params: Parameters | None = None) -> ConsoleResult:
        """Return SQLite's ``EXPLAIN QUERY PLAN`` for one statement, without running it.

        The statement is compiled on the restricted connection, so a statement that
        :meth:`execute` would refuse is refused here too. The rows have the columns ``id``,
        ``parent``, ``notused`` and ``detail``; ``parent`` links each step to the one it
        belongs to.

        Raises:
            QueryError: As for :meth:`execute`.
            StorageError: If the database does not exist yet or cannot be opened.
        """
        return self._run(_EXPLAIN_QUERY_PLAN + sql, params)

    def _run(self, sql: str, params: Parameters | None) -> ConsoleResult:
        with (
            _translate_query_errors(self._timeout_secs),
            self._database.open_restricted(self._timeout_secs) as connection,
        ):
            cursor = connection.execute(sql, _NO_PARAMETERS if params is None else params)
            if cursor.description is None:
                raise QueryError("The SQL text contains no statement to run.")
            rows = cursor.fetchmany(self._row_limit + 1)
            columns = tuple(str(description[0]) for description in cursor.description)
        return ConsoleResult(
            columns=columns,
            rows=tuple(tuple(row) for row in rows[: self._row_limit]),
            truncated=len(rows) > self._row_limit,
            row_limit=self._row_limit,
        )
