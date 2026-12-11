"""Property-based tests for BoundedMinHeap and top_k (NFR-15).

Scores come from a narrow range and names from a short alphabet, so ties on the score and
on both score and name are common: the tie rule (equal scores rank by name) is exercised on
every run.
"""

from itertools import pairwise

from hypothesis import given
from hypothesis import strategies as st

from basket_analytics.algorithms.heap import BoundedMinHeap, RankKey, top_k

Scored = tuple[float, str]

entries_strategy = st.lists(
    st.tuples(st.integers(min_value=0, max_value=6).map(float), st.sampled_from("abcdefg")),
    max_size=60,
)


def identity(entry: Scored) -> RankKey:
    return entry


def is_no_better(first: Scored, second: Scored) -> bool:
    """True if ``first`` ranks at or below ``second``: lower score, or same score and name >=."""
    return first[0] < second[0] or (first[0] == second[0] and first[1] >= second[1])


@given(entries_strategy, st.integers(min_value=0, max_value=70))
def test_top_k_equals_sort_then_slice(entries: list[Scored], k: int):
    expected = sorted(entries, key=lambda entry: (-entry[0], entry[1]))[:k]

    assert top_k(entries, k, identity) == expected


@given(entries_strategy, st.integers(min_value=1, max_value=12))
def test_heap_property_after_every_offer(entries: list[Scored], capacity: int):
    heap = BoundedMinHeap[Scored](capacity, identity)

    for offered, entry in enumerate(entries, start=1):
        heap.offer(entry)
        keys = [key for key, _ in heap._slots]  # reading the private array to check the invariant
        for child in range(1, len(keys)):
            parent = keys[(child - 1) // 2]
            assert is_no_better((parent[0], str(parent[1])), (keys[child][0], str(keys[child][1])))
        assert len(heap) == min(capacity, offered)


@given(entries_strategy, st.integers(min_value=0, max_value=12))
def test_drain_descending_is_in_rank_order(entries: list[Scored], capacity: int):
    heap = BoundedMinHeap[Scored](capacity, identity)
    for entry in entries:
        heap.offer(entry)

    drained = heap.drain_descending()

    assert len(drained) == min(capacity, len(entries))
    assert all(is_no_better(later, earlier) for earlier, later in pairwise(drained))
    assert not heap
