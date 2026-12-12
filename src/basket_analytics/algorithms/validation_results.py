"""Result types of the permutation null model.

Kept apart from :mod:`basket_analytics.algorithms.validation`, which computes them, so each
module stays small. Every type is a frozen dataclass.
"""

import statistics
from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from basket_analytics.algorithms.familywise import (
    NOMINAL_Z,
    AdjustedPValues,
    AdjustedPVerdict,
    FamilyThresholds,
)
from basket_analytics.algorithms.significance import HypergeometricComparison
from basket_analytics.exceptions import RecordNotFoundError

Z_THRESHOLD = NOMINAL_Z
"""A pair with ``|z|`` below this is within chance taken alone, before allowing for the many
pairs compared. Conventional and chosen by hand; the verdicts come from adjusted p-values."""

LOWER_PERCENTILE = 2.5
"""Lower edge of the band of shuffle percentiles counted as "within chance"."""

UPPER_PERCENTILE = 97.5
"""Upper edge of the band of shuffle percentiles counted as "within chance"."""


@dataclass(frozen=True)
class GlobalIndicators:
    """The three global indicators of one graph.

    Attributes:
        pairs: Pairs sharing at least the threshold number of baskets.
        lift_above_one: How many of those pairs have a lift above 1.
        max_lift: The largest lift among those pairs; 0.0 if there are none.
    """

    pairs: int
    lift_above_one: int
    max_lift: float

    def values(self) -> tuple[float, ...]:
        """The three indicators in declaration order."""
        return float(self.pairs), float(self.lift_above_one), self.max_lift


@dataclass(frozen=True)
class BasketComposition:
    """How the rows of one data set fall into baskets and pairs.

    Attributes:
        distinct_lines: (basket, item) combinations, i.e. rows after repeats are merged.
        edge_weight: Sum of all edge weights, the number of (basket, pair) combinations.
        merged_duplicates: Rows that repeat an item already in the same basket.
        edges: Pairs sharing at least one basket.
        frequent_pair_weight: Sum of the weights of the pairs sharing at least the threshold
            number of baskets.
    """

    distinct_lines: int
    edge_weight: int
    merged_duplicates: int
    edges: int
    frequent_pair_weight: int

    def values(self) -> tuple[float, ...]:
        """The five measures in declaration order."""
        return (
            float(self.distinct_lines),
            float(self.edge_weight),
            float(self.merged_duplicates),
            float(self.edges),
            float(self.frequent_pair_weight),
        )


@dataclass(frozen=True)
class IndicatorComparison:
    """One measure of the real data set against its distribution over the shuffles.

    Attributes:
        name: Name of the measure.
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

    @property
    def shuffled_min(self) -> float:
        """Smallest shuffled value."""
        return min(self.shuffled)

    @property
    def shuffled_mean(self) -> float:
        """Mean of the shuffled values."""
        return statistics.fmean(self.shuffled)

    @property
    def shuffled_max(self) -> float:
        """Largest shuffled value."""
        return max(self.shuffled)


@dataclass(frozen=True)
class PairDeviation:
    """How far one pair's basket count lies from its shuffled distribution.

    Attributes:
        first: The alphabetically earlier item.
        second: The alphabetically later item.
        observed: Baskets containing both items in the real data.
        shuffled_mean: Mean of that count over the shuffles.
        shuffled_sd: Sample standard deviation (n - 1) of that count over the shuffles.
        z_score: ``(observed - shuffled_mean) / shuffled_sd``; see
            :func:`~basket_analytics.algorithms.familywise.z_score`.
        adjusted_p: Family-wise adjusted p-values within the family of all pairs.
        frequent_adjusted_p: Family-wise adjusted p-values within the frequent-pair family;
            ``None`` for a pair below the threshold.
    """

    first: str
    second: str
    observed: int
    shuffled_mean: float
    shuffled_sd: float
    z_score: float
    adjusted_p: AdjustedPValues
    frequent_adjusted_p: AdjustedPValues | None

    @property
    def within_chance(self) -> bool:
        """Whether ``|z|`` is below :data:`Z_THRESHOLD`, for this pair taken alone."""
        return abs(self.z_score) < Z_THRESHOLD


@dataclass(frozen=True)
class SignificantCounts:
    """How many pairs the hypergeometric comparator selected in one graph."""

    positive: int
    negative: int


@dataclass(frozen=True)
class ValidationResult:
    """Everything one run of the association validator found.

    Attributes:
        repetitions: Number of shuffles (R).
        seed: Seed of the shuffles.
        min_pair_count: Threshold of the global indicators and of the frequent-pair family.
        observed: Global indicators of the real data.
        shuffled: Global indicators of each shuffle.
        comparisons: The three global indicators compared.
        composition: The basket-composition measures compared.
        all_pairs: Family-wise thresholds for all pairs that occur.
        frequent_pairs: Family-wise thresholds for pairs at or above ``min_pair_count``.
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
    composition: tuple[IndicatorComparison, ...]
    all_pairs: FamilyThresholds
    frequent_pairs: FamilyThresholds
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

    def smallest_adjusted_p(self, frequent: bool = True) -> float | None:
        """The smallest adjusted p-value of a family, over its pairs and both directions.

        Args:
            frequent: ``True`` for the pairs at or above ``min_pair_count``, ``False`` for all
                pairs that occur.

        Returns:
            The smallest p-value, or ``None`` if no pair of the real data is in the family.
        """
        family = self._family(frequent)
        return min((p_values.smallest for _, p_values in family), default=None)

    def verdict_counts(self) -> dict[AdjustedPVerdict, int]:
        """How many pairs of the frequent-pair family get each verdict.

        The verdict is that of the pair's adjusted p-value for being bought together more
        often than chance (the positive direction), as the recommendation table shows it.
        Every verdict is a key, in the order of :class:`AdjustedPVerdict`, with 0 if no pair
        has it.
        """
        counts = Counter(AdjustedPVerdict.of(p.positive) for _, p in self._family(frequent=True))
        return {verdict: counts[verdict] for verdict in AdjustedPVerdict}

    def strongest_pair(self, frequent: bool = True) -> PairDeviation | None:
        """The family's pair with the largest z-score, i.e. the smallest positive p-value.

        Ties go to the alphabetically first pair; ``None`` if the family has no pair.
        """
        family = self._family(frequent)
        return max((deviation for deviation, _ in family), key=_z_of, default=None)

    def _family(self, frequent: bool) -> list[tuple[PairDeviation, AdjustedPValues]]:
        """The real pairs of one family with their adjusted p-values in it, in pair order."""
        if not frequent:
            return [(d, d.adjusted_p) for d in self.pair_deviations]
        return [
            (d, d.frequent_adjusted_p)
            for d in self.pair_deviations
            if d.frequent_adjusted_p is not None
        ]

    @cached_property
    def _deviation_index(self) -> dict[tuple[str, str], PairDeviation]:
        return {(d.first, d.second): d for d in self.pair_deviations}


def _z_of(deviation: PairDeviation) -> float:
    return deviation.z_score
