"""Basket statistics for the dashboard, the charts and the exports (docs/02 §3).

Covers FR-4.1 to FR-4.7, FR-4.10, FR-4.14 and FR-4.15 through the named queries of
docs/03 §5, and the two AI-ready tables of FR-4.12 (docs/03 §8). Each statistic is one named
query run
through the :class:`~basket_analytics.storage.store.BasketStore` protocol: this class checks
the arguments, passes them on and turns the rows into data frames whose columns are the
query's columns. It never touches SQLite, so the same tests run against the SQLite repository
and an in-memory store (FR-1.5).
"""

from collections.abc import Mapping
from datetime import date

import pandas as pd

from basket_analytics.config import RANKING_METRICS
from basket_analytics.exceptions import InvalidInputError, StorageError
from basket_analytics.models import DatasetSummary, QueryResult, SqlValue
from basket_analytics.storage.queries import UNLIMITED
from basket_analytics.storage.store import BasketStore

ITEM_SEPARATOR = ";"
"""Joins the item names of one basket in the transaction list (docs/03 §8)."""

BASKET_TRANSACTION_COLUMNS = ("basket_key", "member_id", "basket_date", "items")
"""Columns of the AI-ready ``basket_transactions`` table (docs/03 §8)."""

MIN_COUNT_FLOOR = 1
"""Smallest meaningful minimum number of shared baskets."""

_OVERVIEW = "Q01"
_TOP_ITEMS = "Q02"
_BOTTOM_ITEMS = "Q03"
_TOP_MEMBERS = "Q04"
_MONTHLY = "Q05"
_DAILY = "Q06"
_BASKET_SIZES = "Q07"
_PAIRS = "Q08"
_ALSO_BOUGHT = "Q09"
_REPEATS = "Q10"
_MEMBER_FEATURES = "Q12"
_TRIPLES = "Q13"
_MEMBER_PAIRS = "Q14"


class BasketAnalytics:
    """Overview, rankings, trends, distributions and AI-ready tables of the basket data."""

    def __init__(self, store: BasketStore) -> None:
        """Create the service.

        Args:
            store: Where the data comes from: the SQLite repository or any other store.
        """
        self._store = store

    def summary(self) -> DatasetSummary:
        """Return the headline figures; members and items count only those in baskets (Q01).

        Raises:
            StorageError: If the store returns something that is not an overview.
        """
        units, lines, members, items, baskets, first, last = self._run(_OVERVIEW).rows[0]
        return DatasetSummary(
            units=_whole(units),
            basket_lines=_whole(lines),
            members=_whole(members),
            items=_whole(items),
            baskets=_whole(baskets),
            first_date=_day(first),
            last_date=_day(last),
        )

    def top_items(self, n: int | None = None) -> pd.DataFrame:
        """Return the ``n`` most purchased items by units: item, units, baskets (Q02)."""
        return self._table(_TOP_ITEMS, {"n": _limit(n)})

    def bottom_items(self, n: int | None = None) -> pd.DataFrame:
        """Return the ``n`` least purchased items by units, ties by name (Q03)."""
        return self._table(_BOTTOM_ITEMS, {"n": _limit(n)})

    def top_members(self, n: int | None = None) -> pd.DataFrame:
        """Return the ``n`` members with the most baskets: member_id, baskets, units (Q04)."""
        return self._table(_TOP_MEMBERS, {"n": _limit(n)})

    def member_features(self) -> pd.DataFrame:
        """Return one row per member with baskets, units, distinct items and dates (Q12).

        This is both the per-member purchase volume of FR-4.3 and the AI-ready
        ``member_features`` table of FR-4.12.
        """
        return self._table(_MEMBER_FEATURES)

    def monthly_baskets(self) -> pd.DataFrame:
        """Return baskets per month with the change from the previous month (Q05)."""
        return self._table(_MONTHLY)

    def daily_baskets(self) -> pd.DataFrame:
        """Return baskets per day (Q06)."""
        return self._table(_DAILY)

    def basket_sizes(self) -> pd.DataFrame:
        """Return how many baskets hold each number of distinct items (Q07)."""
        return self._table(_BASKET_SIZES)

    def top_pairs(self, n: int | None = None) -> pd.DataFrame:
        """Return the ``n`` item pairs found together in the most baskets (Q08)."""
        return self._table(_PAIRS, {"n": _limit(n)})

    def also_bought(
        self, item: str, *, metric: str, min_count: int, n: int | None = None
    ) -> pd.DataFrame:
        """Return the items bought together with ``item`` (Q09, FR-4.7).

        Every row has the number of baskets together, the confidence and the lift,
        whichever metric orders them. An item that does not exist gives an empty table.

        Args:
            item: The normalised item name.
            metric: ``"count"``, ``"confidence"`` or ``"lift"``; ties are broken by name.
            min_count: Items sharing fewer baskets with ``item`` are left out.
            n: Maximum number of rows; ``None`` for all.

        Raises:
            InvalidInputError: If the metric is unknown or a number is out of range.
        """
        if metric not in RANKING_METRICS:
            choices = ", ".join(RANKING_METRICS)
            raise InvalidInputError(f"metric must be one of {choices}, got {metric!r}.")
        params: dict[str, SqlValue] = {
            "item": item,
            "metric": metric,
            "min_count": _min_count(min_count),
            "n": _limit(n),
        }
        return self._table(_ALSO_BOUGHT, params)

    def repeat_purchasers(self, n: int | None = None) -> pd.DataFrame:
        """Return members who bought an item in more than one basket, with how many (Q10)."""
        return self._table(_REPEATS, {"n": _limit(n)})

    def top_triples(self, n: int | None = None, min_count: int = MIN_COUNT_FLOOR) -> pd.DataFrame:
        """Return the ``n`` sets of three items found together most often (Q13, FR-4.14).

        Raises:
            InvalidInputError: If ``n`` or ``min_count`` is less than 1.
        """
        return self._table(_TRIPLES, {"min_count": _min_count(min_count), "n": _limit(n)})

    def member_pairs(self, n: int | None = None) -> pd.DataFrame:
        """Return the ``n`` item pairs bought by the most members, in any basket (Q14).

        The member-level counterpart of :meth:`top_pairs` (FR-4.15): columns item_a,
        item_b, members_together.
        """
        return self._table(_MEMBER_PAIRS, {"n": _limit(n)})

    def basket_transactions(self) -> pd.DataFrame:
        """Return the AI-ready transaction list: one row per basket (FR-4.12, docs/03 §8).

        Columns are :data:`BASKET_TRANSACTION_COLUMNS`; ``items`` joins the basket's item
        names in alphabetical order with :data:`ITEM_SEPARATOR`. Rows are ordered by date,
        then member.
        """
        baskets = sorted(
            self._store.iter_baskets(), key=lambda basket: (basket.basket_date, basket.member_id)
        )
        rows = [
            (
                basket.basket_key,
                basket.member_id,
                basket.basket_date.isoformat(),
                ITEM_SEPARATOR.join(sorted(basket.items)),
            )
            for basket in baskets
        ]
        return pd.DataFrame(rows, columns=list(BASKET_TRANSACTION_COLUMNS))

    def _run(self, query_id: str, params: Mapping[str, SqlValue] | None = None) -> QueryResult:
        return self._store.run_named(query_id, params)

    def _table(self, query_id: str, params: Mapping[str, SqlValue] | None = None) -> pd.DataFrame:
        result = self._run(query_id, params)
        return pd.DataFrame(list(result.rows), columns=list(result.columns))


def _limit(n: int | None) -> int:
    if n is None:
        return UNLIMITED
    if n < 1:
        raise InvalidInputError(f"n must be at least 1 (or None for all rows), got {n}.")
    return n


def _min_count(min_count: int) -> int:
    if min_count < MIN_COUNT_FLOOR:
        raise InvalidInputError(f"min_count must be at least {MIN_COUNT_FLOOR}, got {min_count}.")
    return min_count


def _whole(value: SqlValue) -> int:
    if isinstance(value, int):
        return value
    raise StorageError(f"The store returned {value!r} where a whole number was expected.")


def _day(value: SqlValue) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) else None
