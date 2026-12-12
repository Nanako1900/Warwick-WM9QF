"""Tests for the family-wise (max-T) thresholds of the per-pair z-scores.

Hand-worked example: three shuffles in which the pair (a, b) shares 2, 1 and 3 baskets.

    Over all three shuffles: mean 2, sample sd sqrt(((2-2)^2 + (1-2)^2 + (3-2)^2) / 2) = 1.
    Leave one out:
        shuffle 1 (w = 2) against {1, 3}: mean 2,   sd sqrt(2)       -> z = 0
        shuffle 2 (w = 1) against {2, 3}: mean 2.5, sd sqrt(0.5)     -> z = -1.5 / 0.7071 = -2.1213
        shuffle 3 (w = 3) against {2, 1}: mean 1.5, sd sqrt(0.5)     -> z = +1.5 / 0.7071 = +2.1213
    With one pair, each shuffle's maximum and minimum equal its z-score. Nearest rank with
    R = 3: the 95th percentile is the ceil(2.85) = 3rd smallest maximum, the 5th percentile
    the ceil(0.15) = 1st smallest minimum.
"""

import math
import random
from fractions import Fraction

import pytest

from basket_analytics.algorithms.familywise import (
    BORDERLINE_P_VALUE,
    CLEAR_P_VALUE,
    AdjustedPValues,
    AdjustedPVerdict,
    FamilyThresholds,
    ShuffleWeights,
    nearest_rank,
)
from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.validation import AssociationValidator, RawRow
from basket_analytics.exceptions import InvalidInputError

ROOT_HALF = math.sqrt(0.5)


def recorded(*pair_weights: int) -> ShuffleWeights:
    """One shuffle per weight, in which a and b share that many baskets (plus lone items)."""
    weights = ShuffleWeights()
    for weight in pair_weights:
        weights.add(CooccurrenceGraph.from_baskets([["a", "b"]] * weight + [["a"], ["b"]]))
    return weights


def thresholds(upper: float, lower: float) -> FamilyThresholds:
    return FamilyThresholds(min_count=1, upper=upper, lower=lower, maxima=(), minima=())


def exchangeable_rows(seed: int) -> list[RawRow]:
    """12 items x 150 rows dealt at random into 600 baskets of 3 rows: no association."""
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not cryptography
    items = [f"item {number:02d}" for number in range(12) for _ in range(150)]
    rng.shuffle(items)
    return [(f"b{index // 3:03d}", item) for index, item in enumerate(items)]


def planted_rows() -> list[RawRow]:
    """300 baskets of two random items; every fifth also holds both nachos and salsa."""
    rng = random.Random(11)  # noqa: S311 - reproducible test data, not cryptography
    background = [f"item {number:02d}" for number in range(10)]
    rows: list[RawRow] = []
    for basket in range(300):
        items = rng.sample(background, 2) + (["nachos", "salsa"] if basket % 5 == 0 else [])
        rows += [(f"b{basket:03d}", item) for item in items]
    return rows


# --------------------------------------------------------------------------- statistics


def test_statistics_over_all_shuffles():
    weights = recorded(2, 1, 3)

    assert weights.count == 3
    assert weights.statistics("a", "b") == pytest.approx((2.0, 1.0))
    assert weights.statistics("b", "a") == pytest.approx((2.0, 1.0))
    assert weights.statistics("a", "z") == (0.0, 0.0)  # never seen in any shuffle


def test_statistics_need_two_shuffles():
    with pytest.raises(InvalidInputError, match="2 shuffles"):
        recorded(1).statistics("a", "b")


def test_leave_one_out_thresholds_by_hand():
    family = recorded(2, 1, 3).thresholds(1)

    assert family.maxima == pytest.approx((0.0, -1.5 / ROOT_HALF, 1.5 / ROOT_HALF))
    assert family.minima == family.maxima
    assert family.upper == pytest.approx(1.5 / ROOT_HALF)
    assert family.lower == pytest.approx(-1.5 / ROOT_HALF)


def test_a_shuffle_with_an_empty_family_contributes_infinities():
    # At min_count 2 the pair is not in shuffle 2's family (weight 1).
    family = recorded(2, 1, 3).thresholds(2)

    assert family.maxima[1] == -math.inf
    assert family.minima[1] == math.inf
    assert family.upper == pytest.approx(1.5 / ROOT_HALF)
    assert family.lower == pytest.approx(0.0)  # sorted minima: 0, 2.12, inf


@pytest.mark.parametrize(
    "call",
    [
        lambda: recorded(1, 2).thresholds(1),  # two shuffles leave only one when one is left out
        lambda: recorded(1, 2, 3).thresholds(0),
        lambda: recorded(1, 2, 3).thresholds(1, level=0.0),
        lambda: recorded(1, 2, 3).thresholds(1, level=1.0),
    ],
    ids=["two shuffles", "min_count 0", "level 0", "level 1"],
)
def test_impossible_threshold_requests_are_rejected(call):
    with pytest.raises(InvalidInputError):
        call()


@pytest.mark.parametrize(
    ("values", "share", "expected"),
    [
        (list(range(1, 21)), Fraction(19, 20), 19),
        (list(range(1, 21)), Fraction(1, 20), 1),
        (list(range(200, 0, -1)), Fraction(19, 20), 190),
        (list(range(1, 201)), Fraction(1, 20), 10),
        ([5.0], Fraction(1, 20), 5.0),
    ],
)
def test_nearest_rank(values: list[float], share: Fraction, expected: float):
    assert nearest_rank(values, share) == expected


def test_nearest_rank_needs_values():
    with pytest.raises(InvalidInputError):
        nearest_rank([], Fraction(1, 2))


# --------------------------------------------------------------------------- adjusted p-values

# The hand-worked family of the module docstring: maxima = minima = (0, -2.1213, +2.1213), R = 3,
# so every p-value is (count + 1) / 4.
HAND_Z = 1.5 / ROOT_HALF


@pytest.mark.parametrize(
    ("z", "positive", "negative"),
    [
        (HAND_Z, 2 / 4, 4 / 4),  # one maximum is >= 2.12 (itself); all three minima are <= it
        (5.0, 1 / 4, 4 / 4),  # no shuffle reaches 5: the smallest possible p, 1 / (R + 1)
        (0.0, 3 / 4, 3 / 4),  # 0 and 2.12 are >= 0; -2.12 and 0 are <= 0
        (-HAND_Z, 4 / 4, 2 / 4),
        (-5.0, 4 / 4, 1 / 4),
        (math.inf, 1 / 4, 4 / 4),
        (-math.inf, 4 / 4, 1 / 4),
    ],
)
def test_adjusted_p_values_by_hand(z: float, positive: float, negative: float):
    family = recorded(2, 1, 3).thresholds(1)

    assert family.adjusted_p(z) == AdjustedPValues(positive, negative)


def test_adjusted_p_counts_shuffles_with_an_infinite_extreme():
    # At min_count 2, shuffle 2's family is empty: its maximum is -inf and its minimum +inf, so
    # it never counts as at least as extreme as a finite z.
    family = recorded(2, 1, 3).thresholds(2)

    assert family.adjusted_p(HAND_Z) == AdjustedPValues(2 / 4, 3 / 4)
    assert family.adjusted_p(-math.inf) == AdjustedPValues(4 / 4, 1 / 4)


def test_adjusted_p_without_shuffles_is_one():
    assert thresholds(upper=3.0, lower=-3.0).adjusted_p(9.0) == AdjustedPValues(1.0, 1.0)
    assert AdjustedPValues(0.2, 0.05).smallest == 0.05


@pytest.mark.parametrize(
    ("p_value", "verdict"),
    [
        (0.0005, AdjustedPVerdict.BEYOND_CHANCE),
        (CLEAR_P_VALUE - 1e-9, AdjustedPVerdict.BEYOND_CHANCE),
        (CLEAR_P_VALUE, AdjustedPVerdict.BORDERLINE),
        (0.043, AdjustedPVerdict.BORDERLINE),
        (BORDERLINE_P_VALUE - 1e-9, AdjustedPVerdict.BORDERLINE),
        (BORDERLINE_P_VALUE, AdjustedPVerdict.WITHIN_CHANCE),
        (1.0, AdjustedPVerdict.WITHIN_CHANCE),
    ],
)
def test_verdict_of_an_adjusted_p_value(p_value: float, verdict: AdjustedPVerdict):
    assert AdjustedPVerdict.of(p_value) is verdict
    assert (CLEAR_P_VALUE, BORDERLINE_P_VALUE) == (0.01, 0.10)
    assert str(AdjustedPVerdict.BORDERLINE) == "borderline: not robust to the number of shuffles"


# --------------------------------------------------------------------------- infinite z-scores


def test_an_infinite_z_ties_with_the_shuffles_whose_maximum_is_infinite():
    # A pair that never varies over the shuffles but differs from them has z = +inf; so does
    # the maximum of a shuffle in which some such pair occurs. The adjusted p-value counts
    # those shuffles as at least as extreme, so the pair is not called beyond chance.
    family = FamilyThresholds(
        min_count=1,
        upper=math.inf,
        lower=-3.0,
        maxima=(math.inf, 1.0, 2.0),
        minima=(-1.0, -2.0, -3.0),
    )

    p_values = family.adjusted_p(math.inf)

    assert p_values.positive == (1 + 1) / (3 + 1)
    assert AdjustedPVerdict.of(p_values.positive) is AdjustedPVerdict.WITHIN_CHANCE


# --------------------------------------------------------------------------- with the validator


def test_planted_association_is_beyond_chance_in_both_families():
    result = AssociationValidator(repetitions=50, seed=8, min_pair_count=10).validate(
        planted_rows()
    )

    deviation = result.deviation("nachos", "salsa")
    assert deviation.z_score > result.all_pairs.upper
    assert deviation.z_score > result.frequent_pairs.upper
    # No shuffle comes near it, so both p-values are the smallest possible: 1 / (R + 1).
    assert deviation.adjusted_p.positive == 1 / 51
    assert deviation.frequent_adjusted_p is not None
    assert deviation.frequent_adjusted_p.positive == 1 / 51
    assert result.strongest_pair() == deviation
    assert result.smallest_adjusted_p() == 1 / 51


def test_verdict_counts_follow_the_adjusted_p_values_not_the_critical_value():
    # With 50 shuffles nachos and salsa lie above the family-wise critical value, but their
    # adjusted p-value cannot fall below 1 / 51, so the verdict is borderline, as in the
    # recommendation table; the counts must say the same.
    result = AssociationValidator(repetitions=50, seed=8, min_pair_count=10).validate(
        planted_rows()
    )
    planted = result.deviation("nachos", "salsa")

    counts = result.verdict_counts()

    assert planted.z_score > result.frequent_pairs.upper
    assert planted.frequent_adjusted_p == AdjustedPValues(1 / 51, 1.0)
    # Counted by hand once from the pairs' adjusted p-values for this seed. 17 pairs share at
    # least 10 baskets. With 50 shuffles an adjusted p-value is at least 1 / 51 = 0.020, so none
    # is beyond chance (below 0.01). Two are borderline (below 0.1): nachos and salsa (z 24.0),
    # which no shuffle reaches, at 1 / 51, and item 00 and nachos (z 3.6), reached by one
    # shuffle, at 2 / 51. The other 15 are within chance.
    assert counts == {
        AdjustedPVerdict.BEYOND_CHANCE: 0,
        AdjustedPVerdict.BORDERLINE: 2,
        AdjustedPVerdict.WITHIN_CHANCE: 15,
    }
    assert list(counts) == list(AdjustedPVerdict)  # every verdict, in a fixed order


def test_a_clear_call_needs_at_least_100_shuffles():
    # p >= 1 / (R + 1), so with R = 50 even the planted pair is only borderline; with R = 100
    # its p-value, 1 / 101, falls below CLEAR_P_VALUE.
    assert AdjustedPVerdict.of(1 / 51) is AdjustedPVerdict.BORDERLINE
    result = AssociationValidator(
        repetitions=100, seed=8, min_pair_count=10, comparator_repetitions=0
    ).validate(planted_rows())

    p_values = result.deviation("nachos", "salsa").frequent_adjusted_p
    assert p_values is not None
    assert p_values.positive == 1 / 101
    assert AdjustedPVerdict.of(p_values.positive) is AdjustedPVerdict.BEYOND_CHANCE


def test_random_data_rarely_yield_a_family_wise_pair():
    # With R = 30 the nearest-rank critical value is the 29th of 30 shuffle maxima, so a data
    # set without association exceeds it with probability about 2/31 per direction, about 13%
    # for either direction (both families hold the same pairs here, because every pair shares
    # at least 10 baskets). Over 20 independent data sets the number of runs with a call is
    # then about Binomial(20, 0.13): mean 2.6, and 7 or more has a probability near 1%.
    # Allowing at most 6 keeps the test stable while still failing if the thresholds were
    # nominal, which flag ~5% of 66 pairs and so make a call in nearly every run.
    runs_with_a_call = 0
    for seed in range(20):
        result = AssociationValidator(
            repetitions=30, seed=1_000 + seed, min_pair_count=10, comparator_repetitions=0
        ).validate(exchangeable_rows(seed))
        families = (result.all_pairs, result.frequent_pairs)
        runs_with_a_call += any(
            not family.lower <= deviation.z_score <= family.upper
            for deviation in result.pair_deviations
            for family in families
        )

    assert runs_with_a_call <= 6
