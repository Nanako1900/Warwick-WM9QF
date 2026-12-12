"""Tests for the ranking metrics (FR-5.9) and ALG-1 recommendations.

The baskets are the hand-worked example of tests/unit/test_graph.py: N = 7 baskets; milk is in
6, bread in 4, eggs in 3 and jam in 2; bread-milk 3, eggs-milk 3, jam-milk 2, bread-eggs 1,
eggs-jam 1.

Recommendations for milk (baskets_x = 6):

    item   together  confidence = together / 6   lift = together * 7 / (6 * baskets_y)
    bread  3         0.5                         21 / 24 = 0.875
    eggs   3         0.5                         21 / 18 = 7/6
    jam    2         1/3                         14 / 12 = 7/6

By count, and by confidence (every count is divided by the same 6, so the order cannot change):
bread and eggs tie on 3 and are ordered by name, then jam.
By lift: eggs and jam tie on 7/6 (both quotients round to the same double) and are ordered by
name, then bread.
"""

from pathlib import Path
from types import MappingProxyType

import pytest

from basket_analytics.algorithms import metrics
from basket_analytics.algorithms.graph import CooccurrenceGraph
from basket_analytics.algorithms.metrics import (
    METRICS,
    ConfidenceMetric,
    CountMetric,
    LiftMetric,
    RankingMetric,
    metric_by_name,
    metric_names,
)
from basket_analytics.algorithms.recommend import recommend
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError
from basket_analytics.models import Recommendation

BASKETS = [
    ["milk", "bread"],
    ["milk", "bread"],
    ["milk", "eggs"],
    ["milk", "jam"],
    ["milk", "bread", "eggs"],
    ["bread"],
    ["milk", "eggs", "jam"],
]
SEVEN_SIXTHS = 7 / 6


class JaccardMetric(RankingMetric):
    """A metric added only in the tests: baskets with both over baskets with either."""

    def score(
        self,
        together: int,
        baskets_x: int,
        baskets_y: int,
        total: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
    ) -> float:
        return together / (baskets_x + baskets_y - together)


@pytest.fixture
def graph() -> CooccurrenceGraph:
    return CooccurrenceGraph.from_baskets(BASKETS)


def ranking(recommendations: list[Recommendation]) -> list[str]:
    return [row.item for row in recommendations]


def assert_rows(rows: list[Recommendation], expected: list[tuple[str, int, float, float]]):
    """Compare (item, together, confidence, lift) rows, the floats approximately."""
    assert [(row.item, row.together) for row in rows] == [(e[0], e[1]) for e in expected]
    assert [row.confidence for row in rows] == pytest.approx([e[2] for e in expected])
    assert [row.lift for row in rows] == pytest.approx([e[3] for e in expected])


# --------------------------------------------------------------------------- ranking metrics


@pytest.mark.parametrize(
    ("metric", "expected"),
    [
        (CountMetric(), 3.0),  # together
        (ConfidenceMetric(), 0.5),  # 3 / 6
        (LiftMetric(), SEVEN_SIXTHS),  # 3 * 7 / (6 * 3)
        (JaccardMetric(), 0.5),  # 3 / (6 + 3 - 3)
    ],
)
def test_metric_scores_by_hand(metric: RankingMetric, expected: float):
    assert metric.score(together=3, baskets_x=6, baskets_y=3, total=7) == pytest.approx(expected)


def test_lift_of_independent_items_is_one():
    # 10 of 100 baskets hold x, 20 hold y; independence predicts 100 * 0.1 * 0.2 = 2 together.
    assert LiftMetric().score(2, 10, 20, 100) == pytest.approx(1.0)


def test_ranking_metric_is_abstract():
    with pytest.raises(TypeError):
        RankingMetric()  # type: ignore[abstract]  # instantiating the abstract base on purpose


@pytest.mark.parametrize(
    ("name", "metric_type"),
    [("count", CountMetric), ("confidence", ConfidenceMetric), ("lift", LiftMetric)],
)
def test_metric_by_name(name: str, metric_type: type[RankingMetric]):
    assert type(metric_by_name(name)) is metric_type


def test_the_metric_names_come_from_the_one_registry():
    assert metric_names() == tuple(METRICS) == ("count", "confidence", "lift")


@pytest.fixture
def with_jaccard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register :class:`JaccardMetric` the way a new metric is added: one more registry entry."""
    monkeypatch.setattr(metrics, "METRICS", MappingProxyType({**METRICS, "jaccard": JaccardMetric}))


@pytest.mark.usefixtures("with_jaccard")
def test_a_registered_metric_is_a_valid_choice_everywhere(
    tmp_path: Path, project_root: Path, graph: CooccurrenceGraph
):
    config = tmp_path / "config.toml"
    config.write_text(
        (project_root / "config.toml")
        .read_text(encoding="utf-8")
        .replace('default_metric     = "lift"', 'default_metric     = "jaccard"'),
        encoding="utf-8",
    )

    assert metric_names() == ("count", "confidence", "lift", "jaccard")
    assert type(metric_by_name("jaccard")) is JaccardMetric
    assert AppConfig.from_file(config).analytics.default_metric == "jaccard"
    # For jam (2 baskets): milk 2 / (2 + 6 - 2) = 1/3, eggs 1 / (2 + 3 - 1) = 1/4.
    assert ranking(recommend(graph, "jam", 3, metric_by_name("jaccard"))) == ["milk", "eggs"]


@pytest.mark.parametrize("name", ["jaccard", "Lift", "", " count"])
def test_unknown_metric_name_is_rejected(name: str):
    with pytest.raises(InvalidInputError, match="count, confidence, lift"):
        metric_by_name(name)


# --------------------------------------------------------------------------- ALG-1


def test_recommend_by_count(graph: CooccurrenceGraph):
    assert_rows(
        recommend(graph, "milk", 5, CountMetric()),
        [("bread", 3, 0.5, 0.875), ("eggs", 3, 0.5, SEVEN_SIXTHS), ("jam", 2, 1 / 3, SEVEN_SIXTHS)],
    )


def test_recommend_by_confidence_matches_count_order(graph: CooccurrenceGraph):
    by_confidence = recommend(graph, "milk", 5, ConfidenceMetric())

    assert by_confidence == recommend(graph, "milk", 5, CountMetric())


def test_recommend_by_lift_breaks_the_tie_by_name(graph: CooccurrenceGraph):
    rows = recommend(graph, "milk", 5, LiftMetric())

    assert ranking(rows) == ["eggs", "jam", "bread"]
    assert rows[0].lift == rows[1].lift


def test_every_row_carries_all_three_numbers(graph: CooccurrenceGraph):
    # bread (baskets_x = 4): milk 3 -> confidence 3/4, lift 3 * 7 / (4 * 6) = 0.875;
    # eggs 1 -> confidence 1/4, lift 1 * 7 / (4 * 3) = 7/12.
    assert_rows(
        recommend(graph, "bread", 5, LiftMetric()),
        [("milk", 3, 0.75, 0.875), ("eggs", 1, 0.25, 7 / 12)],
    )


def test_new_metric_needs_no_change_to_the_algorithm(graph: CooccurrenceGraph):
    # Jaccard for milk: eggs 3 / (6 + 3 - 3) = 0.5, bread 3 / (6 + 4 - 3) = 3/7,
    # jam 2 / (6 + 2 - 2) = 1/3.
    assert ranking(recommend(graph, "milk", 5, JaccardMetric())) == ["eggs", "bread", "jam"]


def test_k_limits_the_number_of_rows(graph: CooccurrenceGraph):
    assert ranking(recommend(graph, "milk", 1, LiftMetric())) == ["eggs"]
    assert recommend(graph, "milk", 0, LiftMetric()) == []


def test_negative_k_is_rejected(graph: CooccurrenceGraph):
    with pytest.raises(InvalidInputError):
        recommend(graph, "milk", -1, CountMetric())


def test_min_pair_count_drops_rare_neighbours(graph: CooccurrenceGraph):
    rows = recommend(graph, "milk", 5, LiftMetric(), min_pair_count=3)

    assert ranking(rows) == ["eggs", "bread"]


def test_a_min_pair_count_below_one_is_rejected(graph: CooccurrenceGraph):
    with pytest.raises(InvalidInputError, match="min_pair_count must be at least 1, got 0"):
        recommend(graph, "milk", 5, LiftMetric(), min_pair_count=0)


# --------------------------------------------------------------------------- no recommendations


def test_unknown_item_raises_record_not_found(graph: CooccurrenceGraph):
    with pytest.raises(RecordNotFoundError, match="tea"):
        recommend(graph, "tea", 5, CountMetric())


def test_threshold_above_every_weight_gives_an_empty_list(graph: CooccurrenceGraph):
    assert recommend(graph, "milk", 5, LiftMetric(), min_pair_count=4) == []


def test_item_without_neighbours_gives_an_empty_list():
    graph = CooccurrenceGraph.from_baskets([["honey"], ["milk", "bread"]])

    assert recommend(graph, "honey", 5, CountMetric()) == []
