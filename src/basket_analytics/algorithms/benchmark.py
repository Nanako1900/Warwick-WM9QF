"""Timing experiments that check the complexity claims of docs/04 §5 (FR-5.6, NFR-11).

The functions only measure and return result rows; saving them as CSV and drawing charts is
the job of the command-line ``benchmark`` subcommand. Inputs are generated from a fixed seed.

1. :func:`time_graph_build`: graph construction on synthetic baskets at 1x, 2x, 4x and 8x the
   size of the real data, using a supplied basket-size distribution. Expected to grow about
   linearly, since basket sizes are bounded.
2. :func:`time_top_k`: :func:`~basket_analytics.algorithms.heap.top_k` against sorting
   everything, for 10^2 to 10^6 candidates and k = 10, with the peak extra memory of each.

Times are the best of ``repeats`` runs measured with :func:`time.perf_counter`; peak memory is
measured with :mod:`tracemalloc` in a separate, untimed run because tracing slows code down.
"""

import random
import time
import tracemalloc
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.heap import RankKey, top_k
from basket_analytics.exceptions import InvalidInputError

DEFAULT_SCALES = (1, 2, 4, 8)
DEFAULT_CANDIDATE_COUNTS = (10**2, 10**3, 10**4, 10**5, 10**6)
DEFAULT_TOP_K = 10
DEFAULT_REPEATS = 3
DEFAULT_SEED = 20261209

Candidate = tuple[float, str]
"""A synthetic top-k candidate: ``(score, name)``."""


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


def synthetic_baskets(
    size_distribution: Mapping[int, int], items: Sequence[str], scale: int, rng: random.Random
) -> list[list[str]]:
    """Generate baskets whose sizes follow ``size_distribution`` times ``scale``.

    Each basket holds distinct items drawn uniformly from ``items``.

    Args:
        size_distribution: Number of baskets of each size (distinct items) at scale 1.
        items: The item names to draw from.
        scale: Multiple of the distribution to generate; at least 1.
        rng: Source of randomness.

    Raises:
        InvalidInputError: If a size is below 1 or above ``len(items)``, a count is negative,
            or the scale is below 1.
    """
    if scale < 1:
        raise InvalidInputError(f"Scale must be at least 1, got {scale}.")
    baskets: list[list[str]] = []
    for size, count in sorted(size_distribution.items()):
        if not 1 <= size <= len(items) or count < 0:
            raise InvalidInputError(
                f"Basket size {size} with count {count} is impossible for {len(items)} items."
            )
        baskets.extend(rng.sample(items, size) for _ in range(count * scale))
    return baskets


def time_graph_build(
    size_distribution: Mapping[int, int],
    items: Sequence[str],
    scales: Sequence[int] = DEFAULT_SCALES,
    *,
    seed: int = DEFAULT_SEED,
    repeats: int = DEFAULT_REPEATS,
) -> list[GraphBuildTiming]:
    """Time :meth:`CooccurrenceGraph.from_baskets` on synthetic data at each scale.

    Raises:
        InvalidInputError: If the distribution, a scale or ``repeats`` is impossible.
    """
    _check_repeats(repeats)
    rows: list[GraphBuildTiming] = []
    for scale in scales:
        rng = random.Random(seed)  # noqa: S311 - synthetic benchmark data, not cryptography
        baskets = synthetic_baskets(size_distribution, items, scale, rng)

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
