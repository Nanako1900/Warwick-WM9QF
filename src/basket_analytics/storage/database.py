"""SQLite connection management.

The manager never holds a long-lived connection: every operation opens a new one and closes
it afterwards, because Streamlit may rerun scripts on different threads and an ``sqlite3``
connection belongs to the thread that created it.

Connections are opened with ``isolation_level=None`` so that transactions are controlled
explicitly with ``BEGIN IMMEDIATE`` / ``COMMIT`` / ``ROLLBACK``. In any other mode the driver
may have a transaction open already, and ``PRAGMA foreign_keys = ON`` is silently ignored
inside a transaction; the setting is therefore read back on every connection.

Only :meth:`DatabaseManager.create_schema` and the import's :meth:`DatabaseManager.replacing`
create the database file. Every other connection is opened with the URI option ``mode=rw``, so
reading or writing before any data has been imported reports that clearly instead of leaving an
empty file behind.

:meth:`DatabaseManager.open_restricted` provides the connection for SQL the user types on the
SQL page. ``mode=ro`` alone is not enough there: it binds only the main database, and a
database attached with ``ATTACH`` is writable even if it is the same file. The restricted
connection therefore has five layers: it is new for every statement and
read-only; an authorizer allows only what reading needs; no database may be attached; no
string or BLOB may exceed a size limit; and a progress handler stops statements that run past
a time limit.
"""

import sqlite3
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from importlib import resources
from pathlib import Path

from basket_analytics.exceptions import (
    ConfigError,
    InvalidInputError,
    NoDataError,
    RecordConflictError,
    StorageError,
)
from basket_analytics.storage.schema_upgrade import refused_line, schema_script

Connector = Callable[..., sqlite3.Connection]
"""Signature of :func:`sqlite3.connect`; replaceable so tests can simulate faulty drivers."""

SCHEMA_PACKAGE = "basket_analytics.storage"
SCHEMA_RESOURCE = "schema.sql"

_ENABLE_FOREIGN_KEYS = "PRAGMA foreign_keys = ON"
_READ_FOREIGN_KEYS = "PRAGMA foreign_keys"
_FOREIGN_KEYS_ON = (1,)
_BEGIN = "BEGIN IMMEDIATE"
_COMMIT = "COMMIT"
_ROLLBACK = "ROLLBACK"
_INSERT_INSTANCE_ID = "INSERT OR IGNORE INTO meta (key, value) VALUES ('instance_id', ?)"
_EXISTING_FILE_MODE = "?mode=rw"
"""URI query that opens an existing database for reading and writing but never creates one."""
_READ_ONLY_FILE_MODE = "?mode=ro"
"""URI query that opens an existing database for reading only."""

RESTRICTED_ACTIONS = frozenset(
    {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
)
"""Authorizer actions the restricted connection allows; every other is denied."""

DENIED_FUNCTIONS = frozenset({"load_extension", "fts3_tokenizer", "readfile", "writefile", "edit"})
"""Functions refused although ``SQLITE_FUNCTION`` is allowed, because they reach beyond the data.

``load_extension`` loads native code (the driver disables it by default; this does not rely on
that). ``fts3_tokenizer`` registers a tokenizer by memory address. ``readfile``, ``writefile``
and ``edit`` are file and editor functions of the ``sqlite3`` shell, refused in case a build
ever registers them. Every other function stays available: the requirement is that built-in
functions keep working, and the set of built-ins differs between SQLite versions and builds.
"""

MAX_ATTACHED_DATABASES = 0
"""``SQLITE_LIMIT_ATTACHED`` of the restricted connection: a second barrier against ``ATTACH``."""

MAX_VALUE_BYTES = 1_000_000
"""``SQLITE_LIMIT_LENGTH`` of the restricted connection: the largest string or BLOB, in bytes.

Measured on the real data (2026-12-09): the largest value any named query returns is 25 bytes
(the item name ``packaged fruit/vegetables``), the largest stored value 350 bytes (a statement
in ``sqlite_master``), and even ``group_concat`` over all 38,006 basket lines gives 435,270
bytes. SQLite's default is 1,000,000,000. One huge value, such as ``zeroblob(1000000000)``, is
a single step for the time limit and would be allocated in full; above this limit SQLite fails
with "string or blob too big" instead. ``printf`` stops at the limit too, but what it reports
depends on the SQLite version: 3.50.4 returns NULL, 3.53.4 fails like the other functions.
"""

LOCKED_ADVICE = "Close any other program that is using the database file, then try again."
"""Added to the message of an error caused by another connection's lock."""

LOCK_CODES = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED})
DATABASE_FAILURE_CODES = LOCK_CODES | {
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_CORRUPT,
    sqlite3.SQLITE_NOTADB,
    sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_NOMEM,
    sqlite3.SQLITE_CANTOPEN,
}
"""Primary result codes that mean the database itself failed, whatever the statement was."""

_PRIMARY_CODE_MASK = 0xFF
"""An extended result code holds its primary code in the low byte."""

PROGRESS_CHECK_INSTRUCTIONS = 1_000
"""Virtual-machine instructions between two checks of the time limit (microseconds of work)."""


@contextmanager
def translate_errors(
    action: str, conflict: type[StorageError | RecordConflictError] = RecordConflictError
) -> Generator[None, None, None]:
    """Re-raise ``sqlite3`` exceptions from the enclosed block as domain exceptions.

    Constraint violations become ``conflict``; every other database error becomes
    :class:`StorageError`. An integer too large for SQLite cannot even be bound and makes
    ``sqlite3`` raise :class:`OverflowError`, which becomes :class:`InvalidInputError`. Other
    exceptions pass through unchanged.

    Args:
        action: What was being attempted, used as the start of the error message.
        conflict: :class:`RecordConflictError` where a user's request can break a constraint,
            :class:`StorageError` where only a fault of the program can.
    """
    try:
        yield
    except sqlite3.IntegrityError as error:
        raise conflict(f"{action} violates a database constraint: {error}") from error
    except sqlite3.Error as error:
        raise StorageError(failure_message(action, error)) from error
    except OverflowError as error:
        raise InvalidInputError(f"{action} failed: a number is too large: {error}") from error


def is_database_failure(error: sqlite3.Error) -> bool:
    """Whether ``error`` is a failure of the database itself (:data:`DATABASE_FAILURE_CODES`)."""
    code = getattr(error, "sqlite_errorcode", None)  # absent on errors raised by the driver
    return code is not None and code & _PRIMARY_CODE_MASK in DATABASE_FAILURE_CODES


def failure_message(action: str, error: sqlite3.Error) -> str:
    """``action`` failed with ``error``, and what to do if another program holds a lock."""
    code = getattr(error, "sqlite_errorcode", None)
    locked = code is not None and code & _PRIMARY_CODE_MASK in LOCK_CODES
    return f"{action} failed: {error}." + (f" {LOCKED_ADVICE}" if locked else "")


def restricted_authorizer(
    action: int,
    _table_or_object: str | None,
    name: str | None,
    _database: str | None,
    _trigger_or_view: str | None,
) -> int:
    """Decide whether the restricted connection may compile one action.

    SQLite calls this while it compiles a statement, once for every action the statement
    would perform, including those inside views and inside SQLite's own helper statements
    (``VACUUM`` runs an ``ATTACH``). Only :data:`RESTRICTED_ACTIONS` are allowed, and of the
    functions all but :data:`DENIED_FUNCTIONS`. Reads are allowed for every table and view,
    including ``sqlite_master``: the connection is read-only and nothing can be attached, so
    every readable object is part of this database, and the schema is no secret (it is a
    deliverable).

    Args:
        action: The ``SQLITE_*`` action code.
        _table_or_object: First detail; for a read, the table.
        name: Second detail; for a function, its name (SQLite passes the canonical lower-case
            spelling, which is lower-cased again here in case a build ever does not).
        _database: The schema the action is in, such as ``"main"``.
        _trigger_or_view: The trigger or view that caused the action, if any.

    Returns:
        ``SQLITE_OK`` to allow the action, ``SQLITE_DENY`` to fail the statement.
    """
    if action not in RESTRICTED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (name or "").lower() in DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def load_schema() -> str:
    """Return the text of ``schema.sql``, shipped inside the package."""
    return resources.files(SCHEMA_PACKAGE).joinpath(SCHEMA_RESOURCE).read_text(encoding="utf-8")


class DatabaseManager:
    """Opens verified connections to one SQLite database file and runs transactions on it."""

    def __init__(self, path: Path, connector: Connector = sqlite3.connect) -> None:
        """Create a manager; no connection is opened until one is needed.

        Args:
            path: The database file. It and its parent directory are created by
                :meth:`create_schema` and by nothing else.
            connector: Function used to open connections, :func:`sqlite3.connect` by default.
        """
        self._path = path
        self._connector = connector

    @property
    def path(self) -> Path:
        """The database file."""
        return self._path

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Open a connection in autocommit mode, with foreign keys on, and close it afterwards.

        The database file must already exist; it is never created here.

        Raises:
            ConfigError: If foreign keys cannot be enabled.
            StorageError: If the file does not exist (no data has been imported yet) or the
                database cannot be opened.
        """
        connection = self._open(create=False)
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Run the enclosed block in one transaction on a new connection.

        The transaction starts with ``BEGIN IMMEDIATE``, commits if the block finishes and
        rolls back if it raises; the connection is closed either way. ``sqlite3`` errors are
        not translated here: callers wrap the block in :func:`translate_errors` with a
        description of what they were doing.
        """
        with self.connection() as connection:
            connection.execute(_BEGIN)
            with _committed(connection):
                yield connection

    @contextmanager
    def replacing(self) -> Generator[sqlite3.Connection, None, None]:
        """One transaction for an import: the schema is brought up to date, then the block runs.

        The file and the schema are created if needed, as by :meth:`create_schema`, but an
        earlier database gets ``basket_items`` rebuilt empty: the block replaces every line, so
        one the current constraints refuse cannot stop it. If the block raises, everything is
        rolled back, the upgrade included. Callers translate ``sqlite3`` errors.

        Raises:
            ConfigError: If the directory cannot be created or the connection configured.
            StorageError: If the file cannot be opened or was made by a newer version.
        """
        with closing(self._open(create=True)) as connection:
            script = schema_script(connection, load_schema(), self._path, keep_lines=False)
            connection.executescript(f"{_BEGIN};\n{script}")  # left open for the block
            with _committed(connection):
                connection.execute(_INSERT_INSTANCE_ID, (uuid.uuid4().hex,))
                yield connection

    @contextmanager
    def open_restricted(self, timeout_secs: float) -> Generator[sqlite3.Connection, None, None]:
        """Open a new restricted read-only connection for user-written SQL; close it afterwards.

        The safeguards, in the order they are applied:

        1. The connection is opened with ``mode=ro`` and closed when the block ends; it is never
           cached or shared. ``SqlConsole`` opens one per statement, so no state carries over
           from one statement to the next.
        2. ``SQLITE_LIMIT_ATTACHED`` is 0, so ``ATTACH`` fails even without the authorizer,
           and ``SQLITE_LIMIT_LENGTH`` is :data:`MAX_VALUE_BYTES`, so no single string or BLOB
           can grow large enough to exhaust memory.
        3. :func:`restricted_authorizer` refuses every action except reading; this rejects
           ``ATTACH``, ``VACUUM INTO``, ``PRAGMA``, temporary tables, transactions and writes.
           Installing it expires every statement compiled before, so the ``PRAGMA`` statements
           used while opening cannot be reused without being authorized again.
        4. A progress handler interrupts any statement still running ``timeout_secs`` after
           the connection was opened; SQLite then raises ``OperationalError("interrupted")``.

        Foreign keys are switched on and read back first, as on every connection, before the
        authorizer would refuse the ``PRAGMA``. The cap on the number of rows is applied by the
        caller, :class:`~basket_analytics.storage.console.SqlConsole`.

        Args:
            timeout_secs: Time limit for everything done on the connection, in seconds.

        Raises:
            ConfigError: If foreign keys cannot be enabled.
            StorageError: If the file does not exist (no data has been imported yet) or the
                database cannot be opened.
        """
        connection = self._open(create=False, uri_mode=_READ_ONLY_FILE_MODE)
        try:
            _restrict(connection, timeout_secs)
            yield connection
        finally:
            connection.close()

    def create_schema(self) -> None:
        """Create every table, trigger, index and view if absent, and the instance identifier.

        Safe to run repeatedly: existing objects and data, including ``instance_id`` and
        ``data_version`` in ``meta``, are left as they are. A database made by an earlier
        version of the program is upgraded in place
        (:mod:`~basket_analytics.storage.schema_upgrade`): ``basket_items`` is rebuilt with
        the current constraints and keeps every line, its data version and its optimiser
        statistics, and the triggers that were added since are created. Every other
        operation reads and writes such a database as it is; an import upgrades it with
        :meth:`replacing` instead.

        Raises:
            ConfigError: If the connection cannot be configured.
            StorageError: If the file cannot be opened or is not a database, was made by a
                newer version, or is an earlier database whose lines cannot be kept; it is then
                unchanged.
        """
        with translate_errors(f"Creating the database schema in {self._path}"):
            with closing(self._open(create=True)) as connection:
                script = schema_script(connection, load_schema(), self._path, keep_lines=True)
                try:  # executescript() would commit an open transaction, so it has its own
                    connection.executescript(f"{_BEGIN};\n{script}\n{_COMMIT};")
                except sqlite3.IntegrityError as error:  # only from an earlier database's lines
                    raise refused_line(self._path, error) from error  # closing rolls back
            with self.transaction() as connection:
                connection.execute(_INSERT_INSTANCE_ID, (uuid.uuid4().hex,))

    def _open(self, *, create: bool, uri_mode: str = _EXISTING_FILE_MODE) -> sqlite3.Connection:
        if create:
            self._create_directory()
            target: Path | str = self._path
        else:
            self._require_file()
            target = self._path.resolve().as_uri() + uri_mode
        try:
            connection = self._connector(target, isolation_level=None, uri=not create)
        except sqlite3.Error as error:
            raise StorageError(f"Cannot open the database {self._path}: {error}") from error
        try:
            self._enable_foreign_keys(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    def _require_file(self) -> None:
        """Tell a missing file (no data yet) from one that cannot be reached."""
        try:  # Path.exists() raises without permission on Python 3.12, says False on 3.14
            self._path.stat()
        except FileNotFoundError as error:
            raise NoDataError(
                f"No data has been imported yet: the database {self._path} does not exist. "
                "Load the dataset first."
            ) from error
        except OSError as error:
            reason = error.strerror or str(error)
            raise StorageError(f"Cannot open the database {self._path}: {reason}") from error

    def _create_directory(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            message = f"Cannot create the directory for the database {self._path}: {error}"
            raise ConfigError(message) from error

    def _enable_foreign_keys(self, connection: sqlite3.Connection) -> None:
        with translate_errors(f"Opening the database {self._path}"):
            connection.execute(_ENABLE_FOREIGN_KEYS)
            state = connection.execute(_READ_FOREIGN_KEYS).fetchone()
        if state != _FOREIGN_KEYS_ON:
            raise ConfigError(
                f"Could not enable foreign keys on the database {self._path}: the connection "
                "must be opened in autocommit mode (isolation_level=None) with no open transaction"
            )


@contextmanager
def _committed(connection: sqlite3.Connection) -> Generator[None, None, None]:
    """Commit the open transaction after the block, or roll it back if the block raises."""
    try:
        yield
    except BaseException:
        if connection.in_transaction:
            connection.execute(_ROLLBACK)
        raise
    connection.execute(_COMMIT)


def _restrict(connection: sqlite3.Connection, timeout_secs: float) -> None:
    """Apply layers 2 to 4 of :meth:`DatabaseManager.open_restricted` to a new connection."""
    connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, MAX_ATTACHED_DATABASES)
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    connection.set_authorizer(restricted_authorizer)
    deadline = time.monotonic() + timeout_secs
    connection.set_progress_handler(
        lambda: time.monotonic() > deadline, PROGRESS_CHECK_INSTRUCTIONS
    )
