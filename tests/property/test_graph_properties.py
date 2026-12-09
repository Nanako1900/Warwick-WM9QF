"""Property-based tests for CooccurrenceGraph (T-PROP-01, NFR-15).

Hypothesis generates random basket sequences over a small alphabet, so repeated items inside a
basket, single-item baskets and shared pairs all occur often.
"""

from itertools import combinations

from hypothesis import given, settings
from hypothesis import strategies as st

from basket_analytics.algorithms.graph import CooccurrenceGraph

ITEMS = ["apple", "bread", "cheese", "dates", "eggs", "fish", "grapes", "ham"]

baskets_strategy = st.lists(
    st.lists(st.sampled_from(ITEMS), min_size=1, max_size=7), min_size=0, max_size=30
)
basket_strategy = st.lists(st.sampled_from([*ITEMS, "kiwi", "lime"]), min_size=1, max_size=7)


def snapshot(graph: CooccurrenceGraph) -> tuple[object, ...]:
    return (
        graph.basket_count,
        sorted((item, graph.item_baskets(item)) for item in graph),
        sorted((edge.first, edge.second, edge.weight) for edge in graph.edges()),
    )


@settings(deadline=None)
@given(baskets_strategy)
def test_weights_are_symmetric(baskets: list[list[str]]):
    graph = CooccurrenceGraph.from_baskets(baskets)

    for first, second in combinations(list(graph), 2):
        assert graph.weight(first, second) == graph.weight(second, first)
        assert graph.neighbours(first).get(second) == graph.neighbours(second).get(first)


@settings(deadline=None)
@given(baskets_strategy)
def test_weight_sum_equals_sum_of_pairs_per_basket(baskets: list[list[str]]):
    graph = CooccurrenceGraph.from_baskets(baskets)
    distinct_sizes = [len(set(basket)) for basket in baskets]

    assert sum(edge.weight for edge in graph.edges()) == sum(
        m * (m - 1) // 2 for m in distinct_sizes
    )
    assert sum(graph.weighted_degree(item) for item in graph) == 2 * sum(
        m * (m - 1) // 2 for m in distinct_sizes
    )


@settings(deadline=None)
@given(baskets_strategy)
def test_counts_match_a_direct_count(baskets: list[list[str]]):
    graph = CooccurrenceGraph.from_baskets(baskets)

    assert graph.basket_count == len(baskets)
    assert set(graph) == {item for basket in baskets for item in basket}
    for item in graph:
        assert graph.item_baskets(item) == sum(item in basket for basket in baskets)
    for edge in graph.edges():
        both = sum(edge.first in basket and edge.second in basket for basket in baskets)
        assert edge.weight == both


@settings(deadline=None)
@given(baskets_strategy, basket_strategy)
def test_add_then_remove_restores_the_graph(baskets: list[list[str]], extra: list[str]):
    graph = CooccurrenceGraph.from_baskets(baskets)
    before = snapshot(graph)

    graph.add_basket(extra)
    graph.remove_basket(extra)

    assert snapshot(graph) == before
    assert all(edge.weight > 0 for edge in graph.edges())


@settings(deadline=None)
@given(baskets_strategy, st.randoms(use_true_random=False))
def test_removing_every_basket_in_any_order_empties_the_graph(baskets: list[list[str]], rng):
    graph = CooccurrenceGraph.from_baskets(baskets)
    order = list(baskets)
    rng.shuffle(order)

    for basket in order:
        graph.remove_basket(basket)

    assert len(graph) == 0
    assert graph.basket_count == 0
    assert list(graph.edges()) == []
