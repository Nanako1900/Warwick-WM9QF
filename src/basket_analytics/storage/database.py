"""SQLite connection management (docs/02 §5.2, docs/03 §4).

The manager never holds a long-lived connection: every operation opens a new one and closes
it afterwards, because Streamlit may rerun scripts on different threads and an ``sqlite3``
connection belongs to the thread that created it.

Connections are opened with ``isolation_level=None`` so that transactions are controlled
explicitly with ``BEGIN IMMEDIATE`` / ``COMMIT`` / ``ROLLBACK``. In any other mode the driver
may have a transaction open already, and ``PRAGMA foreign_keys = ON`` is silently ignored
inside a transaction; the setting is therefore read back on every connection.

Only :meth:`DatabaseManager.create_schema` may create the database file. Every other
connection is opened with the URI option ``mode=rw``, so reading or writing before any data
has been imported reports that clearly instead of leaving an empty file behind.
"""

import sqlite3
import uuid
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from importlib import resources
from pathlib import Path

from basket_analytics.exceptions import (
    ConfigError,
    InvalidInputError,
    RecordConflictError,
    StorageError,
)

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


@contextmanager
def translate_errors(action: str) -> Generator[None, None, None]:
    """Re-raise ``sqlite3`` exceptions from the enclosed block as domain exceptions.

    Constraint violations become :class:`RecordConflictError`; every other database error
    becomes :class:`StorageError`. An integer too large for SQLite cannot even be bound and
    makes ``sqlite3`` raise :class:`OverflowError`, which becomes :class:`InvalidInputError`.
    Other exceptions pass through unchanged.

    Args:
        action: What was being attempted, used as the start of the error message.
    """
    try:
        yield
    except sqlite3.IntegrityError as error:
        raise RecordConflictError(f"{action} violates a database constraint: {error}") from error
    except sqlite3.Error as error:
        raise StorageError(f"{action} failed: {error}") from error
    except OverflowError as error:
        raise InvalidInputError(f"{action} failed: a number is too large: {error}") from error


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
            try:
                yield connection
            except BaseException:
                if connection.in_transaction:
                    connection.execute(_ROLLBACK)
                raise
            connection.execute(_COMMIT)

    def create_schema(self) -> None:
        """Create every table, trigger, index and view if absent, and the instance identifier.

        Safe to run repeatedly: existing objects and data, including ``instance_id`` and
        ``data_version`` in ``meta``, are left as they are.

        Raises:
            ConfigError: If the connection cannot be configured.
            StorageError: If the file cannot be opened or is not a database.
        """
        script = load_schema()
        with translate_errors(f"Creating the database schema in {self._path}"):
            with closing(self._open(create=True)) as connection:
                # executescript() commits any open transaction before it runs, so it is only
                # ever called on a fresh connection; the explicit BEGIN/COMMIT make it atomic.
                connection.executescript(f"{_BEGIN};\n{script}\n{_COMMIT};")
            with self.transaction() as connection:
                connection.execute(_INSERT_INSTANCE_ID, (uuid.uuid4().hex,))

    def _open(self, *, create: bool) -> sqlite3.Connection:
        if create:
            self._create_directory()
            target: Path | str = self._path
        elif self._path.exists():
            target = self._path.resolve().as_uri() + _EXISTING_FILE_MODE
        else:
            raise StorageError(
                f"No data has been imported yet: the database {self._path} does not exist. "
                "Load the dataset first."
            )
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
