"""Per-pair hypergeometric test with Benjamini-Hochberg selection (docs/04 §7.3).

This is the textbook test of whether two items share more (or fewer) baskets than chance:
with N baskets, K holding x and n holding y, the number holding both follows a hypergeometric
distribution if x and y are independent. The upper tail P(X >= observed) is the one-sided
Fisher exact test for positive association, the lower tail P(X <= observed) for negative.

docs/04 §7.3 keeps it only as a comparator: on this dataset shuffled data give as many
"significant" pairs as the real data, so its assumptions do not hold here and the conclusions
rest on the permutation null model (:mod:`basket_analytics.algorithms.validation`).

Tails are summed from the end nearest to the observed value moving away from the mode, where
terms only shrink, and stopped once they no longer change the sum; a tail on the mode's side
is one minus the opposite tail. Each term comes from the previous one by the ratio of
consecutive probabilities; the first from ``math.lgamma``.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.exceptions import InvalidInputError

DEFAULT_ALPHA = 0.05
"""False discovery rate for the Benjamini-Hochberg procedure."""

NEGLIGIBLE_SHARE = 1e-17
"""A term smaller than this share of the running sum cannot change a double-precision sum."""


@dataclass(frozen=True)
class PairTest:
    """The hypergeometric test of one pair of items.

    Attributes:
        first: The alphabetically earlier item.
        second: The alphabetically later item.
        together: Baskets containing both items.
        expected: Baskets expected to contain both under independence, ``K * n / N``.
        upper_p: P(X >= together), small when the pair is bought together unusually often.
        lower_p: P(X <= together), small when the pair is bought together unusually rarely.
        positive: Selected by Benjamini-Hochberg on the upper-tail p-values.
        negative: Selected by Benjamini-Hochberg on the lower-tail p-values.
    """

    first: str
    second: str
    together: int
    expected: float
    upper_p: float
    lower_p: float
    positive: bool
    negative: bool


@dataclass(frozen=True)
class HypergeometricComparison:
    """The test applied to every pair of items in a graph, including pairs that never meet.

    Attributes:
        alpha: False discovery rate used for the selections.
        tests: One test per pair of items, in alphabetical order of the pair.
    """

    alpha: float
    tests: tuple[PairTest, ...]

    @property
    def positive_count(self) -> int:
        """Number of pairs selected as significantly positively associated."""
        return sum(test.positive for test in self.tests)

    @property
    def negative_count(self) -> int:
        """Number of pairs selected as significantly negatively associated."""
        return sum(test.negative for test in self.tests)


def hypergeometric_upper_tail(observed: int, successes: int, draws: int, population: int) -> float:
    """P(X >= observed) for X ~ Hypergeometric(population, successes, draws).

    Args:
        observed: Baskets containing both items.
        successes: Baskets containing the first item (K).
        draws: Baskets containing the second item (n).
        population: All baskets (N).

    Raises:
        InvalidInputError: If the counts are impossible (negative, or K or n above N).
    """
    lowest, highest, mode = _support(successes, draws, population)
    if observed <= lowest:
        return 1.0
    if observed > highest:
        return 0.0
    if observed >= mode:
        return min(1.0, _tail_sum(observed, 1, successes, draws, population))
    return max(0.0, 1.0 - _tail_sum(observed - 1, -1, successes, draws, population))


def hypergeometric_lower_tail(observed: int, successes: int, draws: int, population: int) -> float:
    """P(X <= observed) for X ~ Hypergeometric(population, successes, draws).

    Arguments and errors are as for :func:`hypergeometric_upper_tail`.
    """
    lowest, highest, mode = _support(successes, draws, population)
    if observed >= highest:
        return 1.0
    if observed < lowest:
        return 0.0
    if observed <= mode:
        return min(1.0, _tail_sum(observed, -1, successes, draws, population))
    return max(0.0, 1.0 - _tail_sum(observed + 1, 1, successes, draws, population))


def benjamini_hochberg(p_values: Sequence[float], alpha: float = DEFAULT_ALPHA) -> list[bool]:
    """Select the p-values that are significant at false discovery rate ``alpha``.

    Step-up procedure: with the m p-values in ascending order, find the largest rank r with
    ``p(r) <= r / m * alpha`` and select the r smallest. O(m log m).

    Returns:
        One flag per p-value, in the input order.

    Raises:
        InvalidInputError: If ``alpha`` is not strictly between 0 and 1.
    """
    if not 0 < alpha < 1:
        raise InvalidInputError(f"alpha must be strictly between 0 and 1, got {alpha}.")
    count = len(p_values)
    order = sorted(range(count), key=lambda index: p_values[index])
    cutoff = 0
    for rank, index in enumerate(order, start=1):
        if p_values[index] <= rank / count * alpha:
            cutoff = rank
    selected = [False] * count
    for index in order[:cutoff]:
        selected[index] = True
    return selected


def hypergeometric_comparison(
    graph: CooccurrenceGraph, alpha: float = DEFAULT_ALPHA
) -> HypergeometricComparison:
    """Test every pair of items in the graph, then select by Benjamini-Hochberg per tail.

    All C(V, 2) pairs are tested, including those with no edge, because a pair of popular
    items that never meet can be significantly negative. O(V squared) tests.

    Raises:
        InvalidInputError: If ``alpha`` is not strictly between 0 and 1.
    """
    total = graph.basket_count
    raw: list[tuple[str, str, int, float, float, float]] = []
    for first, second in combinations(sorted(graph), 2):
        together = graph.weight(first, second)
        baskets_x, baskets_y = graph.item_baskets(first), graph.item_baskets(second)
        raw.append(
            (
                first,
                second,
                together,
                baskets_x * baskets_y / total,
                hypergeometric_upper_tail(together, baskets_x, baskets_y, total),
                hypergeometric_lower_tail(together, baskets_x, baskets_y, total),
            )
        )
    positive = benjamini_hochberg([row[4] for row in raw], alpha)
    negative = benjamini_hochberg([row[5] for row in raw], alpha)
    tests = tuple(
        PairTest(*row, positive=up, negative=down)
        for row, up, down in zip(raw, positive, negative, strict=True)
    )
    return HypergeometricComparison(alpha, tests)


def _support(successes: int, draws: int, population: int) -> tuple[int, int, int]:
    """Return the smallest and largest possible values and the mode, validating the counts."""
    if population < 0 or not 0 <= successes <= population or not 0 <= draws <= population:
        raise InvalidInputError(
            "Hypergeometric counts must satisfy 0 <= K, n <= N, "
            f"got K={successes}, n={draws}, N={population}."
        )
    lowest = max(0, draws + successes - population)
    highest = min(successes, draws)
    mode = (draws + 1) * (successes + 1) // (population + 2)
    return lowest, highest, min(max(mode, lowest), highest)


def _log_probability(value: int, successes: int, draws: int, population: int) -> float:
    return (
        _log_comb(successes, value)
        + _log_comb(population - successes, draws - value)
        - _log_comb(population, draws)
    )


def _log_comb(total: int, chosen: int) -> float:
    return math.lgamma(total + 1) - math.lgamma(chosen + 1) - math.lgamma(total - chosen + 1)


def _tail_sum(start: int, step: int, successes: int, draws: int, population: int) -> float:
    """Sum P(X = x) from ``start`` in direction ``step`` (+1 or -1) away from the mode.

    ``start`` must lie inside the support and on the far side of the mode, so the terms only
    decrease; the loop stops at the end of the support or when a term is negligible.
    """
    lowest = max(0, draws + successes - population)
    highest = min(successes, draws)
    value = start
    term = math.exp(_log_probability(value, successes, draws, population))
    total = 0.0
    while True:
        total += term
        at_end = value == (highest if step > 0 else lowest)
        if at_end or term <= total * NEGLIGIBLE_SHARE:
            return total
        if step > 0:
            ratio = (successes - value) * (draws - value)
            ratio /= (value + 1) * (population - successes - draws + value + 1)
        else:
            ratio = value * (population - successes - draws + value)
            ratio /= (successes - value + 1) * (draws - value + 1)
        term *= ratio
        value += step
