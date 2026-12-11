"""Timing experiments that check the stated complexity of the graph and the heap (FR-5.6, NFR-11).

The functions only measure and return result rows; saving them as CSV and drawing charts is
the job of the command-line ``benchmark`` subcommand. Inputs are generated from a fixed seed.

1. :func:`time_graph_build`: graph construction on 1, 2, 4 and 8 times as many synthetic
   baskets as the real data has, each multiple keeping the supplied basket-size distribution.
   Expected to grow about linearly, since basket sizes are bounded.
2. :func:`time_top_k`: :func:`~basket_analytics.algorithms.heap.top_k` against sorting
   everything, for 10^2 to 10^6 candidates and k = 10, with the peak extra memory of each.
3. :func:`time_pair_ranking`: building the graph and taking its k heaviest pairs, the
   in-memory counterpart of the SQL self-join Q08, which
   :mod:`basket_analytics.storage.sql_benchmark` times.

Times are the best of ``repeats`` runs measured with :func:`time.perf_counter`; peak memory is
measured with :mod:`tracemalloc` in a separate, untimed run because tracing slows code down.

Synthetic baskets (:func:`synthetic_baskets`) copy two things from the real data: how many
baskets have each size, and, when item weights are given, how often each item is bought (the
number of baskets holding it). The generator assumes that items are independent of each other
given the basket's size: each basket's items are drawn from the item frequencies alone. The
synthetic data therefore keep the popular items popular, but none of the real associations
between items; pairs that real customers buy together more often than their frequencies
suggest are no more frequent in the synthetic data than any other pair of equally popular items.
"""

import math
import random
import time
import tracemalloc
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate

from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge
from basket_analytics.algorithms.heap import RankKey, top_k
from basket_analytics.algorithms.recommend import top_pairs
from basket_analytics.exceptions import InvalidInputError

DEFAULT_SCALES = (1, 2, 4, 8)
DEFAULT_CANDIDATE_COUNTS = (10**2, 10**3, 10**4, 10**5, 10**6)
DEFAULT_TOP_K = 10
DEFAULT_REPEATS = 3
DEFAULT_SEED = 20261209

Candidate = tuple[float, str]
"""A synthetic top-k candidate: ``(score, name)``."""

ItemDraw = Callable[[random.Random, int], list[str]]
"""Draws the given number of distinct items for one basket."""


@dataclass(frozen=True)
class GraphBuildTiming:
    """One row of the graph-construction experiment.

    Attributes:
        scale: Multiple of the supplied basket-size distribution.
        baskets: Number of baskets built.
        weight_updates: Edge-weight increments performed, the sum of C(m, 2) over baskets.
        seconds: Best time to build the graph.
    """

    scale: int
    baskets: int
    weight_updates: int
    seconds: float


@dataclass(frozen=True)
class TopKTiming:
    """One row of the heap-versus-sort experiment.

    Attributes:
        candidates: Number of candidates n.
        k: Number of results kept.
        heap_seconds: Best time of :func:`top_k`.
        sort_seconds: Best time of sorting all candidates and slicing the first k.
        heap_peak_bytes: Peak memory allocated by :func:`top_k`.
        sort_peak_bytes: Peak memory allocated by sorting.
    """

    candidates: int
    k: int
    heap_seconds: float
    sort_seconds: float
    heap_peak_bytes: int
    sort_peak_bytes: int


@dataclass(frozen=True)
class PairRankingTiming:
    """One row of the experiment that compares the graph with the SQL self-join Q08.

    Attributes:
        baskets: Number of baskets the graph was built from.
        edges: Number of distinct item pairs, which are the edges of the graph.
        top: The k heaviest pairs, as :func:`~basket_analytics.algorithms.recommend.top_pairs`
            returns them.
        seconds: Best time to build the graph and take the k heaviest pairs.
    """

    baskets: int
    edges: int
    top: tuple[Edge, ...]
    seconds: float


def synthetic_baskets(
    size_distribution: Mapping[int, int],
    items: Sequence[str],
    scale: int,
    rng: random.Random,
    weights: Sequence[float] | None = None,
) -> list[list[str]]:
    """Generate baskets whose sizes follow ``size_distribution`` times ``scale``.

    Each basket holds distinct items. Without ``weights`` they are drawn uniformly from
    ``items``. With ``weights`` they are drawn without replacement with probability
    proportional to the weights: one at a time, each item not yet in the basket chosen with
    probability its weight divided by the total weight of those items. Baskets come out
    grouped by size, smallest first; the same ``rng`` state gives the same baskets.

    Args:
        size_distribution: Number of baskets of each size (distinct items) at scale 1.
        items: The item names to draw from.
        scale: Multiple of the distribution to generate; at least 1.
        rng: Source of randomness.
        weights: One positive weight per item, in the order of ``items``, such as the number
            of real baskets holding the item; ``None`` for uniform drawing.

    Raises:
        InvalidInputError: If a size is below 1 or above ``len(items)``, a count is negative,
            the scale is below 1, or ``weights`` does not give one positive, finite number
            for each item.
    """
    if scale < 1:
        raise InvalidInputError(f"Scale must be at least 1, got {scale}.")
    draw = _uniform_draw(items) if weights is None else _weighted_draw(items, weights)
    baskets: list[list[str]] = []
    for size, count in sorted(size_distribution.items()):
        if not 1 <= size <= len(items) or count < 0:
            raise InvalidInputError(
                f"Basket size {size} with count {count} is impossible for {len(items)} items."
            )
        baskets.extend(draw(rng, size) for _ in range(count * scale))
    return baskets


def time_graph_build(
    size_distribution: Mapping[int, int],
    items: Sequence[str],
    scales: Sequence[int] = DEFAULT_SCALES,
    *,
    seed: int = DEFAULT_SEED,
    repeats: int = DEFAULT_REPEATS,
    weights: Sequence[float] | None = None,
) -> list[GraphBuildTiming]:
    """Time :meth:`CooccurrenceGraph.from_baskets` on synthetic data at each scale.

    ``weights`` are passed to :func:`synthetic_baskets`: ``None`` draws items uniformly.

    Raises:
        InvalidInputError: If the distribution, a scale, ``repeats`` or the weights are
            impossible.
    """
    _check_repeats(repeats)
    rows: list[GraphBuildTiming] = []
    for scale in scales:
        rng = random.Random(seed)  # noqa: S311 - synthetic benchmark data, not cryptography
        baskets = synthetic_baskets(size_distribution, items, scale, rng, weights)

        def build(pool: list[list[str]] = baskets) -> object:
            return CooccurrenceGraph.from_baskets(pool)

        seconds = _best_time(build, repeats)
        updates = sum(len(basket) * (len(basket) - 1) // 2 for basket in baskets)
        rows.append(GraphBuildTiming(scale, len(baskets), updates, seconds))
    return rows


def time_top_k(
    candidate_counts: Sequence[int] = DEFAULT_CANDIDATE_COUNTS,
    k: int = DEFAULT_TOP_K,
    *,
    seed: int = DEFAULT_SEED,
    repeats: int = DEFAULT_REPEATS,
) -> list[TopKTiming]:
    """Time the bounded heap against a full sort for each number of candidates.

    Both methods receive the same random candidates and return the same k entries.

    Raises:
        InvalidInputError: If ``k`` is negative, a count is below 1 or ``repeats`` below 1.
    """
    _check_repeats(repeats)
    if k < 0:
        raise InvalidInputError(f"k (number of results) must be 0 or more, got {k}.")
    rows: list[TopKTiming] = []
    for count in candidate_counts:
        if count < 1:
            raise InvalidInputError(f"The number of candidates must be at least 1, got {count}.")
        rng = random.Random(seed)  # noqa: S311 - synthetic benchmark data, not cryptography
        candidates = [(rng.random(), f"item {index}") for index in range(count)]

        def by_heap(pool: list[Candidate] = candidates) -> object:
            return top_k(pool, k, _as_rank_key)

        def by_sort(pool: list[Candidate] = candidates) -> object:
            return sorted(pool, key=_descending)[:k]

        rows.append(
            TopKTiming(
                candidates=count,
                k=k,
                heap_seconds=_best_time(by_heap, repeats),
                sort_seconds=_best_time(by_sort, repeats),
                heap_peak_bytes=_peak_bytes(by_heap),
                sort_peak_bytes=_peak_bytes(by_sort),
            )
        )
    return rows


def time_pair_ranking(
    baskets: Sequence[Sequence[str]], k: int, *, repeats: int = DEFAULT_REPEATS
) -> PairRankingTiming:
    """Time building the graph from ``baskets`` and taking its ``k`` heaviest pairs.

    This is what answering "which items are bought together most often" costs in memory,
    starting from the baskets, against the SQL self-join Q08, which starts from the tables.
    The pairs and their count come from one more, untimed build.

    Raises:
        InvalidInputError: If ``k`` is negative, ``repeats`` is below 1 or a basket is empty.
    """
    _check_repeats(repeats)
    if k < 0:
        raise InvalidInputError(f"k (number of pairs) must be 0 or more, got {k}.")

    def rank() -> object:
        return top_pairs(CooccurrenceGraph.from_baskets(baskets), k)

    seconds = _best_time(rank, repeats)
    graph = CooccurrenceGraph.from_baskets(baskets)
    edges = sum(1 for _ in graph.edges())
    return PairRankingTiming(len(baskets), edges, tuple(top_pairs(graph, k)), seconds)


def _uniform_draw(items: Sequence[str]) -> ItemDraw:
    def draw(rng: random.Random, size: int) -> list[str]:
        return rng.sample(items, size)

    return draw


def _weighted_draw(items: Sequence[str], weights: Sequence[float]) -> ItemDraw:
    """Draw distinct items with probability proportional to ``weights``, one at a time.

    Each item is first drawn from all items, in O(log V) with the precomputed cumulative
    weights. Only if that hits an item already in the basket is the item drawn again from the
    remaining items alone, in O(V). Item i then comes out with probability
    ``w_i / W + (W_in / W) * w_i / W_rest = w_i / W_rest``: exactly its share of the weight
    not yet in the basket. With weights like the real item frequencies the second draw is
    rare; with extreme weights it bounds the work, which redrawing until a new item comes up
    would not.

    Raises:
        InvalidInputError: If there is not one positive, finite weight per item.
    """
    if len(weights) != len(items):
        raise InvalidInputError(f"Expected {len(items)} item weights, got {len(weights)}.")
    if not all(math.isfinite(weight) and weight > 0 for weight in weights):
        raise InvalidInputError("Every item weight must be a positive, finite number.")
    cumulative = list(accumulate(weights))

    def draw(rng: random.Random, size: int) -> list[str]:
        chosen: list[str] = []
        while len(chosen) < size:
            [item] = rng.choices(items, cum_weights=cumulative)
            if item in chosen:
                rest = [index for index, name in enumerate(items) if name not in chosen]
                [index] = rng.choices(rest, weights=[weights[index] for index in rest])
                item = items[index]
            chosen.append(item)
        return chosen

    return draw


def _as_rank_key(candidate: Candidate) -> RankKey:
    return candidate


def _descending(candidate: Candidate) -> tuple[float, str]:
    return -candidate[0], candidate[1]


def _check_repeats(repeats: int) -> None:
    if repeats < 1:
        raise InvalidInputError(f"Repeats must be at least 1, got {repeats}.")


def _best_time(action: Callable[[], object], repeats: int) -> float:
    """Return the shortest of ``repeats`` wall-clock timings of ``action``."""
    best = float("inf")
    for _ in range(repeats):
        start = time.perf_counter()
        action()
        best = min(best, time.perf_counter() - start)
    return best


def _peak_bytes(action: Callable[[], object]) -> int:
    """Return the peak memory allocated while ``action`` runs, leaving any outer trace running."""
    already_tracing = tracemalloc.is_tracing()
    if not already_tracing:
        tracemalloc.start()
    tracemalloc.reset_peak()
    baseline = tracemalloc.get_traced_memory()[0]
    try:
        action()
        return tracemalloc.get_traced_memory()[1] - baseline
    finally:
        if not already_tracing:
            tracemalloc.stop()
