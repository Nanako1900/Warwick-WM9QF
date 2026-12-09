"""Tests for CooccurrenceGraph (T-GRAPH-01 to 05) and breadth-first traversal (T-ALG-06).

Hand-worked example used throughout: seven baskets over four items.

    B1 {milk, bread}         B2 {milk, bread}        B3 {milk, eggs}
    B4 {milk, jam}           B5 {milk, bread, eggs}  B6 {bread}
    B7 {milk, eggs, jam}

Baskets per item (N = 7):  milk 6 (B1-B5, B7), bread 4 (B1, B2, B5, B6), eggs 3 (B3, B5, B7),
jam 2 (B4, B7).

Edge weights (baskets containing both items):
    bread-milk 3 (B1, B2, B5)    eggs-milk 3 (B3, B5, B7)    jam-milk 2 (B4, B7)
    bread-eggs 1 (B5)            eggs-jam 1 (B7)             bread-jam 0 (no edge)
Sum of weights = 3 + 3 + 2 + 1 + 1 = 10 = sum of C(m, 2) = 1 + 1 + 1 + 1 + 3 + 0 + 3.

Degrees: milk 3, bread 2, eggs 3, jam 2.
Weighted degrees: milk 3 + 3 + 2 = 8, bread 3 + 1 = 4, eggs 3 + 1 + 1 = 5, jam 2 + 1 = 3.
"""

import ast
import random
import sys
from collections.abc import Callable
from itertools import combinations
from pathlib import Path
from types import MappingProxyType

import networkx as nx
import pytest

from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge
from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError

BASKETS = [
    ["milk", "bread"],
    ["milk", "bread"],
    ["milk", "eggs"],
    ["milk", "jam"],
    ["milk", "bread", "eggs"],
    ["bread"],
    ["milk", "eggs", "jam"],
]
EXPECTED_EDGES = {
    ("bread", "milk"): 3,
    ("eggs", "milk"): 3,
    ("jam", "milk"): 2,
    ("bread", "eggs"): 1,
    ("eggs", "jam"): 1,
}
ALGORITHMS_DIR = Path(__file__).resolve().parents[2] / "src" / "basket_analytics" / "algorithms"


@pytest.fixture
def graph() -> CooccurrenceGraph:
    return CooccurrenceGraph.from_baskets(BASKETS)


def snapshot(graph: CooccurrenceGraph) -> tuple[object, ...]:
    """Everything observable about a graph, in a form that compares by value."""
    return (
        graph.basket_count,
        sorted((item, graph.item_baskets(item)) for item in graph),
        sorted((edge.first, edge.second, edge.weight) for edge in graph.edges()),
    )


# --------------------------------------------------------------------------- T-GRAPH-01


def test_basket_count_and_item_baskets(graph: CooccurrenceGraph):
    assert graph.basket_count == 7
    assert {item: graph.item_baskets(item) for item in graph} == {
        "milk": 6,
        "bread": 4,
        "eggs": 3,
        "jam": 2,
    }


def test_edge_weights_match_the_hand_count(graph: CooccurrenceGraph):
    assert {(edge.first, edge.second): edge.weight for edge in graph.edges()} == EXPECTED_EDGES


def test_weight_lookup_and_missing_edge(graph: CooccurrenceGraph):
    assert graph.weight("milk", "bread") == 3
    assert graph.weight("jam", "eggs") == 1
    assert graph.weight("bread", "jam") == 0
    assert graph.weight("milk", "milk") == 0


def test_degree_and_weighted_degree(graph: CooccurrenceGraph):
    assert {item: graph.degree(item) for item in graph} == {
        "milk": 3,
        "bread": 2,
        "eggs": 3,
        "jam": 2,
    }
    assert {item: graph.weighted_degree(item) for item in graph} == {
        "milk": 8,
        "bread": 4,
        "eggs": 5,
        "jam": 3,
    }


def test_special_methods(graph: CooccurrenceGraph):
    assert len(graph) == 4
    assert "milk" in graph
    assert "tea" not in graph
    assert 42 not in graph
    assert sorted(graph) == ["bread", "eggs", "jam", "milk"]


def test_edges_are_yielded_once_in_name_order(graph: CooccurrenceGraph):
    edges = list(graph.edges())

    assert len(edges) == 5
    assert all(edge.first < edge.second for edge in edges)


def test_edges_respect_the_minimum_weight(graph: CooccurrenceGraph):
    assert {(e.first, e.second) for e in graph.edges(min_weight=2)} == {
        ("bread", "milk"),
        ("eggs", "milk"),
        ("jam", "milk"),
    }
    assert list(graph.edges(min_weight=4)) == []


def test_neighbours_is_a_read_only_live_view(graph: CooccurrenceGraph):
    view = graph.neighbours("jam")

    assert isinstance(view, MappingProxyType)
    assert dict(view) == {"milk": 2, "eggs": 1}
    with pytest.raises(TypeError):
        view["milk"] = 99  # type: ignore[index]  # deliberately writing to a read-only view
    graph.add_basket(["jam", "bread"])
    assert view["bread"] == 1  # a view, not a copy: it sees the new edge


def test_empty_graph():
    graph = CooccurrenceGraph()

    assert len(graph) == 0
    assert graph.basket_count == 0
    assert list(graph.edges()) == []
    assert list(graph) == []


@pytest.mark.parametrize(
    "call",
    [
        lambda g: g.neighbours("tea"),
        lambda g: g.degree("tea"),
        lambda g: g.weighted_degree("tea"),
        lambda g: g.item_baskets("tea"),
        lambda g: g.weight("milk", "tea"),
        lambda g: g.weight("tea", "milk"),
        lambda g: g.breadth_first("tea", 1),
    ],
    ids=["neighbours", "degree", "weighted_degree", "item_baskets", "weight", "weight2", "bfs"],
)
def test_unknown_item_raises_record_not_found(
    graph: CooccurrenceGraph, call: Callable[[CooccurrenceGraph], object]
):
    with pytest.raises(RecordNotFoundError, match="tea"):
        call(graph)


# --------------------------------------------------------------------------- T-GRAPH-02


def test_weights_are_symmetric(graph: CooccurrenceGraph):
    for first, second in combinations(sorted(graph), 2):
        assert graph.weight(first, second) == graph.weight(second, first)
        assert graph.neighbours(first).get(second, 0) == graph.neighbours(second).get(first, 0)


def test_weight_sum_equals_sum_of_pairs_per_basket(graph: CooccurrenceGraph):
    expected = sum(len(set(basket)) * (len(set(basket)) - 1) // 2 for basket in BASKETS)

    assert expected == 10
    assert sum(edge.weight for edge in graph.edges()) == expected


# --------------------------------------------------------------------------- T-GRAPH-03


def test_add_then_remove_restores_the_graph(graph: CooccurrenceGraph):
    before = snapshot(graph)

    graph.add_basket(["milk", "jam", "tea", "bread"])
    graph.remove_basket(["bread", "tea", "jam", "milk"])

    assert snapshot(graph) == before
    assert "tea" not in graph
    assert all(edge.weight > 0 for edge in graph.edges())
    assert "bread" not in graph.neighbours("jam")  # the bread-jam edge went back to 0


def test_removing_every_basket_empties_the_graph():
    graph = CooccurrenceGraph.from_baskets(BASKETS)

    for basket in BASKETS:
        graph.remove_basket(basket)

    assert len(graph) == 0
    assert graph.basket_count == 0
    assert list(graph.edges()) == []


@pytest.mark.parametrize(
    "basket",
    [
        ["tea"],  # unknown item
        ["bread", "jam"],  # both items known, but they never shared a basket
        # After the setup jam is left in B7 only, together with milk and eggs; removing {jam}
        # would leave jam in no basket but still joined to milk and eggs.
        ["jam"],
    ],
)
def test_removing_a_basket_that_was_never_added_is_rejected(
    graph: CooccurrenceGraph, basket: list[str]
):
    graph.remove_basket(["milk", "jam"])  # leaves jam in one basket, B7 {milk, eggs, jam}
    before = snapshot(graph)

    with pytest.raises(RecordNotFoundError, match="never added"):
        graph.remove_basket(basket)

    assert snapshot(graph) == before


def test_removing_an_items_last_basket_never_leaves_a_dangling_edge():
    # Regression (docs/bug_log.md, 2026-12-09): {a, b} added twice, then {a} removed, which the
    # graph cannot detect cheaply; a is left in 1 basket but with an edge of weight 2 to b.
    # Removing {a, b} used to delete a while b still held an edge to it.
    graph = CooccurrenceGraph.from_baskets([["a", "b"], ["a", "b"]])
    graph.remove_basket(["a"])
    before = snapshot(graph)

    with pytest.raises(RecordNotFoundError, match="never added"):
        graph.remove_basket(["a", "b"])

    assert snapshot(graph) == before
    assert dict(graph.neighbours("b")) == {"a": 2}
    assert dict(graph.neighbours("a")) == {"b": 2}


def test_remove_rejects_an_empty_basket(graph: CooccurrenceGraph):
    with pytest.raises(InvalidInputError, match="at least one item"):
        graph.remove_basket([])


# --------------------------------------------------------------------------- T-GRAPH-04


def test_single_item_basket_counts_the_item_but_adds_no_edge():
    graph = CooccurrenceGraph()

    graph.add_basket(["eggs"])

    assert graph.basket_count == 1
    assert graph.item_baskets("eggs") == 1
    assert graph.degree("eggs") == 0
    assert list(graph.edges()) == []


def test_repeated_items_in_a_basket_count_once():
    graph = CooccurrenceGraph()

    graph.add_basket(["milk", "bread", "milk", "milk"])

    assert graph.item_baskets("milk") == 1
    assert graph.weight("milk", "bread") == 1
    assert graph.basket_count == 1


def test_add_rejects_an_empty_basket():
    graph = CooccurrenceGraph()

    with pytest.raises(InvalidInputError, match="at least one item"):
        graph.add_basket([])

    assert graph.basket_count == 0


# --------------------------------------------------------------------------- T-GRAPH-05


def test_matches_networkx_on_random_baskets():
    rng = random.Random(4242)  # noqa: S311 - reproducible test data, not cryptography
    items = [f"item {number:02d}" for number in range(25)]
    baskets = [rng.sample(items, rng.randint(1, 6)) for _ in range(400)]
    reference = nx.Graph()
    for basket in baskets:
        reference.add_nodes_from(basket)
        for first, second in combinations(sorted(set(basket)), 2):
            old = reference.get_edge_data(first, second, default={"weight": 0})["weight"]
            reference.add_edge(first, second, weight=old + 1)

    graph = CooccurrenceGraph.from_baskets(baskets)

    assert set(graph) == set(reference.nodes)
    assert {frozenset((e.first, e.second)): e.weight for e in graph.edges()} == {
        frozenset((first, second)): data["weight"]
        for first, second, data in reference.edges(data=True)
    }
    assert all(graph.degree(item) == reference.degree(item) for item in graph)


# --------------------------------------------------------------------------- T-ALG-06


@pytest.mark.parametrize(
    ("start", "max_hops", "min_weight", "expected"),
    [
        # jam's neighbours are milk (2) and eggs (1); bread is reached through either of them.
        ("jam", 0, 1, {"jam": 0}),
        ("jam", 1, 1, {"jam": 0, "milk": 1, "eggs": 1}),
        ("jam", 2, 1, {"jam": 0, "milk": 1, "eggs": 1, "bread": 2}),
        ("jam", 5, 1, {"jam": 0, "milk": 1, "eggs": 1, "bread": 2}),
        # Weight >= 2 keeps only bread-milk, eggs-milk and jam-milk: a star around milk.
        ("jam", 1, 2, {"jam": 0, "milk": 1}),
        ("jam", 2, 2, {"jam": 0, "milk": 1, "bread": 2, "eggs": 2}),
        # Weight >= 3 cuts jam off completely.
        ("jam", 2, 3, {"jam": 0}),
        ("bread", 1, 3, {"bread": 0, "milk": 1}),
    ],
)
def test_breadth_first_hops(
    graph: CooccurrenceGraph, start: str, max_hops: int, min_weight: int, expected: dict[str, int]
):
    assert graph.breadth_first(start, max_hops, min_weight) == expected


def test_breadth_first_lists_the_start_first(graph: CooccurrenceGraph):
    assert next(iter(graph.breadth_first("eggs", 2))) == "eggs"


def test_breadth_first_rejects_negative_hops(graph: CooccurrenceGraph):
    with pytest.raises(InvalidInputError, match="hops"):
        graph.breadth_first("milk", -1)


# --------------------------------------------------------------------------- layering rule


def imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


@pytest.mark.parametrize("path", sorted(ALGORITHMS_DIR.glob("*.py")), ids=lambda p: p.name)
def test_algorithms_import_only_the_standard_library(path: Path):
    allowed_project_modules = ("basket_analytics.algorithms", "basket_analytics.exceptions")
    allowed_project_modules += ("basket_analytics.models",)
    for module in imported_modules(path):
        top_level = module.split(".")[0]
        if top_level == "basket_analytics":
            assert module.startswith(allowed_project_modules), module
        else:
            assert top_level in sys.stdlib_module_names, module


def test_edge_is_immutable():
    edge = Edge("bread", "milk", 3)

    with pytest.raises(AttributeError):
        edge.weight = 4  # type: ignore[misc]  # deliberately assigning to a frozen field
