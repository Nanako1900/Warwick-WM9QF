"""Cross-validation of the Python algorithms against SQL on the real dataset.

The graph and the algorithms (``AlgorithmService``) and the named SQL queries
(``BasketRepository.run_named``) compute the same things by unrelated routes, so agreement on
the real data is strong evidence that both are right.

- FR-5.7: every edge of the basket graph equals a row of Q08 with ``n = -1``.
- FR-4.11: recommendations equal Q09 for several items, thresholds and all three
  metrics: same items in the same order, same counts, confidence and lift within 1e-9.
- FR-5.10: three-item combinations equal Q13.
- FR-4.15: the member-level graph equals Q14.

Both sides name the items of a pair or triple in name order and order ties by those names;
``test_cross_validation_after_edits.py`` checks that this still holds after items are added
and renamed, when identifiers no longer follow the names.
"""

import pytest

from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import UNLIMITED
from basket_analytics.storage.repository import BasketRepository

pytestmark = pytest.mark.golden

TOLERANCE = 1e-9
RECOMMENDATIONS = 10


@pytest.fixture(scope="module")
def repository(real_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(real_db)


@pytest.fixture(scope="module")
def service(repository: BasketRepository) -> AlgorithmService:
    return AlgorithmService(repository)


def test_graph_edges_equal_q08(repository: BasketRepository, service: AlgorithmService):
    sql = repository.run_named("Q08", {"n": UNLIMITED}).rows

    python = service.top_pairs(len(sql) + 1)

    assert len(sql) == 6_260
    assert [(edge.first, edge.second, edge.weight) for edge in python] == list(sql)


@pytest.mark.parametrize("metric", ["count", "confidence", "lift"])
@pytest.mark.parametrize("item", ["sausage", "whole milk", "curd", "rolls/buns", "honey"])
@pytest.mark.parametrize("min_count", [1, 10, 30])
def test_recommendations_equal_q09(
    repository: BasketRepository, service: AlgorithmService, item: str, metric: str, min_count: int
):
    params = {"item": item, "n": RECOMMENDATIONS, "min_count": min_count, "metric": metric}
    sql = repository.run_named("Q09", params).rows

    python = [
        row.recommendation for row in service.recommend(item, RECOMMENDATIONS, metric, min_count)
    ]

    assert [(row.item, row.together) for row in python] == [(r[0], r[1]) for r in sql]
    for row, (_, _, confidence, lift) in zip(python, sql, strict=True):
        assert row.confidence == pytest.approx(confidence, abs=TOLERANCE)
        assert row.lift == pytest.approx(lift, abs=TOLERANCE)


def test_three_item_combinations_equal_q13(repository: BasketRepository, service: AlgorithmService):
    sql = repository.run_named("Q13", {"min_count": 10, "n": UNLIMITED}).rows

    python = service.frequent_triples(len(sql) + 1, 10)

    assert len(sql) == 33
    assert [(*triple.items, triple.together) for triple in python] == list(sql)


def test_member_level_graph_equals_q14(repository: BasketRepository, service: AlgorithmService):
    sql = repository.run_named("Q14", {"n": UNLIMITED}).rows

    python = service.top_pairs(len(sql) + 1, scope=Scope.MEMBER)

    assert len(sql) == 9_824
    assert [(edge.first, edge.second, edge.weight) for edge in python] == list(sql)
