"""Golden test: graph and algorithms on the real dataset.

The CSV is read with the standard ``csv`` module, independently of pandas and the database:
item names are normalised (strip, collapse whitespace, lower-case), a basket is one member on
one date, and an item repeated inside a basket counts once. The expected figures were computed
during design by three independent routes.

The permutation null model is random, so for it only the conclusions are asserted;
the hypergeometric comparator and every observed figure are deterministic and asserted exactly.
"""

import csv
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import networkx as nx
import pytest

from basket_analytics.algorithms.familywise import NOMINAL_Z, SignificanceState
from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge
from basket_analytics.algorithms.metrics import CountMetric, LiftMetric
from basket_analytics.algorithms.recommend import (
    ItemTriple,
    frequent_triples,
    hub_items,
    recommend,
    top_pairs,
    triangle_candidates,
)
from basket_analytics.algorithms.significance import hypergeometric_comparison
from basket_analytics.algorithms.validation import (
    LOWER_PERCENTILE,
    UPPER_PERCENTILE,
    AssociationValidator,
    RawRow,
    ValidationResult,
    graph_from_rows,
)
from basket_analytics.analytics.algorithm_service import AlgorithmService
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.validation import normalise_item_name

pytestmark = pytest.mark.golden

DATASET = Path(__file__).resolve().parents[2] / "Supermarket_dataset_PAI.csv"
NULL_MODEL_SEED = 20261209
CSV_DATE_FORMAT = "%d-%m-%Y"


@pytest.fixture(scope="module")
def raw_rows() -> list[tuple[str, str, str]]:
    """(member, date, normalised item) for every row of the CSV."""
    with DATASET.open(newline="", encoding="utf-8") as handle:
        return [
            (
                row["Member_number"].strip(),
                row["Date"].strip(),
                normalise_item_name(row["itemDescription"]),
            )
            for row in csv.DictReader(handle)
        ]


@pytest.fixture(scope="module")
def basket_rows(raw_rows: list[tuple[str, str, str]]) -> list[RawRow]:
    """(basket key, item) in file order, keyed like the database: ``1808_2015-07-21``."""
    return [
        (f"{member}_{datetime.strptime(day, CSV_DATE_FORMAT).date().isoformat()}", item)
        for member, day, item in raw_rows
    ]


@pytest.fixture(scope="module")
def member_rows(raw_rows: list[tuple[str, str, str]]) -> list[RawRow]:
    return [(member, item) for member, _, item in raw_rows]


@pytest.fixture(scope="module")
def baskets(basket_rows: list[RawRow]) -> list[set[str]]:
    grouped: dict[str, set[str]] = defaultdict(set)
    for key, item in basket_rows:
        grouped[key].add(item)
    return list(grouped.values())


@pytest.fixture(scope="module")
def graph(baskets: list[set[str]]) -> CooccurrenceGraph:
    return CooccurrenceGraph.from_baskets(baskets)


def top_rows(graph: CooccurrenceGraph, item: str, metric: CountMetric | LiftMetric, threshold: int):
    return [
        (row.item, row.together, round(row.lift, 2))
        for row in recommend(graph, item, 3, metric, threshold)
    ]


# --------------------------------------------------------------------------- graph


def test_size_of_the_graph(graph: CooccurrenceGraph, baskets: list[set[str]]):
    assert len(baskets) == graph.basket_count == 14_963
    assert len(graph) == 167
    assert sum(1 for _ in graph.edges()) == 6_260
    assert sum(edge.weight for edge in graph.edges()) == 37_686
    assert round(6_260 / (167 * 166 / 2), 3) == 0.452
    assert min(graph.degree(item) for item in graph) > 0  # no isolated nodes


def test_edge_weight_distribution(graph: CooccurrenceGraph):
    weights = sorted(edge.weight for edge in graph.edges())

    assert statistics.median(weights) == 2
    assert statistics.quantiles(weights, n=10)[-1] == 14
    assert weights[-1] == 222
    assert weights.count(1) == 2_249
    assert [sum(1 for _ in graph.edges(threshold)) for threshold in (10, 30, 50)] == [962, 204, 90]


def test_heaviest_edges(graph: CooccurrenceGraph):
    assert top_pairs(graph, 3) == [
        Edge("other vegetables", "whole milk", 222),
        Edge("rolls/buns", "whole milk", 209),
        Edge("soda", "whole milk", 174),
    ]


def test_degrees_and_hub_items(graph: CooccurrenceGraph):
    by_degree = sorted(graph, key=lambda item: (-graph.degree(item), item))[:3]

    assert [(item, graph.degree(item)) for item in by_degree] == [
        ("whole milk", 155),
        ("other vegetables", 153),
        ("rolls/buns", 152),
    ]
    assert [(hub.item, hub.weighted_degree) for hub in hub_items(graph, 3)] == [
        ("whole milk", 4_533),
        ("other vegetables", 3_362),
        ("rolls/buns", 3_174),
    ]


def test_matches_networkx(graph: CooccurrenceGraph, baskets: list[set[str]]):
    reference = nx.Graph()
    for basket in baskets:
        reference.add_nodes_from(basket)
        ordered = sorted(basket)
        for index, first in enumerate(ordered):
            for second in ordered[index + 1 :]:
                old = reference.get_edge_data(first, second, default={"weight": 0})["weight"]
                reference.add_edge(first, second, weight=old + 1)

    assert reference.number_of_nodes() == len(graph)
    assert {(e.first, e.second): e.weight for e in graph.edges()} == {
        tuple(sorted((first, second))): data["weight"]
        for first, second, data in reference.edges(data=True)
    }


# --------------------------------------------------------------------------- ALG-1


def test_sausage_recommendations(graph: CooccurrenceGraph):
    assert graph.item_baskets("sausage") == 903
    assert [(row.item, row.together) for row in recommend(graph, "sausage", 5, CountMetric())] == [
        ("whole milk", 134),
        ("other vegetables", 90),
        ("soda", 89),
        ("yogurt", 86),
        ("rolls/buns", 80),
    ]
    assert top_rows(graph, "sausage", LiftMetric(), 10) == [
        ("cake bar", 10, 1.80),
        ("beverages", 23, 1.54),
        ("pasta", 11, 1.51),
    ]
    assert top_rows(graph, "sausage", LiftMetric(), 30) == [
        ("curd", 44, 1.45),
        ("frozen vegetables", 31, 1.23),
        ("bottled beer", 50, 1.22),
    ]


@pytest.mark.parametrize(
    ("threshold", "without_any", "without_lift_above_one"),
    [(5, 41, 45), (10, 70, 80), (20, 103, 117), (30, 121, 145)],
)
def test_items_left_without_recommendations(
    graph: CooccurrenceGraph, threshold: int, without_any: int, without_lift_above_one: int
):
    rows = {item: recommend(graph, item, len(graph), LiftMetric(), threshold) for item in graph}

    assert sum(not found for found in rows.values()) == without_any
    assert sum(all(row.lift <= 1 for row in found) for found in rows.values()) == (
        without_lift_above_one
    )


def test_count_ranking_favours_the_most_popular_items(graph: CooccurrenceGraph):
    firsts = [recommend(graph, item, 1, CountMetric()) for item in graph]
    at_ten = [recommend(graph, item, 1, CountMetric(), 10) for item in graph]
    popular = {"whole milk", "other vegetables", "soda"}

    assert sum(rows[0].item == "whole milk" for rows in firsts) == 102
    assert sum(rows[0].item in popular for rows in firsts) == 129
    assert sum(bool(rows) for rows in at_ten) == 97
    assert sum(bool(rows) and rows[0].item == "whole milk" for rows in at_ten) == 80


def test_lift_ranking_favours_rare_items(graph: CooccurrenceGraph):
    assert top_rows(graph, "whole milk", LiftMetric(), 10)[0] == ("brandy", 13, 2.17)
    assert top_rows(graph, "whole milk", LiftMetric(), 1)[0] == ("rubbing alcohol", 2, 2.53)


def test_associations_are_weak(graph: CooccurrenceGraph):
    # Few frequent pairs have a lift above 1: 18 of 204 at 30 baskets, 7 of 90 at 50; rolls/buns
    # has only two partners above 1, one of them barely.
    for threshold, pairs, above_one in [(30, 204, 18), (50, 90, 7)]:
        lifts = [
            LiftMetric().score(
                edge.weight,
                graph.item_baskets(edge.first),
                graph.item_baskets(edge.second),
                graph.basket_count,
            )
            for edge in graph.edges(threshold)
        ]
        assert (len(lifts), sum(lift > 1 for lift in lifts)) == (pairs, above_one)
    rolls = recommend(graph, "rolls/buns", len(graph), LiftMetric(), 30)
    above = {row.item: round(row.lift, 4) for row in rolls if row.lift > 1}
    assert len(above) == 2
    assert above["fruit/vegetable juice"] == 1.0001


# --------------------------------------------------------------------------- ALG-4, ALG-5


@pytest.mark.parametrize(
    ("max_hops", "min_weight", "reached"), [(1, 1, 146), (2, 1, 166), (1, 30, 16), (2, 30, 46)]
)
def test_breadth_first_from_sausage(
    graph: CooccurrenceGraph, max_hops: int, min_weight: int, reached: int
):
    assert len(graph.breadth_first("sausage", max_hops, min_weight)) == reached


def test_filtered_graph_at_thirty_has_46_items(graph: CooccurrenceGraph):
    assert len({item for edge in graph.edges(30) for item in (edge.first, edge.second)}) == 46


def test_three_item_combinations(graph: CooccurrenceGraph, baskets: list[set[str]]):
    every = frequent_triples(graph, baskets, len(triangle_candidates(graph, 10)), 10)

    assert sum(len(basket) >= 3 for basket in baskets) == 4_746
    assert len(triangle_candidates(graph, 10)) == 7_184
    assert len(every) == 33
    assert frequent_triples(graph, baskets, 3, 10) == [
        ItemTriple(("sausage", "whole milk", "yogurt"), 22),
        ItemTriple(("rolls/buns", "whole milk", "yogurt"), 20),
        ItemTriple(("other vegetables", "rolls/buns", "whole milk"), 18),
    ]


def test_member_level_graph(member_rows: list[RawRow]):
    graph = graph_from_rows(member_rows)

    assert graph.basket_count == 3_898
    assert sum(1 for _ in graph.edges()) == 9_824
    assert round(9_824 / (167 * 166 / 2), 3) == 0.709
    assert top_pairs(graph, 1) == [Edge("other vegetables", "whole milk", 746)]


# --------------------------------------------------------------------------- null model


@pytest.fixture(scope="module")
def basket_validation(basket_rows: list[RawRow]) -> ValidationResult:
    validator = AssociationValidator(repetitions=50, seed=NULL_MODEL_SEED, comparator_repetitions=3)
    return validator.validate(basket_rows)


def test_csv_order_and_database_order_give_the_same_result(
    basket_rows: list[RawRow], real_db: DatabaseManager
):
    # The database yields its lines in (basket_id, item_id) order, the CSV in file order. The
    # validator sorts the rows before shuffling, so one seed gives one result for both.
    repository = BasketRepository(real_db)
    database_rows = [
        (line.basket_key, line.item_name)
        for line in repository.iter_basket_lines()
        for _ in range(line.quantity)
    ]
    assert database_rows != basket_rows
    assert sorted(database_rows) == sorted(basket_rows)

    from_database = AlgorithmService(repository).validate_associations(3, NULL_MODEL_SEED)
    from_csv = AssociationValidator(repetitions=3, seed=NULL_MODEL_SEED).validate(basket_rows)

    assert from_csv == from_database


def test_observed_indicators(basket_validation: ValidationResult):
    observed = basket_validation.observed

    assert (observed.pairs, observed.lift_above_one) == (204, 18)
    assert round(observed.max_lift, 2) == 1.45


def test_lift_indicators_lie_inside_the_shuffle_distribution(basket_validation: ValidationResult):
    comparisons = {comparison.name: comparison for comparison in basket_validation.comparisons}

    assert comparisons["lift_above_one"].within_chance
    assert comparisons["max_lift"].within_chance
    # The number of heavy pairs is not above chance either: no sign of extra association.
    assert comparisons["pairs"].percentile <= UPPER_PERCENTILE


def test_pair_count_lies_below_the_shuffle_band(basket_validation: ValidationResult):
    # Before measuring, all three indicators were expected inside the band; measured, the real
    # 204 pairs lie below it: the real data have fewer heavy pairs than chance, not more. How
    # many shuffles fall lower depends on the sample (none of 200 in file order; one of 200, at
    # 198, in canonical order), so only the position below the band is asserted.
    pairs = next(c for c in basket_validation.comparisons if c.name == "pairs")

    assert pairs.observed < pairs.shuffled_mean
    assert pairs.percentile < LOWER_PERCENTILE


def test_basket_composition_explains_the_missing_heavy_pairs(basket_validation: ValidationResult):
    # Revision 1 hypothesis: more within-basket repeats in the real data, hence fewer lines and
    # fewer co-occurrences. Measured the other way round: the real data have FEWER repeats and
    # MORE distinct lines and edges than a typical shuffle, an ordinary total edge weight, and
    # less weight in the heavy pairs: the co-occurrences are spread over more pairs.
    composition = {c.name: c for c in basket_validation.composition}

    assert [composition[name].observed for name in composition] == [
        38_006,
        37_686,
        759,
        6_260,
        11_444,
    ]
    assert composition["merged_duplicates"].percentile < 50
    assert composition["distinct_lines"].percentile > 50
    assert composition["edges"].percentile > 50
    assert composition["edge_weight"].within_chance
    assert composition["frequent_pair_weight"].percentile < 50


def test_family_wise_thresholds(basket_validation: ValidationResult):
    # Among all pairs that occur, some rare pair occurs in one shuffle and in no other, so its
    # leave-one-out z is infinite and no positive deviation can ever be beyond chance.
    assert basket_validation.all_pairs.upper == math.inf
    assert not any(
        d.state is SignificanceState.BEYOND_CHANCE and d.z_score > 0
        for d in basket_validation.pair_deviations
    )
    frequent = basket_validation.frequent_pairs
    assert NOMINAL_Z < frequent.upper < math.inf
    assert -math.inf < frequent.lower < -NOMINAL_Z
    # curd-sausage is unusual by the nominal rule in both families. Whether it passes the
    # family-wise critical value depends on R and the seed (in 4 of 12 runs with R = 200 to
    # 2000), so the pass/fail is not asserted; its adjusted p-value is the figure to report.
    curd_sausage = basket_validation.deviation("curd", "sausage")
    assert curd_sausage.state is SignificanceState.NOMINALLY_UNUSUAL
    assert curd_sausage.frequent_state is not SignificanceState.WITHIN_CHANCE


def test_hypergeometric_comparator_at_basket_level(
    graph: CooccurrenceGraph, basket_validation: ValidationResult
):
    comparison = hypergeometric_comparison(graph, 0.05)

    assert len(comparison.tests) == 13_861  # C(167, 2)
    assert (comparison.positive_count, comparison.negative_count) == (0, 7)
    assert basket_validation.comparator == comparison
    # Shuffled data also give "significant" negative pairs: the test's assumptions fail here.
    assert max(counts.negative for counts in basket_validation.shuffled_significant) > 0


def test_hypergeometric_comparator_at_member_level(member_rows: list[RawRow]):
    validator = AssociationValidator(repetitions=3, seed=NULL_MODEL_SEED, comparator_repetitions=2)
    result = validator.validate(member_rows)

    assert (result.comparator.positive_count, result.comparator.negative_count) == (46, 0)
    assert min(counts.positive for counts in result.shuffled_significant) > 0
