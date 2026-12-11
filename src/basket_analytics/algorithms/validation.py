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
  shuffled mean and standard deviation, classified against the nominal ``|z| >= 2`` and against
  family-wise critical values (:mod:`basket_analytics.algorithms.familywise`) for two families:
  all pairs that occur, and pairs sharing at least the threshold number of baskets; with a
  family-wise adjusted p-value per direction in each family;
- the hypergeometric comparator of :mod:`basket_analytics.algorithms.significance` for the real
  data and for the first few shuffles.

One shuffle and rebuild costs O(n + sum of m squared) for n raw rows; R shuffles cost R times
that, plus O(R * E) time and memory for the family-wise thresholds and O(V squared) per
hypergeometric comparison.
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
    "shuffle_items",
    "z_score",
]

DEFAULT_REPETITIONS = 200
"""Number of shuffles R."""

MIN_REPETITIONS = MIN_LEAVE_ONE_OUT_SHUFFLES
"""The family-wise thresholds leave one shuffle out and still need a standard deviation."""

DEFAULT_SEED = 20261209
"""Seed of the shuffles, so that a run can be repeated exactly."""

DEFAULT_INDICATOR_MIN_COUNT = 30
"""The global indicators look at pairs sharing at least this many baskets."""

DEFAULT_COMPARATOR_REPETITIONS = 5
"""Shuffles on which the hypergeometric comparator is also run."""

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
            repetitions: Number of shuffles R; at least :data:`MIN_REPETITIONS`.
            seed: Seed of the shuffles; the same seed and rows give the same result.
            min_pair_count: Threshold of the global indicators and of the frequent-pair
                family; at least 1.
            alpha: False discovery rate of the hypergeometric comparator.
            comparator_repetitions: Number of shuffles (the first ones) on which the comparator
                also runs; 0 runs it on the real data only.

        Raises:
            InvalidInputError: If a setting is out of range.
        """
        if repetitions < MIN_REPETITIONS:
            raise InvalidInputError(f"At least {MIN_REPETITIONS} shuffles are needed.")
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
        """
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
    """Z-score and states of every pair that occurs in the real data, in pair order."""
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
                state=all_pairs.state(z),
                frequent_state=frequent_pairs.state(z) if in_family else None,
                adjusted_p=all_pairs.adjusted_p(z),
                frequent_adjusted_p=frequent_pairs.adjusted_p(z) if in_family else None,
            )
        )
    return tuple(result)
