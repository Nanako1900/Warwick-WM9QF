"""Family-wise thresholds for per-pair z-scores from the permutation maximum (docs/04 §7.4).

With thousands of pairs, some exceed the nominal ``|z| >= 2`` by chance alone, so that
threshold cannot decide whether one particular pair is real. The Westfall-Young "max-T" idea
gives a threshold for the whole family of pairs at once: under the null model, every shuffle is
a data set with no association, so the largest z-score in a shuffle shows how large the
largest z-score of a family gets by chance. The 95th percentile of those maxima over the
shuffles is the family-wise critical value for positive deviations, and the 5th percentile of
the per-shuffle minima the one for negative deviations.

Each shuffle's z-scores are taken against the mean and standard deviation of the *other*
shuffles (leave one out), so a shuffle is never compared with itself, just as the real data
are compared with shuffles that do not include them. A family is the set of pairs sharing at
least ``min_count`` baskets *in the data set at hand*, so the real data and every shuffle are
filtered in the same way.

Percentiles use the nearest-rank method, so a data set without association is called beyond
chance with probability about ``(R - rank + 1) / (R + 1)`` per direction: 11/201 = 5.5% for
R = 200, slightly above the nominal 5%.

A pass/fail state hides how close a pair is to the critical value, and for a pair near it the
state changes with R and the seed. Each pair therefore also gets a family-wise adjusted
p-value per direction (Westfall-Young): the share of shuffles whose extreme z-score in the
family is at least as extreme as the pair's, counted as ``(count + 1) / (R + 1)`` so that it
is never 0. :class:`AdjustedPVerdict` turns it into one of three wordings.

:class:`ShuffleWeights` stores every shuffle's edge weights compactly (two integer arrays per
shuffle), which costs O(R * E) memory and O(R * E) time for each family, where E is the number
of edges of a shuffle.
"""

# Postponed evaluation keeps ``array[int]`` for the type checker only: ``array.array`` cannot
# be subscripted at runtime before Python 3.12, and the project supports 3.11 (NFR-7).
from __future__ import annotations

import math
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from functools import cached_property

from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.exceptions import InvalidInputError

NOMINAL_Z = 2.0
"""``|z|`` at or above this is nominally unusual. Conventional and chosen by hand (§7.4)."""

FAMILY_WISE_LEVEL = 0.05
"""Chance that any pair of a family is called beyond chance when there is no association."""

MIN_SD_SHUFFLES = 2
"""A sample standard deviation needs at least two values."""

MIN_LEAVE_ONE_OUT_SHUFFLES = MIN_SD_SHUFFLES + 1
"""Leaving one shuffle out must still leave enough for a standard deviation."""

CLEAR_P_VALUE = 0.01
"""An adjusted p-value below this is called beyond chance. Chosen by hand, strict on purpose:
with R shuffles a p-value is only resolved to about ``1 / R``, and a call should not flip when
R or the seed changes."""

BORDERLINE_P_VALUE = 0.10
"""An adjusted p-value from :data:`CLEAR_P_VALUE` up to below this is borderline."""

_TYPECODE = "i"
"""C int (32 bits on every supported platform): pair indexes and weights stay far below 2**31."""


class SignificanceState(StrEnum):
    """How unusual a pair's basket count is under the null model."""

    WITHIN_CHANCE = "within chance"
    """``|z|`` is below the nominal threshold."""

    NOMINALLY_UNUSUAL = "nominally unusual"
    """Beyond the nominal threshold, but not beyond the family-wise critical value."""

    BEYOND_CHANCE = "beyond chance"
    """Beyond both the nominal threshold and the family-wise critical value."""


class AdjustedPVerdict(StrEnum):
    """What a family-wise adjusted p-value supports, in words."""

    BEYOND_CHANCE = "beyond chance"
    """Below :data:`CLEAR_P_VALUE`."""

    BORDERLINE = "borderline: not robust to the number of shuffles"
    """From :data:`CLEAR_P_VALUE` to below :data:`BORDERLINE_P_VALUE`."""

    WITHIN_CHANCE = "within chance"
    """:data:`BORDERLINE_P_VALUE` or more."""

    @classmethod
    def of(cls, p_value: float) -> AdjustedPVerdict:
        """The verdict for an adjusted p-value."""
        if p_value < CLEAR_P_VALUE:
            return cls.BEYOND_CHANCE
        if p_value < BORDERLINE_P_VALUE:
            return cls.BORDERLINE
        return cls.WITHIN_CHANCE


@dataclass(frozen=True)
class AdjustedPValues:
    """Family-wise adjusted p-values of one pair in one family, one per direction.

    Attributes:
        positive: ``(count + 1) / (R + 1)``, counting the shuffles whose largest z-score in the
            family is at least the pair's z-score. Small when the pair is bought together
            unusually often.
        negative: The same with the shuffles whose smallest z-score is at most the pair's.
            Small when the pair is bought together unusually rarely.
    """

    positive: float
    negative: float

    @property
    def smallest(self) -> float:
        """The smaller of the two directions."""
        return min(self.positive, self.negative)


@dataclass(frozen=True)
class FamilyThresholds:
    """Family-wise critical values for one family of pairs.

    Attributes:
        min_count: The family is the pairs sharing at least this many baskets.
        upper: Critical value for positive deviations: the 95th percentile (nearest rank) of
            the per-shuffle maxima. A pair is beyond chance above it.
        lower: Critical value for negative deviations: the 5th percentile (nearest rank) of
            the per-shuffle minima. A pair is beyond chance below it.
        maxima: Largest z-score of the family in each shuffle (-inf if the family is empty).
        minima: Smallest z-score of the family in each shuffle (+inf if the family is empty).
    """

    min_count: int
    upper: float
    lower: float
    maxima: tuple[float, ...]
    minima: tuple[float, ...]

    def state(self, z: float) -> SignificanceState:
        """Classify a z-score of a pair that belongs to this family."""
        if abs(z) < NOMINAL_Z:
            return SignificanceState.WITHIN_CHANCE
        if z > self.upper or z < self.lower:
            return SignificanceState.BEYOND_CHANCE
        return SignificanceState.NOMINALLY_UNUSUAL

    def adjusted_p(self, z: float) -> AdjustedPValues:
        """Family-wise adjusted p-values of a z-score of a pair in this family; O(log R).

        With no shuffles recorded, both are 1.
        """
        shuffles = len(self.maxima)
        at_least = shuffles - bisect_left(self._sorted_maxima, z)
        at_most = bisect_right(self._sorted_minima, z)
        return AdjustedPValues(
            positive=(at_least + 1) / (shuffles + 1), negative=(at_most + 1) / (shuffles + 1)
        )

    @cached_property
    def _sorted_maxima(self) -> list[float]:
        return sorted(self.maxima)

    @cached_property
    def _sorted_minima(self) -> list[float]:
        return sorted(self.minima)


class ShuffleWeights:
    """Every pair's basket count in every shuffle, and the statistics derived from them."""

    def __init__(self) -> None:
        """Start with no shuffles recorded."""
        self._index: dict[tuple[str, str], int] = {}
        self._sums: list[int] = []
        self._squares: list[int] = []
        self._shuffles: list[tuple[array[int], array[int]]] = []

    @property
    def count(self) -> int:
        """Number of shuffles recorded."""
        return len(self._shuffles)

    def add(self, graph: CooccurrenceGraph) -> None:
        """Record the edge weights of one shuffled graph; O(E)."""
        indexes: array[int] = array(_TYPECODE)
        weights: array[int] = array(_TYPECODE)
        for edge in graph.edges():
            index = self._index.setdefault((edge.first, edge.second), len(self._index))
            if index == len(self._sums):
                self._sums.append(0)
                self._squares.append(0)
            self._sums[index] += edge.weight
            self._squares[index] += edge.weight * edge.weight
            indexes.append(index)
            weights.append(edge.weight)
        self._shuffles.append((indexes, weights))

    def statistics(self, first: str, second: str) -> tuple[float, float]:
        """Mean and sample standard deviation of a pair's count over all shuffles.

        A pair that never occurs in a shuffle has mean and standard deviation 0.

        Raises:
            InvalidInputError: If fewer than two shuffles have been recorded.
        """
        if self.count < MIN_SD_SHUFFLES:
            raise InvalidInputError(f"A standard deviation needs {MIN_SD_SHUFFLES} shuffles.")
        index = self._index.get((first, second) if first < second else (second, first))
        if index is None:
            return 0.0, 0.0
        return _mean_and_sd(self._sums[index], self._squares[index], self.count)

    def thresholds(self, min_count: int, level: float = FAMILY_WISE_LEVEL) -> FamilyThresholds:
        """Family-wise critical values for the pairs sharing at least ``min_count`` baskets.

        O(R * E) for R shuffles of E edges, plus O(R log R) for the percentiles.

        Raises:
            InvalidInputError: If fewer than three shuffles have been recorded, ``min_count``
                is below 1, or ``level`` is not strictly between 0 and 1.
        """
        if min_count < 1:
            raise InvalidInputError(
                f"A family needs a minimum count of 1 or more, got {min_count}."
            )
        if self.count < MIN_LEAVE_ONE_OUT_SHUFFLES:
            raise InvalidInputError(
                f"Family-wise thresholds need at least {MIN_LEAVE_ONE_OUT_SHUFFLES} shuffles."
            )
        if not 0 < level < 1:
            raise InvalidInputError(f"The level must be strictly between 0 and 1, got {level}.")
        maxima: list[float] = []
        minima: list[float] = []
        for indexes, weights in self._shuffles:
            highest, lowest = self._extremes(indexes, weights, min_count)
            maxima.append(highest)
            minima.append(lowest)
        share = Fraction(level).limit_denominator()
        return FamilyThresholds(
            min_count=min_count,
            upper=nearest_rank(maxima, 1 - share),
            lower=nearest_rank(minima, share),
            maxima=tuple(maxima),
            minima=tuple(minima),
        )

    def _extremes(
        self, indexes: array[int], weights: array[int], min_count: int
    ) -> tuple[float, float]:
        """Largest and smallest leave-one-out z-score of one shuffle's family."""
        others = self.count - 1
        highest, lowest = -math.inf, math.inf
        for index, weight in zip(indexes, weights, strict=True):
            if weight < min_count:
                continue
            total = self._sums[index] - weight
            squares = self._squares[index] - weight * weight
            mean, sd = _mean_and_sd(total, squares, others)
            z = z_score(weight, mean, sd)
            highest, lowest = max(highest, z), min(lowest, z)
        return highest, lowest


def z_score(observed: int, mean: float, sd: float) -> float:
    """``(observed - mean) / sd``; with ``sd == 0``, 0.0 if equal to the mean, else +/- infinity."""
    if sd > 0:
        return (observed - mean) / sd
    if observed == mean:
        return 0.0
    return math.copysign(math.inf, observed - mean)


def nearest_rank(values: Sequence[float], share: Fraction) -> float:
    """The ``share`` quantile by the nearest-rank method: the ceil(share * n)-th smallest value.

    Raises:
        InvalidInputError: If there are no values.
    """
    if not values:
        raise InvalidInputError("A percentile needs at least one value.")
    rank = max(1, math.ceil(share * len(values)))
    return sorted(values)[rank - 1]


def _mean_and_sd(total: int, squares: int, count: int) -> tuple[float, float]:
    """Mean and sample standard deviation from a sum and a sum of squares of integers."""
    # count * squares - total**2 is an exact non-negative integer (Cauchy-Schwarz).
    variance = (count * squares - total * total) / (count * (count - 1))
    return total / count, math.sqrt(variance)
