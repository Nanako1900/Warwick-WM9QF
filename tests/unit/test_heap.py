"""Tests for BoundedMinHeap and top_k, the top-k graph algorithms ALG-2 top pairs, ALG-3 hub
items and ALG-5 three-item combinations, and the benchmark functions that compare the heap with
sorting.

The graph is the hand-worked example of tests/unit/test_graph.py: bread-milk 3, eggs-milk 3,
jam-milk 2, bread-eggs 1, eggs-jam 1; weighted degrees milk 8, eggs 5, bread 4, jam 3.
"""

import random
import tracemalloc
from collections import Counter
from dataclasses import fields

import pytest

from basket_analytics.algorithms.benchmark import (
    ASCENDING_ORDER,
    CANDIDATE_ORDERS,
    RANDOM_ORDER,
    GraphBuildTiming,
    PairRankingTiming,
    TopKTiming,
    synthetic_baskets,
    time_graph_build,
    time_pair_ranking,
    time_top_k,
    top_k_candidates,
)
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
    """The ranking rule: higher score first, then the earlier name."""
    return sorted(entries, key=lambda entry: (-entry[0], entry[1]))[:k]


def assert_heap_property(heap: BoundedMinHeap[Scored]) -> None:
    """Every parent is no better than its children (the root is the worst entry kept)."""
    slots = [key for key, _ in heap._slots]  # reading the private array to check the invariant
    for child in range(1, len(slots)):
        parent_score, parent_name = slots[(child - 1) // 2]
        child_score, child_name = slots[child]
        assert parent_score < child_score or (
            parent_score == child_score and str(parent_name) >= str(child_name)
        )


@pytest.fixture
def graph() -> CooccurrenceGraph:
    return CooccurrenceGraph.from_baskets(BASKETS)


# --------------------------------------------------------------------------- the heap


def test_ties_prefer_the_alphabetically_earlier_name():
    # heapq.nlargest would wrongly return zucchini, cheese: as tuples, the later name wins a tie.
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


# --------------------------------------------------------------------------- ALG-2 and ALG-3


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


# --------------------------------------------------------------------------- ALG-5 triples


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


def test_a_minimum_of_zero_does_not_turn_unbought_triangles_into_triples():
    # Every pair of a, b, c shares a basket, but no basket holds all three: with a minimum
    # of 0 the triangle would be reported as a "combination" bought together 0 times.
    baskets = [["a", "b"], ["b", "c"], ["a", "c"]]
    graph = CooccurrenceGraph.from_baskets(baskets)

    with pytest.raises(InvalidInputError, match="min_count must be at least 1, got 0"):
        frequent_triples(graph, baskets, 5, 0)


@pytest.mark.parametrize(
    "call",
    [
        lambda g: top_pairs(g, 5, min_weight=0),
        lambda g: triangle_candidates(g, 0),
        lambda g: frequent_triples(g, BASKETS, 5, -1),
    ],
    ids=["top_pairs", "triangle_candidates", "frequent_triples"],
)
def test_a_minimum_below_one_is_rejected_by_every_algorithm(graph: CooccurrenceGraph, call):
    with pytest.raises(InvalidInputError, match="must be at least 1"):
        call(graph)


# --------------------------------------------------------------------------- benchmark


def test_synthetic_baskets_follow_the_size_distribution():
    baskets = synthetic_baskets({1: 2, 3: 1}, ["a", "b", "c", "d"], 2, random.Random(1))  # noqa: S311

    assert len(baskets) == 6
    assert sorted(len(basket) for basket in baskets) == [1, 1, 1, 1, 3, 3]
    assert all(len(set(basket)) == len(basket) <= 4 for basket in baskets)
    assert {item for basket in baskets for item in basket} <= {"a", "b", "c", "d"}


def test_graph_build_timing_rows():
    rows = time_graph_build({1: 2, 3: 1}, ["a", "b", "c", "d"], scales=(1, 2), repeats=1)

    assert [field.name for field in fields(GraphBuildTiming)] == [
        "scale",
        "baskets",
        "weight_updates",
        "seconds",
    ]
    # At 1x: 2 one-item baskets add no pair and the 3-item basket adds C(3, 2) = 3.
    assert [(row.scale, row.baskets, row.weight_updates) for row in rows] == [(1, 3, 3), (2, 6, 6)]
    assert all(row.seconds >= 0 for row in rows)


@pytest.mark.parametrize(
    "call",
    [
        lambda: time_graph_build({5: 1}, ["a", "b"], scales=(1,), repeats=1),
        lambda: time_graph_build({0: 1}, ["a", "b"], scales=(1,), repeats=1),
        lambda: time_graph_build({1: -1}, ["a", "b"], scales=(1,), repeats=1),
        lambda: time_graph_build({1: 1}, ["a", "b"], scales=(0,), repeats=1),
        lambda: time_graph_build({1: 1}, ["a", "b"], scales=(1,), repeats=0),
        lambda: time_top_k((10,), k=-1, repeats=1),
        lambda: time_top_k((0,), k=1, repeats=1),
        lambda: time_top_k((10,), k=1, repeats=0),
        lambda: time_top_k((10,), k=1, repeats=1, orders=("descending",)),
        lambda: time_pair_ranking([["a", "b"]], k=-1, repeats=1),
        lambda: time_pair_ranking([["a", "b"]], k=1, repeats=0),
        lambda: time_graph_build({1: 1}, ["a", "b"], scales=(1,), repeats=1, weights=(1,)),
        lambda: time_graph_build({1: 1}, ["a", "b"], scales=(1,), repeats=1, weights=(1, 0)),
        lambda: time_graph_build({1: 1}, ["a", "b"], scales=(1,), repeats=1, weights=(1, -2)),
        lambda: time_graph_build(
            {1: 1}, ["a", "b"], scales=(1,), repeats=1, weights=(1, float("inf"))
        ),
        lambda: time_graph_build(
            {1: 1}, ["a", "b"], scales=(1,), repeats=1, weights=(1, float("nan"))
        ),
    ],
)
def test_benchmark_rejects_impossible_settings(call):
    with pytest.raises(InvalidInputError):
        call()


ITEMS = ["heavy", "light a", "light b", "light c", "light d"]
WEIGHTS = (50, 1, 1, 1, 1)


def test_weighted_synthetic_baskets_keep_the_sizes_and_draw_distinct_items():
    sizes = {1: 40, 3: 20, 5: 2}

    baskets = synthetic_baskets(sizes, ITEMS, 2, random.Random(3), weights=WEIGHTS)  # noqa: S311

    assert sorted(len(basket) for basket in baskets) == [1] * 80 + [3] * 40 + [5] * 4
    assert all(len(set(basket)) == len(basket) for basket in baskets)
    assert {item for basket in baskets for item in basket} <= set(ITEMS)


def test_a_heavily_weighted_item_is_drawn_far_more_often_than_a_light_one():
    baskets = synthetic_baskets({1: 540}, ITEMS, 1, random.Random(7), weights=WEIGHTS)  # noqa: S311

    counts = Counter(item for basket in baskets for item in basket)
    # Expected 500 against 10 for each light item (50 / 54 and 1 / 54 of 540 draws).
    assert counts["heavy"] > 10 * max(counts[item] for item in ITEMS[1:])


def test_weighted_synthetic_baskets_are_repeatable_with_the_same_seed():
    def draw(seed: int) -> list[list[str]]:
        return synthetic_baskets({2: 30}, ITEMS, 1, random.Random(seed), weights=WEIGHTS)  # noqa: S311

    assert draw(11) == draw(11)
    assert draw(11) != draw(12)


def test_without_weights_the_items_are_drawn_uniformly_as_before():
    # The earlier, unweighted generator: random.sample for each basket, sizes in increasing order.
    expected_rng = random.Random(5)  # noqa: S311
    expected = [expected_rng.sample(ITEMS, size) for size in (1, 1, 3)]

    assert synthetic_baskets({1: 2, 3: 1}, ITEMS, 1, random.Random(5)) == expected  # noqa: S311


def test_graph_build_timing_uses_the_weights_without_changing_the_sizes():
    plain = time_graph_build({1: 2, 3: 1}, ITEMS, scales=(1, 2), repeats=1)
    weighted = time_graph_build({1: 2, 3: 1}, ITEMS, scales=(1, 2), repeats=1, weights=WEIGHTS)

    assert [(row.baskets, row.weight_updates) for row in weighted] == [
        (row.baskets, row.weight_updates) for row in plain
    ]


def test_top_k_timing_rows():
    rows = time_top_k((100, 1_000), k=10, repeats=1)

    assert [field.name for field in fields(TopKTiming)] == [
        "order",
        "candidates",
        "k",
        "heap_seconds",
        "sort_seconds",
        "heap_peak_bytes",
        "sort_peak_bytes",
    ]
    assert [(row.order, row.candidates, row.k) for row in rows] == [
        (RANDOM_ORDER, 100, 10),
        (RANDOM_ORDER, 1_000, 10),
        (ASCENDING_ORDER, 100, 10),
        (ASCENDING_ORDER, 1_000, 10),
    ]
    assert all(row.heap_seconds >= 0 and row.sort_seconds >= 0 for row in rows)
    # Sorting copies all n candidates and builds n sort keys; the heap holds only k of them,
    # whatever the order.
    for row in (rows[1], rows[3]):
        assert row.sort_peak_bytes > row.heap_peak_bytes > 0


def test_the_two_candidate_orders_hold_the_same_candidates():
    assert CANDIDATE_ORDERS == (RANDOM_ORDER, ASCENDING_ORDER)
    shuffled = top_k_candidates(1_000, RANDOM_ORDER, seed=4)
    ascending = top_k_candidates(1_000, ASCENDING_ORDER, seed=4)

    assert sorted(shuffled) == sorted(ascending)
    assert [score for score, _ in ascending] == sorted(score for score, _ in shuffled)
    assert ascending != shuffled
    assert top_k_candidates(1_000, RANDOM_ORDER, seed=4) == shuffled  # repeatable


def test_ascending_scores_make_every_candidate_displace_the_heaps_worst_entry():
    # The worst case of the bounded heap: once it is full, each candidate beats its root.
    heap: BoundedMinHeap[tuple[float, str]] = BoundedMinHeap(3, lambda candidate: candidate)
    displaced = 0
    for candidate in top_k_candidates(50, ASCENDING_ORDER, seed=4):
        root = heap.peek() if len(heap) == heap.capacity else None
        heap.offer(candidate)
        displaced += root is not None and heap.peek() != root

    assert displaced == 50 - 3


@pytest.mark.parametrize(("count", "order"), [(0, RANDOM_ORDER), (5, "descending")])
def test_impossible_candidates_are_refused(count: int, order: str):
    with pytest.raises(InvalidInputError):
        top_k_candidates(count, order, seed=1)


def test_top_k_timing_leaves_an_existing_memory_trace_running():
    tracemalloc.start()
    try:
        time_top_k((100,), k=5, repeats=1)
        assert tracemalloc.is_tracing()
    finally:
        tracemalloc.stop()


def test_pair_ranking_timing_builds_the_graph_and_keeps_the_heaviest_pairs():
    baskets = [["milk", "bread"], ["milk", "bread", "eggs"], ["milk", "eggs"], ["jam"]]

    timing = time_pair_ranking(baskets, k=2, repeats=1)

    assert [field.name for field in fields(PairRankingTiming)] == [
        "baskets",
        "edges",
        "top",
        "seconds",
    ]
    # Pairs: bread-milk 2, eggs-milk 2, bread-eggs 1; the tie at 2 is broken by name.
    assert (timing.baskets, timing.edges) == (4, 3)
    assert timing.top == (Edge("bread", "milk", 2), Edge("eggs", "milk", 2))
    assert timing.seconds >= 0
