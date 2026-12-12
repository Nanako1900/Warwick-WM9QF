"""Algorithms on the co-occurrence graph that select the best k of something.

- ALG-1 :func:`recommend`: related items for one item, ranked by a :class:`RankingMetric`.
- ALG-2 :func:`top_pairs`: the heaviest edges.
- ALG-3 :func:`hub_items`: the items with the largest weighted degree.
- ALG-5 :func:`triangle_candidates` and :func:`frequent_triples`: three-item combinations.

ALG-4 (breadth-first traversal) is :meth:`CooccurrenceGraph.breadth_first`.

Every ranking uses :func:`~basket_analytics.algorithms.heap.top_k`, so ties are broken the same
way everywhere: equal scores are ordered by name, and pairs and triples by their names in turn.
An empty result is an empty list, never an error.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations

from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge, require_min_weight
from basket_analytics.algorithms.heap import RankKey, top_k
from basket_analytics.algorithms.metrics import ConfidenceMetric, LiftMetric, RankingMetric
from basket_analytics.models import Recommendation

TRIPLE_SIZE = 3
"""Number of items in a combination found by ALG-5."""

Triple = tuple[str, str, str]
"""Three item names in alphabetical order."""

_Candidate = tuple[float, str, int, int]
"""A scored neighbour: (score, name, baskets with both items, baskets with the neighbour)."""

_CONFIDENCE = ConfidenceMetric()
_LIFT = LiftMetric()


@dataclass(frozen=True)
class HubItem:
    """An item ranked by how strongly it is connected (ALG-3).

    Attributes:
        item: Item name.
        weighted_degree: Sum of the weights of the item's edges.
        degree: Number of items it has been bought with.
    """

    item: str
    weighted_degree: int
    degree: int


@dataclass(frozen=True)
class ItemTriple:
    """A three-item combination (ALG-5).

    Attributes:
        items: The three item names in alphabetical order.
        together: Number of baskets containing all three.
    """

    items: Triple
    together: int


def recommend(
    graph: CooccurrenceGraph,
    item: str,
    k: int,
    metric: RankingMetric,
    min_pair_count: int = 1,
) -> list[Recommendation]:
    """Related items for ``item``, best first (ALG-1); O(d log k).

    Neighbours sharing fewer than ``min_pair_count`` baskets with the item are ignored. The
    rest are ranked by ``metric``; every row carries the basket count, confidence and lift
    whichever metric ranked it.

    Args:
        graph: The co-occurrence graph.
        item: The item asked about.
        k: Largest number of recommendations; 0 gives an empty list.
        metric: Scores each candidate.
        min_pair_count: Smallest number of shared baskets a candidate needs.

    Returns:
        Up to ``k`` recommendations; an empty list if no neighbour reaches the threshold.

    Raises:
        RecordNotFoundError: If the item is not in the graph.
        InvalidInputError: If ``k`` is negative or ``min_pair_count`` is below 1.
    """
    require_min_weight(min_pair_count, "min_pair_count")
    total = graph.basket_count
    baskets_x = graph.item_baskets(item)
    candidates: list[_Candidate] = []
    for neighbour, together in graph.neighbours(item).items():
        if together >= min_pair_count:
            baskets_y = graph.item_baskets(neighbour)
            score = metric.score(together, baskets_x, baskets_y, total)
            candidates.append((score, neighbour, together, baskets_y))
    return [
        Recommendation(
            item=neighbour,
            together=together,
            confidence=_CONFIDENCE.score(together, baskets_x, baskets_y, total),
            lift=_LIFT.score(together, baskets_x, baskets_y, total),
        )
        for _, neighbour, together, baskets_y in top_k(candidates, k, _score_then_name)
    ]


def top_pairs(graph: CooccurrenceGraph, k: int, min_weight: int = 1) -> list[Edge]:
    """The ``k`` heaviest edges of at least ``min_weight`` (ALG-2); O(E log k).

    Raises:
        InvalidInputError: If ``k`` is negative or ``min_weight`` is below 1.
    """
    require_min_weight(min_weight, "min_weight")
    return top_k(graph.edges(min_weight), k, _edge_rank)


def hub_items(graph: CooccurrenceGraph, k: int) -> list[HubItem]:
    """The ``k`` items with the largest weighted degree (ALG-3); O(V + E + V log k).

    Raises:
        InvalidInputError: If ``k`` is negative.
    """
    hubs = (HubItem(item, graph.weighted_degree(item), graph.degree(item)) for item in graph)
    return top_k(hubs, k, _hub_rank)


def triangle_candidates(graph: CooccurrenceGraph, min_weight: int) -> set[Triple]:
    """Triangles of the subgraph of edges weighing at least ``min_weight`` (ALG-5 steps 1-2).

    Three items can share ``min_weight`` baskets only if each pair of them does, so these
    triangles are the only possible frequent triples (the Apriori pruning idea). Each triangle
    is found once: for every edge (a, b) with a before b, from the common neighbours c after b.
    O(sum over edges of min(d(a), d(b))) on the filtered graph.

    Returns:
        Each triangle as its three names in alphabetical order.

    Raises:
        InvalidInputError: If ``min_weight`` is below 1.
    """
    require_min_weight(min_weight, "min_weight")
    filtered: dict[str, set[str]] = {item: set() for item in graph}
    for edge in graph.edges(min_weight):
        filtered[edge.first].add(edge.second)
        filtered[edge.second].add(edge.first)
    triangles: set[Triple] = set()
    for first, neighbours in filtered.items():
        for second in neighbours:
            if first < second:
                smaller, larger = sorted((neighbours, filtered[second]), key=len)
                triangles.update(
                    (first, second, third)
                    for third in smaller
                    if third > second and third in larger
                )
    return triangles


def frequent_triples(
    graph: CooccurrenceGraph, baskets: Iterable[Iterable[str]], k: int, min_count: int
) -> list[ItemTriple]:
    """The ``k`` most common three-item combinations found in at least ``min_count`` baskets.

    ALG-5: take the triangles of the graph filtered at ``min_count`` as candidates, count each
    candidate in the baskets that hold at least three distinct items, keep the candidates that
    reach ``min_count`` and select the top ``k``. Counting costs O(B3 * C(m, 3)), where B3 is
    the number of baskets with at least three items.

    Args:
        graph: Co-occurrence graph built from the same ``baskets``.
        baskets: The baskets; repeats inside a basket count once.
        k: Largest number of combinations to return.
        min_count: Smallest number of baskets a combination must appear in; at least 1, since
            a triangle of the graph need not be in any basket as a whole.

    Returns:
        Up to ``k`` combinations, most common first, ties in name order.

    Raises:
        InvalidInputError: If ``k`` is negative or ``min_count`` is below 1.
    """
    require_min_weight(min_count, "min_count")
    counts = _count_in_baskets(triangle_candidates(graph, min_count), baskets)
    frequent = (
        ItemTriple(triple, together) for triple, together in counts.items() if together >= min_count
    )
    return top_k(frequent, k, _triple_rank)


def _count_in_baskets(
    candidates: set[Triple], baskets: Iterable[Iterable[str]]
) -> dict[Triple, int]:
    """Count the baskets that contain each candidate triple (ALG-5 step 3)."""
    counts = dict.fromkeys(candidates, 0)
    if not counts:
        return counts
    for basket in baskets:
        distinct = sorted(set(basket))
        if len(distinct) < TRIPLE_SIZE:
            continue
        for first, second, third in combinations(distinct, TRIPLE_SIZE):
            triple = (first, second, third)
            if triple in counts:
                counts[triple] += 1
    return counts


def _score_then_name(candidate: _Candidate) -> RankKey:
    return candidate[0], candidate[1]


def _edge_rank(edge: Edge) -> RankKey:
    return edge.weight, (edge.first, edge.second)


def _hub_rank(hub: HubItem) -> RankKey:
    return hub.weighted_degree, hub.item


def _triple_rank(triple: ItemTriple) -> RankKey:
    return triple.together, triple.items
