"""``InMemoryBasketStore``: a BasketStore built from plain Python collections (FR-1.5).

A test double, deliberately kept out of ``src/``. It answers every named query except Q11
(priority C, not used by ``BasketAnalytics``) with straightforward Python instead of SQL, so
the analytics tests can run against two independent implementations (T-STORE-01). It
implements the ordering and tie-breaking rules of docs/03 §5 itself; it does not share code
with the SQL.

Identifiers are assigned the way ``BasketWriter.replace_all`` assigns them (items by name,
baskets by date then member), so pairs ordered by item identifier are also ordered by name.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from itertools import combinations

import pandas as pd

from basket_analytics.models import (
    BasketItems,
    BasketLine,
    DataVersion,
    MemberItems,
    QueryResult,
    SqlValue,
)
from basket_analytics.storage.queries import QueryLibrary

IN_MEMORY_INSTANCE = "in-memory"
MONTH_LENGTH = len("YYYY-MM")

Row = tuple[SqlValue, ...]
Params = Mapping[str, SqlValue]

COLUMNS: dict[str, tuple[str, ...]] = {
    "Q01": ("units", "basket_lines", "members", "items", "baskets", "first_date", "last_date"),
    "Q02": ("item", "units", "baskets"),
    "Q03": ("item", "units", "baskets"),
    "Q04": ("member_id", "baskets", "units"),
    "Q05": ("month", "baskets", "change"),
    "Q06": ("day", "baskets"),
    "Q07": ("basket_size", "baskets"),
    "Q08": ("item_a", "item_b", "baskets_together"),
    "Q09": ("item", "together", "confidence", "lift"),
    "Q10": ("member_id", "repeated_items"),
    "Q12": ("member_id", "baskets", "units", "distinct_items", "first_date", "last_date"),
    "Q13": ("item_a", "item_b", "item_c", "baskets_together"),
    "Q14": ("item_a", "item_b", "members_together"),
}
"""Column names of every query the double answers, written out independently of the SQL."""


@dataclass(frozen=True)
class _Line:
    basket_id: int
    member_id: int
    basket_date: str
    item: str
    quantity: int


def _limited(rows: list[Row], n: SqlValue) -> list[Row]:
    """Apply ``LIMIT n`` with SQLite's rule that a negative limit means no limit."""
    assert isinstance(n, int)
    return rows if n < 0 else rows[:n]


class InMemoryBasketStore:
    """Holds basket lines in a list and answers the store protocol from them."""

    def __init__(self, rows: Iterable[tuple[int, str, str, int]]) -> None:
        """Store ``(member_id, iso_date, item_name, quantity)`` rows, one per basket and item."""
        materialised = list(rows)
        keys = sorted({(day, member) for member, day, _, _ in materialised})
        basket_ids = {key: basket_id for basket_id, key in enumerate(keys, start=1)}
        names = sorted({item for _, _, item, _ in materialised})
        self._item_ids = {name: item_id for item_id, name in enumerate(names, start=1)}
        self._lines = tuple(
            _Line(basket_ids[(day, member)], member, day, item, quantity)
            for member, day, item, quantity in materialised
        )
        self._queries: dict[str, Callable[[Params], list[Row]]] = {
            "Q01": self._overview,
            "Q02": lambda p: _limited(self._item_rows(descending=True), p["n"]),
            "Q03": lambda p: _limited(self._item_rows(descending=False), p["n"]),
            "Q04": lambda p: _limited(self._member_rows(), p["n"]),
            "Q05": lambda _: self._monthly_rows(),
            "Q06": lambda _: self._daily_rows(),
            "Q07": lambda _: self._size_rows(),
            "Q08": lambda p: _limited(self._combination_rows(self._basket_sets(), 2, 1), p["n"]),
            "Q09": self._also_bought,
            "Q10": lambda p: _limited(self._repeat_rows(), p["n"]),
            "Q12": lambda _: self._member_feature_rows(),
            "Q13": lambda p: _limited(
                self._combination_rows(self._basket_sets(), 3, p["min_count"]), p["n"]
            ),
            "Q14": lambda p: _limited(self._combination_rows(self._member_sets(), 2, 1), p["n"]),
        }

    @staticmethod
    def rows_of(cleaned: pd.DataFrame) -> list[tuple[int, str, str, int]]:
        """Return the ``(member_id, iso_date, item_name, quantity)`` rows of a cleaned frame."""
        columns = cleaned[["member_id", "basket_date", "item_name", "quantity"]]
        return [
            (int(member), str(day), str(item), int(quantity))
            for member, day, item, quantity in columns.itertuples(index=False, name=None)
        ]

    def data_version(self) -> DataVersion:
        """The data never changes, so the version is constant."""
        return DataVersion(IN_MEMORY_INSTANCE, 0)

    def iter_baskets(self) -> Iterator[BasketItems]:
        """Yield each basket's distinct items, in basket order."""
        for basket_id, lines in sorted(self._by_basket().items()):
            first = lines[0]
            yield BasketItems(
                basket_id=basket_id,
                basket_key=f"{first.member_id}_{first.basket_date}",
                member_id=first.member_id,
                basket_date=date.fromisoformat(first.basket_date),
                items=frozenset(line.item for line in lines),
            )

    def iter_member_items(self) -> Iterator[MemberItems]:
        """Yield each member's distinct items, in member order."""
        items: defaultdict[int, set[str]] = defaultdict(set)
        for line in self._lines:
            items[line.member_id].add(line.item)
        for member_id in sorted(items):
            yield MemberItems(member_id, frozenset(items[member_id]))

    def iter_basket_lines(self) -> Iterator[BasketLine]:
        """Yield every line in (basket_id, item_id) order."""
        for line in sorted(
            self._lines, key=lambda line: (line.basket_id, self._item_ids[line.item])
        ):
            yield BasketLine(
                basket_id=line.basket_id,
                basket_key=f"{line.member_id}_{line.basket_date}",
                member_id=line.member_id,
                basket_date=date.fromisoformat(line.basket_date),
                item_id=self._item_ids[line.item],
                item_name=line.item,
                quantity=line.quantity,
            )

    def run_named(self, query_id: str, params: Params | None = None) -> QueryResult:
        """Answer a named query with the same columns, rows and order as the SQL version.

        Parameters are checked by the production ``NamedQuery.bind``.

        Raises:
            NotImplementedError: For Q11 (priority C), which ``BasketAnalytics`` does not use.
        """
        bound = QueryLibrary().get(query_id).bind(params)
        if query_id not in self._queries:
            raise NotImplementedError(f"InMemoryBasketStore does not implement {query_id}.")
        rows = self._queries[query_id](bound)
        return QueryResult(COLUMNS[query_id], tuple(rows))

    # ------------------------------------------------------------------ query implementations

    def _by_basket(self) -> dict[int, list[_Line]]:
        baskets: defaultdict[int, list[_Line]] = defaultdict(list)
        for line in self._lines:
            baskets[line.basket_id].append(line)
        return dict(baskets)

    def _overview(self, _: Params) -> list[Row]:
        baskets = self._by_basket()
        days = [lines[0].basket_date for lines in baskets.values()]
        return [
            (
                sum(line.quantity for line in self._lines),
                len(self._lines),
                len({line.member_id for line in self._lines}),
                len({line.item for line in self._lines}),
                len(baskets),
                min(days, default=None),
                max(days, default=None),
            )
        ]

    def _item_rows(self, *, descending: bool) -> list[Row]:
        units: Counter[str] = Counter()
        baskets: Counter[str] = Counter()
        for line in self._lines:
            units[line.item] += line.quantity
            baskets[line.item] += 1
        sign = -1 if descending else 1
        names = sorted(units, key=lambda name: (sign * units[name], name))
        return [(name, units[name], baskets[name]) for name in names]

    def _member_rows(self) -> list[Row]:
        baskets: defaultdict[int, set[int]] = defaultdict(set)
        units: Counter[int] = Counter()
        for line in self._lines:
            baskets[line.member_id].add(line.basket_id)
            units[line.member_id] += line.quantity
        members = sorted(baskets, key=lambda m: (-len(baskets[m]), -units[m], m))
        return [(member, len(baskets[member]), units[member]) for member in members]

    def _monthly_rows(self) -> list[Row]:
        per_month = Counter(
            lines[0].basket_date[:MONTH_LENGTH] for lines in self._by_basket().values()
        )
        rows: list[Row] = []
        previous: int | None = None
        for month in sorted(per_month):
            count = per_month[month]
            rows.append((month, count, None if previous is None else count - previous))
            previous = count
        return rows

    def _daily_rows(self) -> list[Row]:
        per_day = Counter(lines[0].basket_date for lines in self._by_basket().values())
        return [(day, per_day[day]) for day in sorted(per_day)]

    def _size_rows(self) -> list[Row]:
        sizes = Counter(len(lines) for lines in self._by_basket().values())
        return [(size, sizes[size]) for size in sorted(sizes)]

    def _basket_sets(self) -> list[frozenset[str]]:
        return [basket.items for basket in self.iter_baskets()]

    def _member_sets(self) -> list[frozenset[str]]:
        return [member.items for member in self.iter_member_items()]

    @staticmethod
    def _combination_rows(
        item_sets: list[frozenset[str]], size: int, min_count: SqlValue
    ) -> list[Row]:
        """Count every ``size``-item combination over the sets (baskets or members)."""
        assert isinstance(min_count, int)
        counts: Counter[tuple[str, ...]] = Counter()
        for items in item_sets:
            counts.update(combinations(sorted(items), size))
        kept = [combo for combo, count in counts.items() if count >= min_count]
        kept.sort(key=lambda combo: (-counts[combo], combo))
        return [(*combo, counts[combo]) for combo in kept]

    def _also_bought(self, params: Params) -> list[Row]:
        item, min_count, metric = params["item"], params["min_count"], params["metric"]
        assert isinstance(min_count, int)
        baskets = [{line.item for line in lines} for lines in self._by_basket().values()]
        item_baskets = Counter(name for basket in baskets for name in basket)
        together = Counter(
            other for basket in baskets if item in basket for other in basket if other != item
        )
        base = item_baskets[str(item)]
        rows = [
            (other, count, count / base, count * len(baskets) / (base * item_baskets[other]))
            for other, count in together.items()
            if count >= min_count
        ]

        def score(row: tuple[str, int, float, float]) -> float:
            return {"confidence": row[2], "lift": row[3]}.get(str(metric), row[1])

        rows.sort(key=lambda row: (-score(row), row[0]))
        return _limited(list(rows), params["n"])

    def _repeat_rows(self) -> list[Row]:
        per_member_item = Counter((line.member_id, line.item) for line in self._lines)
        repeated = Counter(member for (member, _), count in per_member_item.items() if count > 1)
        members = sorted(repeated, key=lambda member: (-repeated[member], member))
        return [(member, repeated[member]) for member in members]

    def _member_feature_rows(self) -> list[Row]:
        lines_of: defaultdict[int, list[_Line]] = defaultdict(list)
        for line in self._lines:
            lines_of[line.member_id].append(line)
        rows: list[Row] = []
        for member in sorted(lines_of):
            lines = lines_of[member]
            days = [line.basket_date for line in lines]
            rows.append(
                (
                    member,
                    len({line.basket_id for line in lines}),
                    sum(line.quantity for line in lines),
                    len({line.item for line in lines}),
                    min(days),
                    max(days),
                )
            )
        return rows
