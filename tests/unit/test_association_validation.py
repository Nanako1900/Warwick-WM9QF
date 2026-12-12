"""Tests for the permutation null model and the hypergeometric comparator
(FR-4.13).

Hypergeometric tails are checked against exact sums of binomial coefficients; the
Benjamini-Hochberg examples are worked out in the comments.
"""

import math
import random
import statistics
from collections import Counter
from collections.abc import Callable
from fractions import Fraction

import pytest

from basket_analytics.algorithms.familywise import AdjustedPValues
from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.significance import (
    benjamini_hochberg,
    hypergeometric_comparison,
    hypergeometric_lower_tail,
    hypergeometric_upper_tail,
)
from basket_analytics.algorithms.validation import (
    COMPOSITION_NAMES,
    INDICATOR_NAMES,
    LOWER_PERCENTILE,
    MAX_REPETITIONS,
    MAX_SHUFFLED_ROWS,
    MAX_TOTAL_SHUFFLED_ROWS,
    MIN_REPETITIONS,
    UPPER_PERCENTILE,
    Z_THRESHOLD,
    AssociationValidator,
    BasketComposition,
    GlobalIndicators,
    IndicatorComparison,
    PairDeviation,
    RawRow,
    basket_composition,
    global_indicators,
    graph_from_rows,
    percentile_position,
    shuffle_items,
    z_score,
)
from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError

SEVEN_BASKETS = [
    ["milk", "bread"],
    ["milk", "bread"],
    ["milk", "eggs"],
    ["milk", "jam"],
    ["milk", "bread", "eggs"],
    ["bread"],
    ["milk", "eggs", "jam"],
]


def rows_of(baskets: list[list[str]]) -> list[RawRow]:
    return [(f"b{index}", item) for index, basket in enumerate(baskets) for item in basket]


def exact_tail(observed: int, successes: int, draws: int, population: int, upper: bool) -> float:
    lowest = max(0, draws + successes - population)
    highest = min(successes, draws)
    values = range(observed, highest + 1) if upper else range(lowest, observed + 1)
    total = sum(
        math.comb(successes, x) * math.comb(population - successes, draws - x) for x in values
    )
    return float(Fraction(total, math.comb(population, draws)))


def planted_rows() -> list[RawRow]:
    """300 baskets of two random items; every fifth also holds both nachos and salsa."""
    rng = random.Random(11)  # noqa: S311 - reproducible test data, not cryptography
    background = [f"item {number:02d}" for number in range(10)]
    rows: list[RawRow] = []
    for basket in range(300):
        items = rng.sample(background, 2) + (["nachos", "salsa"] if basket % 5 == 0 else [])
        rows += [(f"b{basket:03d}", item) for item in items]
    return rows


def exchangeable_rows() -> list[RawRow]:
    """12 items x 150 rows dealt at random into 600 baskets of 3 rows: no association at all.

    The data are themselves one random permutation of the item column, so they are exactly
    as random as the shuffles the validator compares them with.
    """
    rng = random.Random(5)  # noqa: S311 - reproducible test data, not cryptography
    items = [f"item {number:02d}" for number in range(12) for _ in range(150)]
    rng.shuffle(items)
    return [(f"b{index // 3:03d}", item) for index, item in enumerate(items)]


# --------------------------------------------------------------------------- hypergeometric


@pytest.mark.parametrize(
    ("successes", "draws", "population"), [(5, 4, 12), (30, 20, 50), (8, 9, 12), (0, 3, 7)]
)
def test_tails_match_exact_sums(successes: int, draws: int, population: int):
    for observed in range(min(successes, draws) + 1):
        exact_upper = exact_tail(observed, successes, draws, population, upper=True)
        exact_lower = exact_tail(observed, successes, draws, population, upper=False)
        assert hypergeometric_upper_tail(observed, successes, draws, population) == pytest.approx(
            exact_upper, rel=1e-9, abs=1e-15
        )
        assert hypergeometric_lower_tail(observed, successes, draws, population) == pytest.approx(
            exact_lower, rel=1e-9, abs=1e-15
        )


def test_tiny_tail_keeps_its_relative_precision():
    # 50 of 2,000 baskets hold x and 40 hold y; all 40 y-baskets also holding x is very rare.
    exact = exact_tail(25, 50, 40, 2_000, upper=True)

    assert exact < 1e-30
    assert hypergeometric_upper_tail(25, 50, 40, 2_000) == pytest.approx(exact, rel=1e-9)


def test_tails_outside_the_support():
    # 8 of 12 hold x and 9 hold y, so at least 8 + 9 - 12 = 5 baskets hold both, at most 8.
    assert hypergeometric_upper_tail(5, 8, 9, 12) == 1.0
    assert hypergeometric_upper_tail(9, 8, 9, 12) == 0.0
    assert hypergeometric_lower_tail(4, 8, 9, 12) == 0.0
    assert hypergeometric_lower_tail(8, 8, 9, 12) == 1.0


@pytest.mark.parametrize(("successes", "draws", "population"), [(5, 4, 3), (2, 9, 8), (-1, 2, 5)])
def test_impossible_counts_are_rejected(successes: int, draws: int, population: int):
    with pytest.raises(InvalidInputError):
        hypergeometric_upper_tail(1, successes, draws, population)


@pytest.mark.parametrize(
    ("p_values", "expected"),
    [
        # m = 5, thresholds 0.01, 0.02, 0.03, 0.04, 0.05 against sorted 0.005, 0.01, 0.03,
        # 0.04, 0.5: ranks 1-4 pass, rank 5 fails.
        ([0.01, 0.04, 0.03, 0.005, 0.5], [True, True, True, True, False]),
        # m = 3, thresholds 0.0167, 0.0333, 0.05: rank 2 (0.04) fails on its own but rank 3
        # (0.045) passes, and the step-up rule then selects every smaller p-value too.
        ([0.045, 0.012, 0.04], [True, True, True]),
        # Nothing at or below 0.05 / 2.
        ([0.2, 0.03], [False, False]),
        # A p-value equal to its threshold is selected: rank 1 of 2 against 1 / 2 * 0.05,
        # written as the procedure computes it so that the two are the same number.
        ([1 / 2 * 0.05, 0.9], [True, False]),
        ([], []),
    ],
)
def test_benjamini_hochberg(p_values: list[float], expected: list[bool]):
    assert benjamini_hochberg(p_values, 0.05) == expected


@pytest.mark.parametrize("alpha", [0.0, 1.0, -0.1, 1.5])
def test_benjamini_hochberg_rejects_alpha_outside_zero_to_one(alpha: float):
    with pytest.raises(InvalidInputError, match="alpha"):
        benjamini_hochberg([0.01], alpha)


def test_comparison_covers_every_pair_including_absent_ones():
    graph = CooccurrenceGraph.from_baskets(SEVEN_BASKETS)

    comparison = hypergeometric_comparison(graph, 0.05)
    bread_jam = next(t for t in comparison.tests if (t.first, t.second) == ("bread", "jam"))
    bread_milk = next(t for t in comparison.tests if (t.first, t.second) == ("bread", "milk"))

    assert len(comparison.tests) == 6  # C(4, 2), although the graph has only 5 edges
    assert bread_jam.together == 0
    assert bread_jam.upper_p == 1.0
    assert bread_milk.expected == pytest.approx(4 * 6 / 7)  # baskets_x * baskets_y / N
    assert bread_milk.upper_p == pytest.approx(exact_tail(3, 4, 6, 7, upper=True))


def test_comparison_flags_a_planted_association():
    comparison = hypergeometric_comparison(graph_from_rows(planted_rows()), 0.05)
    flagged = {(t.first, t.second) for t in comparison.tests if t.positive}

    assert ("nachos", "salsa") in flagged
    assert comparison.positive_count == len(flagged)


# --------------------------------------------------------------------------- building blocks


def test_shuffle_preserves_basket_and_item_row_counts():
    rows = planted_rows()
    original = list(rows)

    shuffled = shuffle_items(rows, random.Random(3))  # noqa: S311 - reproducible test data

    assert rows == original  # the input is not modified
    assert Counter(key for key, _ in shuffled) == Counter(key for key, _ in rows)
    assert Counter(item for _, item in shuffled) == Counter(item for _, item in rows)
    assert shuffled != rows


def test_graph_from_rows_groups_by_key_and_counts_repeats_once():
    rows = [("b1", "milk"), ("b1", "bread"), ("b2", "milk"), ("b1", "milk"), ("b3", "eggs")]

    graph = graph_from_rows(rows)

    assert graph.basket_count == 3
    assert graph.item_baskets("milk") == 2
    assert graph.weight("bread", "milk") == 1


def test_global_indicators_by_hand():
    graph = CooccurrenceGraph.from_baskets(SEVEN_BASKETS)

    # Weight >= 2: bread-milk (lift 0.875), eggs-milk (7/6) and jam-milk (7/6).
    indicators = global_indicators(graph, 2)
    assert (indicators.pairs, indicators.lift_above_one) == (3, 2)
    assert indicators.max_lift == pytest.approx(7 / 6)
    assert global_indicators(graph, 4) == GlobalIndicators(pairs=0, lift_above_one=0, max_lift=0.0)


def test_basket_composition_by_hand():
    # The seven baskets have 6 + 4 + 3 + 2 = 15 (basket, item) lines; one extra row repeats
    # milk in basket b0, so 16 raw rows merge into 15 lines. Weights 3 + 3 + 2 + 1 + 1 = 10 on
    # 5 edges; at threshold 2 the frequent pairs weigh 3 + 3 + 2 = 8.
    rows = [*rows_of(SEVEN_BASKETS), ("b0", "milk")]

    assert basket_composition(graph_from_rows(rows), len(rows), 2) == BasketComposition(
        distinct_lines=15, edge_weight=10, merged_duplicates=1, edges=5, frequent_pair_weight=8
    )


def test_indicator_comparison_summary():
    comparison = IndicatorComparison("edges", 5.0, (4.0, 6.0, 8.0), 33.3)

    assert (comparison.shuffled_min, comparison.shuffled_mean, comparison.shuffled_max) == (
        4.0,
        6.0,
        8.0,
    )


@pytest.mark.parametrize(
    ("observed", "shuffled", "expected"),
    [
        (5.0, [1.0, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0, 9.0], 50.0),  # 4 of 8 below
        (3.0, [3.0, 3.0, 1.0, 5.0], 50.0),  # 1 below, 2 ties counted as half each
        (0.0, [1.0, 2.0], 0.0),
        (9.0, [1.0, 2.0], 100.0),
    ],
)
def test_percentile_position(observed: float, shuffled: list[float], expected: float):
    assert percentile_position(observed, shuffled) == pytest.approx(expected)


def test_percentile_position_needs_shuffled_values():
    with pytest.raises(InvalidInputError):
        percentile_position(1.0, [])


@pytest.mark.parametrize(
    ("percentile", "within"),
    [(LOWER_PERCENTILE, True), (2.4, False), (50.0, True), (UPPER_PERCENTILE, True), (97.6, False)],
)
def test_indicator_within_chance_band(percentile: float, within: bool):
    assert IndicatorComparison("pairs", 1.0, (1.0, 2.0), percentile).within_chance is within


@pytest.mark.parametrize(
    ("observed", "mean", "sd", "expected"),
    [(14, 10.0, 2.0, 2.0), (7, 10.0, 2.0, -1.5), (5, 5.0, 0.0, 0.0), (6, 5.0, 0.0, math.inf)],
)
def test_z_score(observed: int, mean: float, sd: float, expected: float):
    assert z_score(observed, mean, sd) == expected


def test_z_score_below_a_constant_null_is_minus_infinity():
    assert z_score(4, 5.0, 0.0) == -math.inf


@pytest.mark.parametrize(
    ("z", "within"), [(1.99, True), (-1.99, True), (2.0, False), (-2.5, False)]
)
def test_pair_within_chance_uses_the_threshold(z: float, within: bool):
    assert Z_THRESHOLD == 2.0
    p_values = AdjustedPValues(1.0, 1.0)
    deviation = PairDeviation("a", "b", 3, 2.0, 1.0, z, p_values, None)

    assert deviation.within_chance is within


# --------------------------------------------------------------------------- the validator


@pytest.mark.parametrize(
    "create",
    [
        lambda: AssociationValidator(repetitions=2),  # leave-one-out needs three
        lambda: AssociationValidator(min_pair_count=0),
        lambda: AssociationValidator(alpha=0.0),
        lambda: AssociationValidator(comparator_repetitions=-1),
    ],
    ids=["repetitions", "min_pair_count", "alpha", "comparator_repetitions"],
)
def test_invalid_settings_are_rejected(create: Callable[[], AssociationValidator]):
    with pytest.raises(InvalidInputError):
        create()


def test_more_rows_than_can_be_shuffled_are_refused_before_any_work():
    rows = [("b1", "milk")] * (MAX_SHUFFLED_ROWS + 1)  # one tuple, many references: cheap

    with pytest.raises(InvalidInputError, match=r"500,001 raw rows .* at most 500,000"):
        AssociationValidator(repetitions=3).validate(rows)


def test_the_row_limit_leaves_room_for_many_times_the_real_data():
    real_raw_rows = 38_765

    assert 10 * real_raw_rows <= MAX_SHUFFLED_ROWS


@pytest.mark.parametrize("repetitions", [MIN_REPETITIONS - 1, MAX_REPETITIONS + 1])
def test_a_number_of_shuffles_outside_the_range_is_refused(repetitions: int):
    with pytest.raises(
        InvalidInputError,
        match=rf"from {MIN_REPETITIONS} to {MAX_REPETITIONS:,} shuffles, got {repetitions:,}",
    ):
        AssociationValidator(repetitions=repetitions)


def test_more_rows_shuffled_in_all_than_the_limit_are_refused_before_any_work():
    rows_allowed = MAX_TOTAL_SHUFFLED_ROWS // MAX_REPETITIONS
    rows = [("b1", "milk")] * (rows_allowed + 1)  # one tuple, many references: cheap

    with pytest.raises(
        InvalidInputError,
        match=rf"{rows_allowed + 1:,} raw rows .* {MAX_REPETITIONS:,} shuffles .* "
        rf"at most {MAX_TOTAL_SHUFFLED_ROWS:,}, .* "
        rf"at most {MAX_TOTAL_SHUFFLED_ROWS // (rows_allowed + 1):,} shuffles",
    ):
        AssociationValidator(repetitions=MAX_REPETITIONS).validate(rows)


def test_the_limits_admit_the_most_shuffles_on_the_real_data():
    # 2026-12-12, real data: 1,000 shuffles take about 30 s by basket and 50 s by member.
    real_raw_rows = 38_765

    assert MAX_REPETITIONS * real_raw_rows <= MAX_TOTAL_SHUFFLED_ROWS
    assert MAX_TOTAL_SHUFFLED_ROWS // MAX_SHUFFLED_ROWS >= 100  # large data still validate


def test_result_matches_an_independent_replay_of_the_shuffles():
    rows = rows_of(SEVEN_BASKETS)
    result = AssociationValidator(repetitions=6, seed=99, min_pair_count=1).validate(rows)
    rng = random.Random(99)  # noqa: S311 - replaying the validator's own seeded shuffles
    canonical = sorted(rows)  # the validator shuffles the rows in (key, item) order
    graphs = [graph_from_rows(shuffle_items(canonical, rng)) for _ in range(6)]

    assert result.shuffled == tuple(global_indicators(graph, 1) for graph in graphs)
    weights = [graph.weight("bread", "milk") for graph in graphs]
    deviation = result.deviation("milk", "bread")
    assert deviation.observed == 3
    assert deviation.shuffled_mean == pytest.approx(statistics.mean(weights))
    assert deviation.shuffled_sd == pytest.approx(statistics.stdev(weights))
    pairs = next(c for c in result.comparisons if c.name == "pairs")
    assert pairs.percentile == pytest.approx(
        percentile_position(result.observed.pairs, [s.pairs for s in result.shuffled])
    )


def test_result_shape():
    rows = rows_of(SEVEN_BASKETS)
    result = AssociationValidator(repetitions=4, seed=1, comparator_repetitions=2).validate(rows)

    assert len(result.shuffled) == 4
    assert len(result.shuffled_significant) == 2
    assert tuple(c.name for c in result.comparisons) == INDICATOR_NAMES
    assert {(d.first, d.second) for d in result.pair_deviations} == {
        ("bread", "milk"),
        ("eggs", "milk"),
        ("jam", "milk"),
        ("bread", "eggs"),
        ("eggs", "jam"),
    }
    assert len(result.comparator.tests) == 6
    assert tuple(c.name for c in result.composition) == COMPOSITION_NAMES
    assert all(len(c.shuffled) == 4 for c in result.composition)
    assert result.all_pairs.min_count == 1
    assert result.frequent_pairs.min_count == result.min_pair_count
    with pytest.raises(RecordNotFoundError, match="bread"):
        result.deviation("bread", "jam")


def test_fixed_seed_gives_identical_results():
    rows = planted_rows()

    first = AssociationValidator(repetitions=5, seed=2026, min_pair_count=5).validate(rows)
    second = AssociationValidator(repetitions=5, seed=2026, min_pair_count=5).validate(rows)
    other = AssociationValidator(repetitions=5, seed=2027, min_pair_count=5).validate(rows)

    assert first == second
    assert first.shuffled != other.shuffled
    assert first.pair_deviations != other.pair_deviations


def test_row_order_does_not_change_the_result():
    rows = planted_rows()
    reordered = list(reversed(rows))
    random.Random(5).shuffle(reordered)  # noqa: S311 - any other order of the same rows
    validator = AssociationValidator(repetitions=5, seed=2026, min_pair_count=5)

    assert reordered != rows
    assert validator.validate(reordered) == validator.validate(rows)


def test_every_pair_carries_its_adjusted_p_values():
    result = AssociationValidator(repetitions=8, seed=3, min_pair_count=10).validate(planted_rows())

    for d in result.pair_deviations:
        assert d.adjusted_p == result.all_pairs.adjusted_p(d.z_score)
        in_family = d.observed >= result.frequent_pairs.min_count
        expected = result.frequent_pairs.adjusted_p(d.z_score) if in_family else None
        assert d.frequent_adjusted_p == expected
    smallest = min(d.adjusted_p.smallest for d in result.pair_deviations)
    assert result.smallest_adjusted_p(frequent=False) == smallest


def test_planted_association_is_far_outside_chance():
    result = AssociationValidator(repetitions=50, seed=8, min_pair_count=10).validate(
        planted_rows()
    )

    deviation = result.deviation("salsa", "nachos")
    assert deviation.observed == 60
    assert deviation.z_score > 5 * Z_THRESHOLD
    assert not deviation.within_chance


def test_random_data_flag_about_five_percent_of_pairs():
    result = AssociationValidator(repetitions=100, seed=21, min_pair_count=10).validate(
        exchangeable_rows()
    )

    flagged = sum(not deviation.within_chance for deviation in result.pair_deviations)
    assert len(result.pair_deviations) == 66  # C(12, 2): every pair meets in some basket
    # About 5% of pairs pass |z| >= 2 by chance (4 of the 66 here): some, but not many. A
    # z-score that never reached the threshold would flag none.
    assert 0 < flagged / len(result.pair_deviations) <= 0.15
