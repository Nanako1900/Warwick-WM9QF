"""Bounded min-heap and top-k selection (docs/04 §3, FR-5.4).

To keep the best k of n candidates, a min-heap of capacity k holds the current top k with the
*worst* of them at the root. A new candidate replaces the root only if it is better, so each
candidate costs O(log k) and the extra memory is O(k), against O(n log n) time and O(n) memory
for sorting everything.

Ranking rule (docs/04 §3.4): a higher score ranks first; equal scores rank by label in
ascending order, so "apple" beats "cheese". On the min-heap, "worse" therefore means a lower
score, or the same score and a later label.
"""

from collections.abc import Callable, Iterable
from typing import Generic, Protocol, Self, TypeVar

from basket_analytics.exceptions import InvalidInputError

T = TypeVar("T")


class SortableLabel(Protocol):
    """A tie-breaking label: an item name, or a tuple of names for pairs and triples."""

    def __lt__(self, other: Self, /) -> bool:
        """Return whether this label sorts before ``other``."""
        ...


RankKey = tuple[float, SortableLabel]
"""``(score, label)`` of a candidate: higher scores first, equal scores in label order."""


def ranks_below(first: RankKey, second: RankKey) -> bool:
    """Return whether ``first`` is strictly worse than ``second`` under the ranking rule."""
    if first[0] != second[0]:
        return first[0] < second[0]
    return second[1] < first[1]


class BoundedMinHeap(Generic[T]):
    """Keeps the best ``capacity`` entries offered to it, with the worst of them on top.

    The heap is a complete binary tree stored in a list: the parent of index ``i`` is at
    ``(i - 1) // 2`` and its children are at ``2i + 1`` and ``2i + 2``. Each slot holds an
    entry together with its rank key, which is computed once when the entry is offered.

    Entries whose score and label are both equal are interchangeable; their relative order
    is not specified.
    """

    def __init__(self, capacity: int, key: Callable[[T], RankKey]) -> None:
        """Create an empty heap.

        Args:
            capacity: Largest number of entries to keep (k); 0 keeps nothing.
            key: Returns an entry's ``(score, label)``.

        Raises:
            InvalidInputError: If ``capacity`` is negative.
        """
        if capacity < 0:
            raise InvalidInputError(f"k (number of results) must be 0 or more, got {capacity}.")
        self._capacity = capacity
        self._key = key
        self._slots: list[tuple[RankKey, T]] = []

    @property
    def capacity(self) -> int:
        """Largest number of entries the heap keeps."""
        return self._capacity

    def offer(self, entry: T) -> None:
        """Insert the entry if there is room, or let it replace the root if it is better.

        O(log k).
        """
        slot = (self._key(entry), entry)
        if len(self._slots) < self._capacity:
            self._slots.append(slot)
            self._sift_up(len(self._slots) - 1)
        elif self._slots and ranks_below(self._slots[0][0], slot[0]):
            self._slots[0] = slot
            self._sift_down(0)

    def peek(self) -> T:
        """Return the worst entry kept, without removing it; O(1).

        Raises:
            IndexError: If the heap is empty.
        """
        if not self._slots:
            raise IndexError("peek from an empty heap")
        return self._slots[0][1]

    def pop(self) -> T:
        """Remove and return the worst entry kept; O(log k).

        Raises:
            IndexError: If the heap is empty.
        """
        if not self._slots:
            raise IndexError("pop from an empty heap")
        last = self._slots.pop()
        if not self._slots:
            return last[1]
        root = self._slots[0]
        self._slots[0] = last
        self._sift_down(0)
        return root[1]

    def drain_descending(self) -> list[T]:
        """Remove every entry and return them best first; O(k log k)."""
        worst_first = [self.pop() for _ in range(len(self._slots))]
        worst_first.reverse()
        return worst_first

    def __len__(self) -> int:
        """Number of entries currently kept; O(1)."""
        return len(self._slots)

    def __bool__(self) -> bool:
        """Whether the heap holds any entry; O(1)."""
        return bool(self._slots)

    def _sift_up(self, index: int) -> None:
        """Move the slot at ``index`` up while it is worse than its parent."""
        slots = self._slots
        while index > 0:
            parent = (index - 1) // 2
            if not ranks_below(slots[index][0], slots[parent][0]):
                return
            slots[index], slots[parent] = slots[parent], slots[index]
            index = parent

    def _sift_down(self, index: int) -> None:
        """Move the slot at ``index`` down while a child is worse than it."""
        slots = self._slots
        size = len(slots)
        while True:
            worst = index
            for child in (2 * index + 1, 2 * index + 2):
                if child < size and ranks_below(slots[child][0], slots[worst][0]):
                    worst = child
            if worst == index:
                return
            slots[index], slots[worst] = slots[worst], slots[index]
            index = worst


def top_k(candidates: Iterable[T], k: int, key: Callable[[T], RankKey]) -> list[T]:
    """Return the ``k`` best candidates, best first, under the ranking rule.

    Equivalent to sorting by ``(-score, label)`` and keeping the first ``k``, but O(n log k)
    time and O(k) extra memory instead of O(n log n) and O(n).

    Args:
        candidates: Any iterable; it is consumed once.
        k: Number of results wanted; 0 gives an empty list.
        key: Returns a candidate's ``(score, label)``.

    Returns:
        At most ``k`` candidates, best first.

    Raises:
        InvalidInputError: If ``k`` is negative.
    """
    heap = BoundedMinHeap(k, key)
    for candidate in candidates:
        heap.offer(candidate)
    return heap.drain_descending()
