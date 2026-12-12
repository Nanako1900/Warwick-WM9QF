"""Permutation null model for the observed associations (FR-4.13).

Are the associations in the real data more than chance?

The item column of the raw ``(basket key, item)`` rows is shuffled with a seeded
:class:`random.Random`. The rows are first put in a canonical order (by basket key, then item
name), so the same seed gives the same result whatever order the rows arrive in: read from the
CSV file or from the database. Every basket keeps its number of raw rows and every item its
number of raw rows; only which item sits in which basket changes. Each shuffled table is grouped
into baskets exactly like the real one (an item repeated inside a basket counts once) and turned
into a co-occurrence graph. Any association left in a shuffled graph comes only from item
popularity and basket sizes, not from customers' choices. Repeating this R times gives the
distribution of each measure under pure chance.

The result (:class:`~basket_analytics.algorithms.validation_results.ValidationResult`) holds:

- three global indicators (frequent pairs, how many of them have a lift above 1, the largest
  lift) and five basket-composition measures for the real data and for each shuffle, with the
  percentile position of the real value among the shuffled ones;
- for every pair that occurs in the real data, a z-score of its basket count against the
  shuffled mean and standard deviation, and a family-wise adjusted p-value per direction
  (:mod:`basket_analytics.algorithms.familywise`) in each of two families: all pairs that
  occur, and pairs sharing at least the threshold number of baskets; with the family-wise
  critical values of both;
- the hypergeometric comparator of :mod:`basket_analytics.algorithms.significance` for the real
  data and for the first few shuffles.

One shuffle and rebuild costs O(n + sum of m squared) for n raw rows; R shuffles cost R times
that, plus O(R * E) time and memory for the family-wise thresholds and O(V squared) per
hypergeometric comparison. :data:`MAX_REPETITIONS`, :data:`MAX_SHUFFLED_ROWS` and
:data:`MAX_TOTAL_SHUFFLED_ROWS` keep a run within a few minutes; their docstrings give the
measurements.
"""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from basket_analytics.algorithms.familywise import (
    MIN_LEAVE_ONE_OUT_SHUFFLES,
    FamilyThresholds,
    ShuffleWeights,
    z_score,
)
from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.metrics import LiftMetric
from basket_analytics.algorithms.significance import DEFAULT_ALPHA, hypergeometric_comparison
from basket_analytics.algorithms.validation_results import (
    LOWER_PERCENTILE,
    UPPER_PERCENTILE,
    Z_THRESHOLD,
    BasketComposition,
    GlobalIndicators,
    IndicatorComparison,
    PairDeviation,
    SignificantCounts,
    ValidationResult,
)
from basket_analytics.exceptions import InvalidInputError

__all__ = [
    "COMPOSITION_NAMES",
    "INDICATOR_NAMES",
    "LOWER_PERCENTILE",
    "MAX_REPETITIONS",
    "MAX_SHUFFLED_ROWS",
    "MAX_TOTAL_SHUFFLED_ROWS",
    "MIN_REPETITIONS",
    "UPPER_PERCENTILE",
    "Z_THRESHOLD",
    "AssociationValidator",
    "BasketComposition",
    "GlobalIndicators",
    "IndicatorComparison",
    "PairDeviation",
    "RawRow",
    "SignificantCounts",
    "ValidationResult",
    "basket_composition",
    "global_indicators",
    "graph_from_rows",
    "percentile_position",
    "require_shuffle_size",
    "shuffle_items",
    "z_score",
]

DEFAULT_REPETITIONS = 200
"""Number of shuffles R."""

MIN_REPETITIONS = MIN_LEAVE_ONE_OUT_SHUFFLES
"""The family-wise thresholds leave one shuffle out and still need a standard deviation."""

MAX_REPETITIONS = 2_000
"""Most shuffles R. Every shuffle adds the same work, so this bounds the time on data of a
given size: on the real data 1,000 shuffles took 31 s by basket and 49 s by member
(measurements under :data:`MAX_TOTAL_SHUFFLED_ROWS`), so 2,000 take under two minutes. More
would not change a verdict: an adjusted p-value is resolved to ``1 / (R + 1)``, far below the
0.01 that separates the verdicts."""

DEFAULT_SEED = 20261209
"""Seed of the shuffles, so that a run can be repeated exactly."""

DEFAULT_INDICATOR_MIN_COUNT = 30
"""The global indicators look at pairs sharing at least this many baskets."""

DEFAULT_COMPARATOR_REPETITIONS = 5
"""Shuffles on which the hypergeometric comparator is also run."""

MAX_SHUFFLED_ROWS = 500_000
"""Most raw rows the null model shuffles, about 13 times the real data's 38,765.

Each shuffle copies the rows and builds a graph from them, so the memory a run starts with
and the time of each shuffle grow with the rows. At this limit the process peaked at 125 to
201 MB with 3 shuffles, depending on how the rows fall into baskets (measurements under
:data:`MAX_TOTAL_SHUFFLED_ROWS`). Above it the validation is refused at once."""

MAX_TOTAL_SHUFFLED_ROWS = 100_000_000
"""Most rows shuffled over a whole run: the raw rows times the shuffles R.

A run's time is about R times the time of one shuffle, which grows with the rows, so this
product bounds it: the real data may have 2,000 shuffles, data at :data:`MAX_SHUFFLED_ROWS`
200. What grows with R is small: the shuffles' pair counts, kept as two arrays of 4-byte
integers per shuffle with at most one entry per pair of items (C(167, 2) = 13,861 for the real
items), and a few figures per shuffle.

Measured on the development machine (Apple M4 Pro, Python 3.12, 2026-12-12) on copies of the
real data with its 167 items, as time per shuffle and peak memory of the process:

- the real data, 38,765 rows, R = 1,000: 31 s and 100 MB by basket, 49 s and 140 MB by member;
- 500,000 rows in baskets of the real sizes under new keys: 0.44 s; 201, 208 and 217 MB at
  R = 3, 30 and 100, about 0.15 MB per shuffle;
- 500,000 rows from the real lines with their quantities raised about 13 times, so that
  shuffled baskets hold many more items: 0.88 s by basket (146, 149 and 160 MB at R = 3, 30
  and 100) and 1.1 s by member;
- at this limit, 500,000 such rows by member and R = 200: 223 s, peak 153 MB.

1,000 shuffles of 500,000 rows would take 7 to 19 minutes, in under 0.4 GB. The figures hold
for a few hundred items. Data with thousands of distinct items need far more memory than these
limits bound: the hypergeometric comparator tests every pair of items, and each shuffle keeps
more pairs. With the 500,000 rows above spread over 2,171 items, R = 3 took 10 s per shuffle
and peaked at 1.7 GB, R = 10 at 1.9 GB."""

PERCENT = 100.0

INDICATOR_NAMES = ("pairs", "lift_above_one", "max_lift")
"""Names of the three global indicators, in the order they are reported."""

COMPOSITION_NAMES = (
    "distinct_lines",
    "edge_weight",
    "merged_duplicates",
    "edges",
    "frequent_pair_weight",
)
"""Names of the basket-composition measures, in the order they are reported."""

RawRow = tuple[str, str]
"""One raw data row: ``(basket key, item name)``. Use the member number as the key for the
member-level scope (FR-4.15)."""

_LIFT = LiftMetric()


def shuffle_items(rows: Sequence[RawRow], rng: random.Random) -> list[RawRow]:
    """Return a copy of ``rows`` with the item column randomly permuted; O(n).

    Every basket key keeps its number of rows and every item its number of rows. The input
    is not modified.
    """
    items = [item for _, item in rows]
    rng.shuffle(items)
    return [(key, item) for (key, _), item in zip(rows, items, strict=True)]


def require_shuffle_size(rows: int, repetitions: int) -> None:
    """Refuse ``rows`` raw rows that R = ``repetitions`` shuffles could not handle in time.

    Raises:
        InvalidInputError: If ``rows`` is above :data:`MAX_SHUFFLED_ROWS`, or ``rows`` times
            ``repetitions`` above :data:`MAX_TOTAL_SHUFFLED_ROWS`.
    """
    if rows > MAX_SHUFFLED_ROWS:
        raise InvalidInputError(
            f"The data have {rows:,} raw rows (the sum of all quantities), but the null model "
            f"shuffles at most {MAX_SHUFFLED_ROWS:,}, to stay within memory and time. Lower the "
            "largest quantities on the Manage page, or load a smaller dataset."
        )
    if rows * repetitions > MAX_TOTAL_SHUFFLED_ROWS:
        raise InvalidInputError(
            f"The data have {rows:,} raw rows (the sum of all quantities); {repetitions:,} "
            f"shuffles of them would shuffle {rows * repetitions:,} rows in all, but the null "
            f"model shuffles at most {MAX_TOTAL_SHUFFLED_ROWS:,}, to finish within a few "
            f"minutes. Set validation.shuffles in config.toml to at most "
            f"{MAX_TOTAL_SHUFFLED_ROWS // rows:,} shuffles, or lower the largest quantities on "
            "the Manage page."
        )


def graph_from_rows(rows: Iterable[RawRow]) -> CooccurrenceGraph:
    """Group raw rows into baskets by key (repeats count once) and build the graph."""
    baskets: dict[str, set[str]] = {}
    for key, item in rows:
        baskets.setdefault(key, set()).add(item)
    return CooccurrenceGraph.from_baskets(baskets.values())


def global_indicators(graph: CooccurrenceGraph, min_pair_count: int) -> GlobalIndicators:
    """Compute the three global indicators over edges of at least ``min_pair_count``."""
    total = graph.basket_count
    lifts = [
        _LIFT.score(
            edge.weight, graph.item_baskets(edge.first), graph.item_baskets(edge.second), total
        )
        for edge in graph.edges(min_pair_count)
    ]
    return GlobalIndicators(len(lifts), sum(lift > 1 for lift in lifts), max(lifts, default=0.0))


def basket_composition(
    graph: CooccurrenceGraph, raw_rows: int, min_pair_count: int
) -> BasketComposition:
    """Measure how ``raw_rows`` rows fell into the baskets and pairs of ``graph``; O(V + E)."""
    distinct_lines = sum(graph.item_baskets(item) for item in graph)
    weights = [edge.weight for edge in graph.edges()]
    return BasketComposition(
        distinct_lines=distinct_lines,
        edge_weight=sum(weights),
        merged_duplicates=raw_rows - distinct_lines,
        edges=len(weights),
        frequent_pair_weight=sum(weight for weight in weights if weight >= min_pair_count),
    )


def percentile_position(observed: float, shuffled: Sequence[float]) -> float:
    """Percentage of shuffled values below ``observed``, counting ties as half (0 to 100).

    Raises:
        InvalidInputError: If there are no shuffled values.
    """
    if not shuffled:
        raise InvalidInputError("At least one shuffled value is needed.")
    below = sum(value < observed for value in shuffled)
    ties = sum(value == observed for value in shuffled)
    return PERCENT * (below + ties / 2) / len(shuffled)


@dataclass
class _ShuffleRun:
    """What the shuffles produced, collected while they run."""

    indicators: list[GlobalIndicators] = field(default_factory=list[GlobalIndicators])
    compositions: list[BasketComposition] = field(default_factory=list[BasketComposition])
    significant: list[SignificantCounts] = field(default_factory=list[SignificantCounts])
    weights: ShuffleWeights = field(default_factory=ShuffleWeights)


class AssociationValidator:
    """Runs the permutation null model on raw rows."""

    def __init__(
        self,
        repetitions: int = DEFAULT_REPETITIONS,
        seed: int = DEFAULT_SEED,
        min_pair_count: int = DEFAULT_INDICATOR_MIN_COUNT,
        alpha: float = DEFAULT_ALPHA,
        comparator_repetitions: int = DEFAULT_COMPARATOR_REPETITIONS,
    ) -> None:
        """Create a validator.

        Args:
            repetitions: Number of shuffles R, from :data:`MIN_REPETITIONS` to
                :data:`MAX_REPETITIONS`.
            seed: Seed of the shuffles; the same seed and rows give the same result.
            min_pair_count: Threshold of the global indicators and of the frequent-pair
                family; at least 1.
            alpha: False discovery rate of the hypergeometric comparator.
            comparator_repetitions: Number of shuffles (the first ones) on which the comparator
                also runs; 0 runs it on the real data only.

        Raises:
            InvalidInputError: If a setting is out of range.
        """
        if not MIN_REPETITIONS <= repetitions <= MAX_REPETITIONS:
            raise InvalidInputError(
                f"The null model needs from {MIN_REPETITIONS} to {MAX_REPETITIONS:,} shuffles, "
                f"got {repetitions:,}."
            )
        if min_pair_count < 1:
            raise InvalidInputError("The minimum pair count must be at least 1.")
        if not 0 < alpha < 1:
            raise InvalidInputError(f"alpha must be strictly between 0 and 1, got {alpha}.")
        if comparator_repetitions < 0:
            raise InvalidInputError("The number of comparator shuffles must be 0 or more.")
        self._repetitions = repetitions
        self._seed = seed
        self._min_pair_count = min_pair_count
        self._alpha = alpha
        self._comparator_repetitions = comparator_repetitions

    def validate(self, rows: Sequence[RawRow]) -> ValidationResult:
        """Compare the real rows with R shuffles of their item column.

        Args:
            rows: Raw ``(basket key, item)`` rows, one per row of the source data, in any
                order; an item bought twice in a basket appears twice.

        Returns:
            Indicators, composition, per-pair deviations, thresholds and comparator results.

        Raises:
            InvalidInputError: If there are more rows than :func:`require_shuffle_size`
                allows for R shuffles.
        """
        require_shuffle_size(len(rows), self._repetitions)
        rows = sorted(rows)  # canonical order: the shuffles must not depend on storage order
        observed_graph = graph_from_rows(rows)
        run = self._run_shuffles(rows)
        all_pairs = run.weights.thresholds(1)
        frequent_pairs = run.weights.thresholds(self._min_pair_count)
        observed = global_indicators(observed_graph, self._min_pair_count)
        composition = basket_composition(observed_graph, len(rows), self._min_pair_count)
        return ValidationResult(
            repetitions=self._repetitions,
            seed=self._seed,
            min_pair_count=self._min_pair_count,
            observed=observed,
            shuffled=tuple(run.indicators),
            comparisons=_compare(
                observed.values(), [i.values() for i in run.indicators], INDICATOR_NAMES
            ),
            composition=_compare(
                composition.values(), [c.values() for c in run.compositions], COMPOSITION_NAMES
            ),
            all_pairs=all_pairs,
            frequent_pairs=frequent_pairs,
            pair_deviations=_deviations(observed_graph, run.weights, all_pairs, frequent_pairs),
            comparator=hypergeometric_comparison(observed_graph, self._alpha),
            shuffled_significant=tuple(run.significant),
        )

    def _run_shuffles(self, rows: Sequence[RawRow]) -> _ShuffleRun:
        """Shuffle, rebuild and measure R times from the seed."""
        rng = random.Random(self._seed)  # noqa: S311 - a simulation, not cryptography
        run = _ShuffleRun()
        for repetition in range(self._repetitions):
            graph = graph_from_rows(shuffle_items(rows, rng))
            run.indicators.append(global_indicators(graph, self._min_pair_count))
            run.compositions.append(basket_composition(graph, len(rows), self._min_pair_count))
            run.weights.add(graph)
            if repetition < self._comparator_repetitions:
                comparison = hypergeometric_comparison(graph, self._alpha)
                run.significant.append(
                    SignificantCounts(comparison.positive_count, comparison.negative_count)
                )
        return run


def _compare(
    observed: tuple[float, ...], shuffled: Sequence[tuple[float, ...]], names: Sequence[str]
) -> tuple[IndicatorComparison, ...]:
    """Compare each measure, given as parallel tuples of values in ``names`` order."""
    comparisons: list[IndicatorComparison] = []
    for position, name in enumerate(names):
        values = tuple(measures[position] for measures in shuffled)
        percentile = percentile_position(observed[position], values)
        comparisons.append(IndicatorComparison(name, observed[position], values, percentile))
    return tuple(comparisons)


def _deviations(
    observed: CooccurrenceGraph,
    weights: ShuffleWeights,
    all_pairs: FamilyThresholds,
    frequent_pairs: FamilyThresholds,
) -> tuple[PairDeviation, ...]:
    """Z-score and adjusted p-values of every pair that occurs in the real data, in pair order."""
    result: list[PairDeviation] = []
    for edge in sorted(observed.edges(), key=lambda edge: (edge.first, edge.second)):
        mean, sd = weights.statistics(edge.first, edge.second)
        z = z_score(edge.weight, mean, sd)
        in_family = edge.weight >= frequent_pairs.min_count
        result.append(
            PairDeviation(
                first=edge.first,
                second=edge.second,
                observed=edge.weight,
                shuffled_mean=mean,
                shuffled_sd=sd,
                z_score=z,
                adjusted_p=all_pairs.adjusted_p(z),
                frequent_adjusted_p=frequent_pairs.adjusted_p(z) if in_family else None,
            )
        )
    return tuple(result)
