"""Permutation null model for the observed associations (docs/04 §7, FR-4.13).

Are the associations in the real data more than chance?

The item column of the raw ``(basket key, item)`` rows is shuffled with a seeded
:class:`random.Random`. Every basket keeps its number of raw rows and every item its number of
raw rows; only which item sits in which basket changes. Each shuffled table is grouped into
baskets exactly like the real one (an item repeated inside a basket counts once) and turned
into a co-occurrence graph. Any association left in a shuffled graph comes only from item
popularity and basket sizes, not from customers' choices. Repeating this R times gives the
distribution of each measure under pure chance.

The result holds:

- three global indicators (docs/04 §7.2) for the real data and for each shuffle, and the
  percentile position of the real value among the shuffled ones;
- for every pair that occurs in the real data, a z-score of its basket count against the
  shuffled mean and standard deviation, and a flag for ``|z| < 2`` ("within chance", §7.4);
- the hypergeometric comparator of §7.3 for the real data and for the first few shuffles.

One shuffle and rebuild costs O(n + sum of m squared) for n raw rows; R shuffles cost R times
that, plus O(V squared) per hypergeometric comparison.
"""

import math
import random
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property

from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.metrics import LiftMetric
from basket_analytics.algorithms.significance import (
    DEFAULT_ALPHA,
    HypergeometricComparison,
    hypergeometric_comparison,
)
from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError

DEFAULT_REPETITIONS = 200
"""Number of shuffles R (docs/04 §7.1)."""

MIN_REPETITIONS = 2
"""A standard deviation needs at least two shuffles."""

DEFAULT_SEED = 20261209
"""Seed of the shuffles, so that a run can be repeated exactly."""

DEFAULT_INDICATOR_MIN_COUNT = 30
"""The global indicators look at pairs sharing at least this many baskets (docs/04 §7.2)."""

DEFAULT_COMPARATOR_REPETITIONS = 5
"""Shuffles on which the hypergeometric comparator is also run (docs/04 §7.3 used 5)."""

Z_THRESHOLD = 2.0
"""A pair with ``|z|`` below this is "within chance". Conventional and chosen by hand (§7.4)."""

LOWER_PERCENTILE = 2.5
"""Lower edge of the band of shuffle percentiles counted as "within chance"."""

UPPER_PERCENTILE = 97.5
"""Upper edge of the band of shuffle percentiles counted as "within chance"."""

PERCENT = 100.0

PAIRS = "pairs"
LIFT_ABOVE_ONE = "lift_above_one"
MAX_LIFT = "max_lift"
INDICATOR_NAMES = (PAIRS, LIFT_ABOVE_ONE, MAX_LIFT)
"""Names of the three global indicators, in the order they are reported."""

RawRow = tuple[str, str]
"""One raw data row: ``(basket key, item name)``. Use the member number as the key for the
member-level scope (FR-4.15)."""

_LIFT = LiftMetric()


@dataclass(frozen=True)
class GlobalIndicators:
    """The three global indicators of docs/04 §7.2 for one graph.

    Attributes:
        pairs: Pairs sharing at least the threshold number of baskets.
        lift_above_one: How many of those pairs have a lift above 1.
        max_lift: The largest lift among those pairs; 0.0 if there are none.
    """

    pairs: int
    lift_above_one: int
    max_lift: float


@dataclass(frozen=True)
class IndicatorComparison:
    """One global indicator for the real data set against its shuffled distribution.

    Attributes:
        name: One of :data:`INDICATOR_NAMES`.
        observed: Value for the real data.
        shuffled: Value for each shuffle, in shuffle order.
        percentile: Position of ``observed`` among ``shuffled``, from 0 to 100.
    """

    name: str
    observed: float
    shuffled: tuple[float, ...]
    percentile: float

    @property
    def within_chance(self) -> bool:
        """Whether the percentile is within :data:`LOWER_PERCENTILE` to :data:`UPPER_PERCENTILE`."""
        return LOWER_PERCENTILE <= self.percentile <= UPPER_PERCENTILE


@dataclass(frozen=True)
class PairDeviation:
    """How far one pair's basket count lies from its shuffled distribution (docs/04 §7.4).

    Attributes:
        first: The alphabetically earlier item.
        second: The alphabetically later item.
        observed: Baskets containing both items in the real data.
        shuffled_mean: Mean of that count over the shuffles.
        shuffled_sd: Sample standard deviation (n - 1) of that count over the shuffles.
        z_score: ``(observed - shuffled_mean) / shuffled_sd``; see :func:`z_score`.
    """

    first: str
    second: str
    observed: int
    shuffled_mean: float
    shuffled_sd: float
    z_score: float

    @property
    def within_chance(self) -> bool:
        """Whether ``|z|`` is below :data:`Z_THRESHOLD`."""
        return abs(self.z_score) < Z_THRESHOLD


@dataclass(frozen=True)
class SignificantCounts:
    """How many pairs the hypergeometric comparator selected in one graph."""

    positive: int
    negative: int


@dataclass(frozen=True)
class ValidationResult:
    """Everything one run of :class:`AssociationValidator` found.

    Attributes:
        repetitions: Number of shuffles (R).
        seed: Seed of the shuffles.
        min_pair_count: Threshold of the global indicators.
        observed: Global indicators of the real data.
        shuffled: Global indicators of each shuffle.
        comparisons: The three indicators compared, in :data:`INDICATOR_NAMES` order.
        pair_deviations: One entry per pair that occurs in the real data, in pair order.
        comparator: Hypergeometric comparison of the real data.
        shuffled_significant: Comparator counts for each of the first shuffles.
    """

    repetitions: int
    seed: int
    min_pair_count: int
    observed: GlobalIndicators
    shuffled: tuple[GlobalIndicators, ...]
    comparisons: tuple[IndicatorComparison, ...]
    pair_deviations: tuple[PairDeviation, ...]
    comparator: HypergeometricComparison
    shuffled_significant: tuple[SignificantCounts, ...]

    def deviation(self, first: str, second: str) -> PairDeviation:
        """Return the deviation of a pair, in either order.

        Raises:
            RecordNotFoundError: If the two items never share a basket in the real data.
        """
        pair = (first, second) if first < second else (second, first)
        found = self._deviation_index.get(pair)
        if found is None:
            raise RecordNotFoundError(f"Items {first!r} and {second!r} never share a basket.")
        return found

    @cached_property
    def _deviation_index(self) -> dict[tuple[str, str], PairDeviation]:
        return {(d.first, d.second): d for d in self.pair_deviations}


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
    """Compute the three indicators of docs/04 §7.2 over edges of at least ``min_pair_count``."""
    total = graph.basket_count
    lifts = [
        _LIFT.score(
            edge.weight, graph.item_baskets(edge.first), graph.item_baskets(edge.second), total
        )
        for edge in graph.edges(min_pair_count)
    ]
    return GlobalIndicators(len(lifts), sum(lift > 1 for lift in lifts), max(lifts, default=0.0))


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


def z_score(observed: int, mean: float, sd: float) -> float:
    """``(observed - mean) / sd``; with ``sd == 0``, 0.0 if equal to the mean, else +/- infinity."""
    if sd > 0:
        return (observed - mean) / sd
    if observed == mean:
        return 0.0
    return math.copysign(math.inf, observed - mean)


class AssociationValidator:
    """Runs the permutation null model of docs/04 §7 on raw rows."""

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
            min_pair_count: Threshold of the global indicators; at least 1.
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
            rows: Raw ``(basket key, item)`` rows, one per row of the source data; an item
                bought twice in a basket appears twice.

        Returns:
            Indicators, comparisons, per-pair deviations and comparator results.
        """
        observed_graph = graph_from_rows(rows)
        weights = _PairWeights(observed_graph)
        rng = random.Random(self._seed)  # noqa: S311 - a simulation, not cryptography
        shuffled: list[GlobalIndicators] = []
        significant: list[SignificantCounts] = []
        for repetition in range(self._repetitions):
            graph = graph_from_rows(shuffle_items(rows, rng))
            shuffled.append(global_indicators(graph, self._min_pair_count))
            weights.add(graph)
            if repetition < self._comparator_repetitions:
                comparison = hypergeometric_comparison(graph, self._alpha)
                significant.append(
                    SignificantCounts(comparison.positive_count, comparison.negative_count)
                )
        observed = global_indicators(observed_graph, self._min_pair_count)
        return ValidationResult(
            repetitions=self._repetitions,
            seed=self._seed,
            min_pair_count=self._min_pair_count,
            observed=observed,
            shuffled=tuple(shuffled),
            comparisons=_compare(observed, shuffled),
            pair_deviations=weights.deviations(),
            comparator=hypergeometric_comparison(observed_graph, self._alpha),
            shuffled_significant=tuple(significant),
        )


_INDICATORS: tuple[tuple[str, Callable[[GlobalIndicators], float]], ...] = (
    (PAIRS, lambda indicators: indicators.pairs),
    (LIFT_ABOVE_ONE, lambda indicators: indicators.lift_above_one),
    (MAX_LIFT, lambda indicators: indicators.max_lift),
)


def _compare(
    observed: GlobalIndicators, shuffled: Sequence[GlobalIndicators]
) -> tuple[IndicatorComparison, ...]:
    comparisons: list[IndicatorComparison] = []
    for name, value_of in _INDICATORS:
        values = tuple(value_of(indicators) for indicators in shuffled)
        observed_value = value_of(observed)
        percentile = percentile_position(observed_value, values)
        comparisons.append(IndicatorComparison(name, observed_value, values, percentile))
    return tuple(comparisons)


class _PairWeights:
    """Running sums of each real pair's basket count over the shuffles."""

    def __init__(self, observed: CooccurrenceGraph) -> None:
        self._pairs = sorted((edge.first, edge.second, edge.weight) for edge in observed.edges())
        self._sums = [0] * len(self._pairs)
        self._squares = [0] * len(self._pairs)
        self._count = 0

    def add(self, graph: CooccurrenceGraph) -> None:
        """Record the pairs' basket counts in one shuffled graph."""
        self._count += 1
        for index, (first, second, _) in enumerate(self._pairs):
            weight = graph.weight(first, second)
            self._sums[index] += weight
            self._squares[index] += weight * weight

    def deviations(self) -> tuple[PairDeviation, ...]:
        """Mean, sample standard deviation and z-score of every pair (needs two shuffles)."""
        count = self._count
        result: list[PairDeviation] = []
        for (first, second, observed), total, squares in zip(
            self._pairs, self._sums, self._squares, strict=True
        ):
            mean = total / count
            # count * squares - total**2 is an exact non-negative integer (Cauchy-Schwarz).
            sd = math.sqrt((count * squares - total * total) / (count * (count - 1)))
            result.append(
                PairDeviation(first, second, observed, mean, sd, z_score(observed, mean, sd))
            )
        return tuple(result)
