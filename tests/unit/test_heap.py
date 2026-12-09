"""Tests for BoundedMinHeap and top_k (T-HEAP-01 to 04) and the top-k graph algorithms
ALG-2 top pairs, ALG-3 hub items (T-ALG-05) and ALG-5 three-item combinations (T-TRI-01).

The graph is the hand-worked example of tests/unit/test_graph.py: bread-milk 3, eggs-milk 3,
jam-milk 2, bread-eggs 1, eggs-jam 1; weighted degrees milk 8, eggs 5, bread 4, jam 3.
"""

import random

import pytest

from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge
from basket_analytics.algorithms.heap import BoundedMinHeap, RankKey, top_k
from basket_analytics.algorithms.recommend import (
    HubItem,
    ItemTriple,
    frequent_triples,
    hub_items,
    top_pairs,
    triangle_candidates,
)
from basket_analytics.exceptions import InvalidInputError

BASKETS = [
    ["milk", "bread"],
    ["milk", "bread"],
    ["milk", "eggs"],
    ["milk", "jam"],
    ["milk", "bread", "eggs"],
    ["bread"],
    ["milk", "eggs", "jam"],
]

Scored = tuple[float, str]


def identity(entry: Scored) -> RankKey:
    return entry


def reference_top_k(entries: list[Scored], k: int) -> list[Scored]:
    """The specification of docs/04 §3.4: higher score first, then the earlier name."""
    return sorted(entries, key=lambda entry: (-entry[0], entry[1]))[:k]


def assert_heap_property(heap: BoundedMinHeap[Scored]) -> None:
    """Every parent is no better than its children (the root is the worst entry kept)."""
    slots = [key for key, _ in heap._slots]  # reading the private array to check the invariant
    for child in range(1, len(slots)):
        parent = slots[(child - 1) // 2]
        child_key = slots[child]
        assert parent[0] < child_key[0] or (parent[0] == child_key[0] and parent[1] >= child_key[1])


@pytest.fixture
def graph() -> CooccurrenceGraph:
    return CooccurrenceGraph.from_baskets(BASKETS)


# --------------------------------------------------------------------------- T-HEAP-01 to 04


def test_ties_prefer_the_alphabetically_earlier_name():
    # The example of docs/04 §1: heapq.nlargest would wrongly return zucchini, cheese.
    entries = [(2.0, "zucchini"), (1.0, "apple"), (1.0, "cheese")]

    assert top_k(entries, 2, identity) == [(2.0, "zucchini"), (1.0, "apple")]
    assert top_k(list(reversed(entries)), 2, identity) == [(2.0, "zucchini"), (1.0, "apple")]


@pytest.mark.parametrize(
    ("k", "expected"),
    [
        (0, []),
        (3, [(5.0, "b"), (4.0, "a"), (1.0, "c")]),
        (10, [(5.0, "b"), (4.0, "a"), (1.0, "c")]),
    ],
)
def test_k_zero_and_k_above_the_number_of_candidates(k: int, expected: list[Scored]):
    assert top_k([(4.0, "a"), (5.0, "b"), (1.0, "c")], k, identity) == expected


def test_empty_input_gives_an_empty_list():
    assert top_k([], 5, identity) == []


def test_negative_k_is_rejected():
    with pytest.raises(InvalidInputError, match="k"):
        top_k([(1.0, "a")], -1, identity)


@pytest.mark.parametrize("k", [1, 2, 5, 10, 50, 200])
def test_matches_sort_then_slice_on_random_input(k: int):
    rng = random.Random(k)  # noqa: S311 - reproducible test data, not cryptography
    entries = [(float(rng.randint(0, 20)), rng.choice("abcdefghij")) for _ in range(150)]

    assert top_k(entries, k, identity) == reference_top_k(entries, k)


def test_heap_property_holds_after_every_offer():
    rng = random.Random(7)  # noqa: S311 - reproducible test data, not cryptography
    heap = BoundedMinHeap[Scored](8, identity)

    for _ in range(300):
        heap.offer((float(rng.randint(0, 9)), rng.choice("pqrstu")))
        assert_heap_property(heap)
        assert len(heap) <= 8


def test_peek_pop_and_drain():
    heap = BoundedMinHeap[Scored](3, identity)
    for entry in [(1.0, "a"), (3.0, "c"), (2.0, "b"), (3.0, "d")]:
        heap.offer(entry)

    assert len(heap) == 3
    assert heap
    assert heap.capacity == 3
    assert heap.peek() == (2.0, "b")  # the worst of the three kept; (1.0, "a") was pushed out
    assert heap.pop() == (2.0, "b")
    heap.offer((3.0, "e"))  # (3.0, "e") loses the name tie-break to "c" and "d" but fits
    assert heap.drain_descending() == [(3.0, "c"), (3.0, "d"), (3.0, "e")]
    assert len(heap) == 0
    assert not heap


def test_a_full_heap_keeps_its_root_against_an_equal_or_worse_entry():
    heap = BoundedMinHeap[Scored](1, identity)
    heap.offer((2.0, "b"))

    heap.offer((2.0, "c"))  # same score, later name: worse
    heap.offer((1.0, "a"))  # lower score: worse
    heap.offer((2.0, "b"))  # identical: not better, so not replaced
    assert heap.peek() == (2.0, "b")

    heap.offer((2.0, "a"))  # same score, earlier name: better
    assert heap.peek() == (2.0, "a")


def test_zero_capacity_keeps_nothing():
    heap = BoundedMinHeap[Scored](0, identity)

    heap.offer((9.0, "a"))

    assert len(heap) == 0


@pytest.mark.parametrize("operation", ["peek", "pop"])
def test_peek_and_pop_on_an_empty_heap_raise(operation: str):
    heap = BoundedMinHeap[Scored](2, identity)

    with pytest.raises(IndexError, match="empty"):
        getattr(heap, operation)()


def test_negative_capacity_is_rejected():
    with pytest.raises(InvalidInputError, match="k"):
        BoundedMinHeap[Scored](-1, identity)


def test_tuple_labels_order_pairs_by_first_then_second_name():
    pairs = [(1, ("b", "c")), (1, ("a", "z")), (1, ("a", "b")), (2, ("x", "y"))]

    assert top_k(pairs, 3, lambda pair: (pair[0], pair[1])) == [
        (2, ("x", "y")),
        (1, ("a", "b")),
        (1, ("a", "z")),
    ]


# --------------------------------------------------------------------------- T-ALG-05


def test_top_pairs(graph: CooccurrenceGraph):
    assert top_pairs(graph, 3) == [
        Edge("bread", "milk", 3),
        Edge("eggs", "milk", 3),
        Edge("jam", "milk", 2),
    ]


def test_top_pairs_with_ties_and_large_k(graph: CooccurrenceGraph):
    assert top_pairs(graph, 10)[3:] == [Edge("bread", "eggs", 1), Edge("eggs", "jam", 1)]
    assert len(top_pairs(graph, 10)) == 5


def test_top_pairs_threshold(graph: CooccurrenceGraph):
    assert top_pairs(graph, 10, min_weight=3) == [Edge("bread", "milk", 3), Edge("eggs", "milk", 3)]
    assert top_pairs(graph, 10, min_weight=4) == []
    assert top_pairs(graph, 0) == []


def test_hub_items(graph: CooccurrenceGraph):
    assert hub_items(graph, 2) == [HubItem("milk", 8, 3), HubItem("eggs", 5, 3)]
    assert [hub.item for hub in hub_items(graph, 10)] == ["milk", "eggs", "bread", "jam"]
    assert hub_items(CooccurrenceGraph(), 3) == []


# --------------------------------------------------------------------------- T-TRI-01


def test_triangle_candidates(graph: CooccurrenceGraph):
    # Weight >= 1: bread-eggs-milk and eggs-jam-milk are triangles; bread-jam is not an edge.
    assert triangle_candidates(graph, 1) == {("bread", "eggs", "milk"), ("eggs", "jam", "milk")}
    # Weight >= 2 leaves a star around milk, which has no triangle.
    assert triangle_candidates(graph, 2) == set()


def test_frequent_triples_on_the_small_example(graph: CooccurrenceGraph):
    # B5 holds bread, eggs, milk and B7 holds eggs, jam, milk: one basket each, tied by name.
    assert frequent_triples(graph, BASKETS, 5, 1) == [
        ItemTriple(("bread", "eggs", "milk"), 1),
        ItemTriple(("eggs", "jam", "milk"), 1),
    ]
    assert frequent_triples(graph, BASKETS, 5, 2) == []


def test_a_triangle_is_only_a_candidate():
    # Every pair of a, b, c shares 2 baskets, so (a, b, c) is a triangle at threshold 2, but
    # only one basket holds all three: it is not a frequent triple at that threshold.
    baskets = [["a", "b"], ["b", "c"], ["a", "c"], ["a", "b", "c"]]
    graph = CooccurrenceGraph.from_baskets(baskets)

    assert triangle_candidates(graph, 2) == {("a", "b", "c")}
    assert frequent_triples(graph, baskets, 5, 2) == []
    assert frequent_triples(graph, baskets, 5, 1) == [ItemTriple(("a", "b", "c"), 1)]


def test_frequent_triples_ranking_and_threshold():
    # crisps, dip, salsa: 3 baskets + the 4-item basket = 4.  beer, crisps, dip: 2 + 1 = 3.
    # beer-salsa shares only the 4-item basket, so at threshold 3 no triangle contains both.
    baskets = [["crisps", "dip", "salsa", "crisps"]] * 3 + [["beer", "crisps", "dip"]] * 2
    baskets += [["beer", "crisps", "dip", "salsa"]]
    graph = CooccurrenceGraph.from_baskets(baskets)

    assert triangle_candidates(graph, 3) == {("beer", "crisps", "dip"), ("crisps", "dip", "salsa")}
    assert frequent_triples(graph, baskets, 5, 3) == [
        ItemTriple(("crisps", "dip", "salsa"), 4),
        ItemTriple(("beer", "crisps", "dip"), 3),
    ]
    assert frequent_triples(graph, baskets, 1, 3) == [ItemTriple(("crisps", "dip", "salsa"), 4)]
    assert frequent_triples(graph, baskets, 5, 4) == [ItemTriple(("crisps", "dip", "salsa"), 4)]


@pytest.mark.parametrize(
    "call",
    [
        lambda g: top_pairs(g, -1),
        lambda g: hub_items(g, -1),
        lambda g: frequent_triples(g, BASKETS, -1, 1),
    ],
    ids=["top_pairs", "hub_items", "frequent_triples"],
)
def test_negative_k_is_rejected_by_every_algorithm(graph: CooccurrenceGraph, call):
    with pytest.raises(InvalidInputError):
        call(graph)
