"""The storage interface the service layer depends on (docs/02 §3 and §4, FR-1.5).

:class:`BasketStore` is a :class:`typing.Protocol`. ``BasketRepository`` satisfies it
without inheriting from it, and so does the in-memory test double under ``tests/``. The
services are typed against the protocol only, so they work with any store that has these
methods, and replacing the database needs no change to them (NFR-8).
"""

from collections.abc import Iterator, Mapping
from typing import Protocol, runtime_checkable

from basket_analytics.models import (
    BasketItems,
    BasketLine,
    DataVersion,
    MemberItems,
    QueryResult,
    SqlValue,
)


@runtime_checkable
class BasketStore(Protocol):
    """Read access to basket data, as needed by ``BasketAnalytics`` and ``AlgorithmService``."""

    def data_version(self) -> DataVersion:
        """Return the identifier of the current state of the transaction data.

        Anything derived from the data, such as a co-occurrence graph, is stale once this
        value changes (docs/04 §2.5).
        """
        ...

    def iter_baskets(self) -> Iterator[BasketItems]:
        """Yield every basket with its set of distinct item names, in basket order."""
        ...

    def iter_member_items(self) -> Iterator[MemberItems]:
        """Yield every member with the distinct items bought in any basket, in member order."""
        ...

    def iter_basket_lines(self) -> Iterator[BasketLine]:
        """Yield every stored basket line, with its quantity, in (basket_id, item_id) order."""
        ...

    def run_named(self, query_id: str, params: Mapping[str, SqlValue] | None = None) -> QueryResult:
        """Run a query of the query library (docs/03 §5) and return its columns and rows.

        Implementations must return the columns, rows and row order the SQL version
        defines, including its tie-breaking rules.
        """
        ...
