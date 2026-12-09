"""The basket repository: every read and write of basket data (docs/03 §6).

The operations are split by direction to keep each module under 400 lines (NFR-5):
:class:`~basket_analytics.storage.reader.BasketReader` holds the queries and
:class:`~basket_analytics.storage.writer.BasketWriter` the bulk import and the create, update
and delete operations. :class:`BasketRepository` combines the two and is the class the rest
of the system uses.
"""

from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.reader import COUNTED_TABLES, BasketReader
from basket_analytics.storage.writer import BasketWriter

__all__ = ["COUNTED_TABLES", "BasketRepository"]


class BasketRepository(BasketReader, BasketWriter):
    """All reads and writes of basket data go through this class.

    It satisfies :class:`~basket_analytics.storage.store.BasketStore` structurally, without
    inheriting from it.
    """

    def __init__(self, database: DatabaseManager) -> None:
        """Create a repository on top of a database manager.

        Args:
            database: Supplies connections and transactions. Reads and writes fail with a
                clear ``StorageError`` until an import has created the database.
        """
        BasketReader.__init__(self, database)
        BasketWriter.__init__(self, database)
