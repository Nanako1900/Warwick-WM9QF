"""Weighted, undirected item co-occurrence graph (FR-5.1, FR-5.8).

Nodes are item names; an edge joins two items that appear together in at least one basket and
its weight is the number of baskets that contain both. Each basket counts once per item, so an
item repeated inside a basket is counted once. What a "basket" is depends on the caller: one
member's shopping on one day by default, or everything one member ever bought for the
member-level graph (FR-4.15); the graph code is the same.

The graph is stored as an adjacency map in which every undirected edge is held in both
directions. Only the methods of :class:`CooccurrenceGraph` change it, which keeps the two
directions equal and guarantees that no edge of weight zero survives.
"""

from collections import deque
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import combinations
from types import MappingProxyType
from typing import Self

from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError

MIN_EDGE_WEIGHT = 1
"""The lightest an edge can be; a smaller minimum co-occurrence is an error, not "every edge"."""


def require_min_weight(value: int, name: str) -> None:
    """Reject a minimum co-occurrence below :data:`MIN_EDGE_WEIGHT`.

    Args:
        value: The minimum given by the caller.
        name: The parameter's name, used in the message.

    Raises:
        InvalidInputError: If ``value`` is below :data:`MIN_EDGE_WEIGHT`.
    """
    if value < MIN_EDGE_WEIGHT:
        raise InvalidInputError(f"{name} must be at least {MIN_EDGE_WEIGHT}, got {value}.")


@dataclass(frozen=True)
class Edge:
    """One undirected edge, with the two item names in alphabetical order.

    Attributes:
        first: The alphabetically earlier item.
        second: The alphabetically later item.
        weight: Number of baskets that contain both items.
    """

    first: str
    second: str
    weight: int


class CooccurrenceGraph:
    """Weighted undirected graph of items that are bought together.

    Symbols used for complexities: ``m`` is the number of distinct items in one basket, ``d``
    the degree of a node, ``V`` the number of nodes and ``E`` the number of edges. Space is
    O(V + E).

    Every method that takes an item name raises
    :class:`~basket_analytics.exceptions.RecordNotFoundError` if the item is not in the graph.
    """

    def __init__(self) -> None:
        """Create an empty graph."""
        self._adjacency: dict[str, dict[str, int]] = {}
        self._item_baskets: dict[str, int] = {}
        self._basket_count = 0

    @classmethod
    def from_baskets(cls, baskets: Iterable[Iterable[str]]) -> Self:
        """Build a graph from a sequence of baskets in O(sum of m squared).

        Args:
            baskets: Each element is the items of one basket; repeats inside a basket count once.

        Returns:
            A new graph holding every basket.

        Raises:
            InvalidInputError: If a basket has no items.
        """
        graph = cls()
        for basket in baskets:
            graph.add_basket(basket)
        return graph

    @property
    def basket_count(self) -> int:
        """Number of baskets in the graph (N in the lift formula)."""
        return self._basket_count

    def add_basket(self, items: Iterable[str]) -> None:
        """Add one basket in O(m squared).

        Args:
            items: The basket's items; repeats count once.

        Raises:
            InvalidInputError: If the basket has no items.
        """
        distinct = _distinct_items(items)
        self._basket_count += 1
        for item in distinct:
            self._item_baskets[item] = self._item_baskets.get(item, 0) + 1
            self._adjacency.setdefault(item, {})
        for first, second in combinations(distinct, 2):
            self._adjacency[first][second] = self._adjacency[first].get(second, 0) + 1
            self._adjacency[second][first] = self._adjacency[second].get(first, 0) + 1

    def remove_basket(self, items: Iterable[str]) -> None:
        """Remove one basket that was added before, in O(m squared).

        Edges whose weight falls to zero are deleted, and so are items that are left in no
        basket. The graph does not record individual baskets, so removing a basket that was
        never added is rejected only when that can be seen in O(m squared): a missing item or
        pair, or an item whose last basket this would be although it shares other baskets.
        Removing such a basket never leaves an edge to a deleted item; when it is rejected,
        nothing is changed. Other misuse (for example removing {a} when a was only ever added
        together with b) is not detected and leaves counts no set of baskets could produce.

        Args:
            items: The basket's items; repeats count once.

        Raises:
            InvalidInputError: If the basket has no items.
            RecordNotFoundError: If the basket cannot have been added, as described above.
        """
        distinct = _distinct_items(items)
        self._check_removable(distinct)
        self._basket_count -= 1
        for first, second in combinations(distinct, 2):
            self._decrement_edge(first, second)
            self._decrement_edge(second, first)
        for item in distinct:
            self._item_baskets[item] -= 1
            if self._item_baskets[item] == 0:
                del self._item_baskets[item]
                del self._adjacency[item]

    def weight(self, first: str, second: str) -> int:
        """Number of baskets containing both items (0 if they never meet); average O(1)."""
        row = self._row(first)
        self._row(second)
        return row.get(second, 0)

    def neighbours(self, item: str) -> Mapping[str, int]:
        """The item's neighbours and edge weights as a read-only live view.

        The view is a :class:`types.MappingProxyType` over the internal map, so it costs O(1)
        to obtain (no copy) and O(d) to iterate, and it reflects later changes to the graph.
        """
        return MappingProxyType(self._row(item))

    def degree(self, item: str) -> int:
        """Number of neighbours of the item; O(1)."""
        return len(self._row(item))

    def weighted_degree(self, item: str) -> int:
        """Sum of the weights of the item's edges; O(d)."""
        return sum(self._row(item).values())

    def item_baskets(self, item: str) -> int:
        """Number of baskets that contain the item; O(1)."""
        self._row(item)
        return self._item_baskets[item]

    def edges(self, min_weight: int = MIN_EDGE_WEIGHT) -> Iterator[Edge]:
        """Every edge whose weight is at least ``min_weight``, each exactly once; O(V + E).

        Args:
            min_weight: Smallest weight to include; :data:`MIN_EDGE_WEIGHT` includes every
                edge.

        Returns:
            An iterator over edges with ``first`` alphabetically before ``second``.

        Raises:
            InvalidInputError: At once, if ``min_weight`` is below :data:`MIN_EDGE_WEIGHT`.
        """
        require_min_weight(min_weight, "min_weight")
        return self._edges(min_weight)

    def _edges(self, min_weight: int) -> Iterator[Edge]:
        for first, row in self._adjacency.items():
            for second, weight in row.items():
                if first < second and weight >= min_weight:
                    yield Edge(first, second, weight)

    def breadth_first(self, start: str, max_hops: int, min_weight: int = 1) -> dict[str, int]:
        """Find every item within ``max_hops`` steps of ``start`` (ALG-4); O(V + E).

        Only edges whose weight is at least ``min_weight`` are followed. The queue is a
        :class:`collections.deque`.

        Args:
            start: The item to start from.
            max_hops: Largest number of steps to take; 0 returns only the start.
            min_weight: Smallest edge weight that may be followed.

        Returns:
            Each reachable item mapped to its distance in hops, in the order found; the start
            itself is included with distance 0.

        Raises:
            InvalidInputError: If ``max_hops`` is negative or ``min_weight`` is below 1.
            RecordNotFoundError: If ``start`` is not in the graph.
        """
        if max_hops < 0:
            raise InvalidInputError(f"The number of hops must be 0 or more, got {max_hops}.")
        require_min_weight(min_weight, "min_weight")
        self._row(start)
        hops = {start: 0}
        queue = deque([start])
        while queue:
            item = queue.popleft()
            if hops[item] == max_hops:
                continue
            for neighbour, weight in self._adjacency[item].items():
                if weight >= min_weight and neighbour not in hops:
                    hops[neighbour] = hops[item] + 1
                    queue.append(neighbour)
        return hops

    def __len__(self) -> int:
        """Number of items (nodes); O(1)."""
        return len(self._adjacency)

    def __contains__(self, item: object) -> bool:
        """Whether the item is a node of the graph; O(1)."""
        return item in self._adjacency

    def __iter__(self) -> Iterator[str]:
        """Iterate over the items (nodes); O(V) in total."""
        return iter(self._adjacency)

    def _row(self, item: str) -> dict[str, int]:
        """Return the item's adjacency row, or raise if the item is unknown."""
        row = self._adjacency.get(item)
        if row is None:
            raise RecordNotFoundError(f"Item {item!r} is not in the co-occurrence graph.")
        return row

    def _check_removable(self, distinct: list[str]) -> None:
        """Raise unless removing a basket of these distinct items leaves a consistent graph."""
        for item in distinct:
            if item not in self._adjacency:
                raise _never_added(f"{item!r} is not in the graph")
        for first, second in combinations(distinct, 2):
            if second not in self._adjacency[first]:
                raise _never_added(f"{first!r} and {second!r} never share a basket")
        for item in distinct:
            if self._item_baskets[item] == 1 and not self._only_this_basket(item, distinct):
                raise _never_added(f"{item!r} would be left in no basket but still have edges")

    def _only_this_basket(self, item: str, distinct: list[str]) -> bool:
        """Whether every edge of ``item`` goes to another item of the basket with weight 1.

        Only then does removing the basket take all of the item's edges with it. O(m).
        """
        row = self._adjacency[item]
        return len(row) == len(distinct) - 1 and all(weight == 1 for weight in row.values())

    def _decrement_edge(self, source: str, target: str) -> None:
        row = self._adjacency[source]
        row[target] -= 1
        if row[target] == 0:
            del row[target]


def _distinct_items(items: Iterable[str]) -> list[str]:
    """Return the basket's distinct items in alphabetical order, rejecting an empty basket."""
    distinct = sorted(set(items))
    if not distinct:
        raise InvalidInputError("A basket must contain at least one item.")
    return distinct


def _never_added(reason: str) -> RecordNotFoundError:
    return RecordNotFoundError(f"Cannot remove a basket that was never added: {reason}.")
