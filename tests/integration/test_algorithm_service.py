"""Tests for AlgorithmService (FR-5.2, FR-5.5, FR-5.8, FR-5.10, FR-4.13, FR-4.15),
including a graph kept fresh after a write through another repository object.

FR-1.5: the service tests run twice, on the SQLite ``BasketRepository`` and on
``InMemoryBasketStore``. Data: ``tiny_clean.csv`` (tests/fixtures/README.md):

    basket 1 (member 1, 2015-01-05): bread, butter, milk (quantity 2)
    basket 2 (member 2, 2015-01-05): bread, butter, jam, milk
    basket 3 (member 1, 2015-01-12): bread, eggs, milk
    basket 4 (member 3, 2015-07-21): eggs

Edges: bread-milk 3; bread-butter 2, butter-milk 2; bread-eggs, eggs-milk, bread-jam,
butter-jam, jam-milk 1. Weighted degrees: bread 3+2+1+1 = 7, milk 7, butter 2+2+1 = 5,
jam 3, eggs 2. Triples: (bread, butter, milk) in baskets 1 and 2; four others once.
Members: 1 {bread, butter, eggs, milk}, 2 {bread, butter, jam, milk}, 3 {eggs}.
"""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from tests.support.data import import_frame
from tests.support.in_memory_store import InMemoryBasketStore

from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.graph import Edge
from basket_analytics.algorithms.metrics import LiftMetric
from basket_analytics.algorithms.recommend import HubItem, ItemTriple
from basket_analytics.algorithms.validation import (
    MAX_SHUFFLED_ROWS,
    MAX_TOTAL_SHUFFLED_ROWS,
    AssociationValidator,
)
from basket_analytics.analytics.algorithm_service import (
    AlgorithmService,
    AnnotatedRecommendation,
    Scope,
)
from basket_analytics.exceptions import InvalidInputError, RecordNotFoundError
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.store import BasketStore
from basket_analytics.validation import MAX_QUANTITY


def make_store(kind: str, tmp_path: Path, cleaned: pd.DataFrame) -> BasketStore:
    if kind == "memory":
        return InMemoryBasketStore(InMemoryBasketStore.rows_of(cleaned))
    database = DatabaseManager(tmp_path / "basket.db")
    database.create_schema()
    import_frame(database, cleaned)
    return BasketRepository(database)


@pytest.fixture(params=["sqlite", "memory"])
def service(
    request: pytest.FixtureRequest, tmp_path: Path, tiny_cleaned: pd.DataFrame
) -> AlgorithmService:
    return AlgorithmService(make_store(request.param, tmp_path, tiny_cleaned))


def items_of(rows: list[AnnotatedRecommendation]) -> list[str]:
    return [row.recommendation.item for row in rows]


# --------------------------------------------------------------------------- both stores


def test_recommend_by_count_and_by_lift(service: AlgorithmService):
    # milk is in 3 of 4 baskets: bread 3, butter 2, eggs 1, jam 1; lift bread, butter and jam
    # 4/3 (tie by name), eggs 2/3.
    by_count = service.recommend("milk", 5, "count")
    by_lift = service.recommend("milk", 5, LiftMetric())

    first = by_count[0].recommendation
    assert (first.item, first.together, first.confidence) == ("bread", 3, 1.0)
    assert first.lift == pytest.approx(4 / 3)
    assert items_of(by_count) == ["bread", "butter", "eggs", "jam"]
    assert items_of(by_lift) == ["bread", "butter", "jam", "eggs"]
    assert service.recommend(" Milk ", 5, "lift") == by_lift
    assert items_of(service.recommend("milk", 5, "count", min_pair_count=2)) == ["bread", "butter"]


def test_recommendations_are_unannotated_before_validation(service: AlgorithmService):
    rows = service.recommend("milk", 2, "lift")

    assert all(row.deviation is None and row.verdict is None for row in rows)


def test_unknown_item_and_bad_arguments(service: AlgorithmService):
    with pytest.raises(RecordNotFoundError, match="tea"):
        service.recommend("tea", 5, "lift")
    with pytest.raises(InvalidInputError, match="count, confidence, lift"):
        service.recommend("milk", 5, "jaccard")
    with pytest.raises(InvalidInputError):
        service.recommend("milk", -1, "lift")
    assert service.recommend("milk", 5, "lift", min_pair_count=4) == []


def test_top_pairs_and_hub_items(service: AlgorithmService):
    assert service.top_pairs(3) == [
        Edge("bread", "milk", 3),
        Edge("bread", "butter", 2),
        Edge("butter", "milk", 2),
    ]
    assert len(service.top_pairs(100)) == 8
    assert service.hub_items(3) == [
        HubItem("bread", 7, 4),
        HubItem("milk", 7, 4),
        HubItem("butter", 5, 3),
    ]


def test_frequent_triples(service: AlgorithmService):
    assert service.frequent_triples(2, 1) == [
        ItemTriple(("bread", "butter", "milk"), 2),
        ItemTriple(("bread", "butter", "jam"), 1),
    ]
    assert service.frequent_triples(10, 2) == [ItemTriple(("bread", "butter", "milk"), 2)]


def test_related_within(service: AlgorithmService):
    assert service.related_within("Eggs", 1) == {"eggs": 0, "bread": 1, "milk": 1}
    assert service.related_within("eggs", 2, min_weight=2) == {"eggs": 0}
    with pytest.raises(InvalidInputError):
        service.related_within("eggs", -1)


def test_linked_items_refuses_a_minimum_below_one_before_reading_the_data(
    monkeypatch: pytest.MonkeyPatch,
):
    store = InMemoryBasketStore([(1, "2015-01-05", "milk", 1)])
    monkeypatch.setattr(store, "data_version", lambda: pytest.fail("read the data"))

    with pytest.raises(InvalidInputError, match="min_weight must be at least 1, got 0"):
        AlgorithmService(store).linked_items(0)


def test_linked_items_counts_the_items_with_a_link_at_the_minimum(service: AlgorithmService):
    assert service.linked_items(1) == 5
    assert service.linked_items(2) == 3  # bread, butter and milk
    assert service.linked_items(4) == 0
    assert service.linked_items(1, Scope.MEMBER) == 5


def test_member_scope(service: AlgorithmService):
    # Members 1 and 2 both bought bread, butter and milk; eggs appears with member 1 only.
    assert service.top_pairs(3, scope=Scope.MEMBER) == [
        Edge("bread", "butter", 2),
        Edge("bread", "milk", 2),
        Edge("butter", "milk", 2),
    ]
    assert items_of(service.recommend("eggs", 5, "count", scope=Scope.MEMBER)) == [
        "bread",
        "butter",
        "milk",
    ]


@pytest.mark.parametrize(
    ("scope", "lines", "merged"),
    [
        # 12 raw rows (milk has quantity 2 in basket 1) become 11 basket lines.
        (Scope.BASKET, 11, 1),
        # By member: member 1 has 4 distinct items in 7 rows, member 2 has 4 in 4, member 3
        # has 1 in 1, so 9 lines and 3 merged rows.
        (Scope.MEMBER, 9, 3),
    ],
)
def test_validation_expands_quantities_into_raw_rows(
    service: AlgorithmService, scope: Scope, lines: int, merged: int
):
    result = service.validate_associations(shuffles=5, seed=3, scope=scope, min_pair_count=2)
    composition = {c.name: c.observed for c in result.composition}

    assert (composition["distinct_lines"], composition["merged_duplicates"]) == (lines, merged)
    assert result.repetitions == 5
    assert result.min_pair_count == 2


def test_validation_refuses_more_raw_rows_than_it_can_shuffle_before_expanding_them(
    monkeypatch: pytest.MonkeyPatch,
):
    # 501 lines of the largest quantity are 501,000 raw rows: one more line than the bound
    # allows. The check adds up the quantities, so no row is built and nothing is shuffled.
    lines = MAX_SHUFFLED_ROWS // MAX_QUANTITY + 1
    store = InMemoryBasketStore(
        (member, "2015-01-05", "milk", MAX_QUANTITY) for member in range(1, lines + 1)
    )
    validated: list[object] = []
    monkeypatch.setattr(AssociationValidator, "validate", lambda *args: validated.append(args))

    with pytest.raises(InvalidInputError, match=r"501,000 raw rows .* at most 500,000"):
        AlgorithmService(store).validate_associations(shuffles=3, seed=1)

    assert validated == []


def test_validation_refuses_more_rows_in_all_than_it_shuffles_before_expanding_them(
    monkeypatch: pytest.MonkeyPatch,
):
    # 101 lines of the largest quantity are 101,000 raw rows; 1,000 shuffles of them would
    # shuffle 101 million rows, above the limit of 100 million.
    lines = MAX_TOTAL_SHUFFLED_ROWS // (1_000 * MAX_QUANTITY) + 1
    store = InMemoryBasketStore(
        (member, "2015-01-05", "milk", MAX_QUANTITY) for member in range(1, lines + 1)
    )
    validated: list[object] = []
    monkeypatch.setattr(AssociationValidator, "validate", lambda *args: validated.append(args))

    with pytest.raises(InvalidInputError, match=r"101,000 raw rows .* 1,000 shuffles"):
        AlgorithmService(store).validate_associations(shuffles=1_000, seed=1)

    assert validated == []


def test_recommendations_carry_the_validation_of_their_scope(service: AlgorithmService):
    result = service.validate_associations(shuffles=5, seed=3, min_pair_count=2)

    rows = service.recommend("milk", 5, "count")
    bread, eggs = rows[0], rows[2]
    assert bread.deviation == result.deviation("bread", "milk")
    assert bread.verdict is not None  # 3 >= 2: frequent
    assert eggs.deviation is not None
    assert eggs.deviation.frequent_adjusted_p is None  # eggs-milk 1 < 2
    assert eggs.verdict is None  # not tested: no verdict from the family of all pairs
    assert (bread.pair_threshold, eggs.pair_threshold) == (2, 2)
    assert all(
        row.deviation is None for row in service.recommend("milk", 5, "count", scope=Scope.MEMBER)
    )


# --------------------------------------------------------------------------- graph freshness


def test_a_write_through_another_repository_is_seen(loaded_db: DatabaseManager):
    original = BasketRepository(loaded_db)
    service = AlgorithmService(original)
    before = original.data_version()
    assert "eggs" not in items_of(service.recommend("jam", 5, "count"))
    service.validate_associations(shuffles=3, seed=1)
    old_graph = service._snapshots[Scope.BASKET].graph  # white-box: the graph in use

    BasketRepository(loaded_db).add_line(3, date(2015, 7, 21), "jam")  # jam joins the eggs basket

    after = original.data_version()
    rows = service.recommend("jam", 5, "count")
    assert after.data_version > before.data_version
    assert after.instance_id == before.instance_id
    assert "eggs" in items_of(rows)
    assert all(row.deviation is None for row in rows)  # the validation described the old data
    new_graph = service._snapshots[Scope.BASKET].graph
    assert new_graph is not old_graph
    assert old_graph.weight("eggs", "jam") == 0  # the old graph was replaced, never changed
    assert new_graph.weight("eggs", "jam") == 1


def test_unchanged_data_reuse_the_same_graph(loaded_db: DatabaseManager):
    service = AlgorithmService(BasketRepository(loaded_db))
    service.top_pairs(1)
    graph = service._snapshots[Scope.BASKET].graph  # white-box: checks there is no rebuild

    service.hub_items(1)

    assert service._snapshots[Scope.BASKET].graph is graph


# --------------------------------------------------------------------------- saved results


def test_an_adopted_result_annotates_recommendations_like_a_computed_one(
    loaded_db: DatabaseManager,
):
    repository = BasketRepository(loaded_db)
    computed = AlgorithmService(repository).validate_associations(
        shuffles=5, seed=3, min_pair_count=2
    )
    fresh = AlgorithmService(repository)  # e.g. after a restart: knows nothing of the result

    fresh.adopt_validation(computed, repository.data_version())

    rows = fresh.recommend("milk", 5, "count")
    assert rows[0].deviation == computed.deviation("bread", "milk")
    member_rows = fresh.recommend("milk", 5, "count", scope=Scope.MEMBER)
    assert all(row.deviation is None for row in member_rows)


def test_an_adopted_result_for_other_data_is_ignored(loaded_db: DatabaseManager):
    repository = BasketRepository(loaded_db)
    version = repository.data_version()
    result = AlgorithmService(repository).validate_associations(shuffles=3, seed=1)
    repository.add_line(3, date(2015, 7, 21), "jam")
    fresh = AlgorithmService(repository)

    fresh.adopt_validation(result, version)

    assert all(row.deviation is None for row in fresh.recommend("milk", 5, "count"))


def test_annotation_gives_the_adjusted_p_and_verdict_of_bought_together_more_often(
    service: AlgorithmService,
):
    result = service.validate_associations(shuffles=5, seed=3, min_pair_count=2)

    bread = service.recommend("milk", 5, "count")[0]

    frequent = result.deviation("bread", "milk").frequent_adjusted_p
    assert frequent is not None
    assert bread.adjusted_p == frequent.positive  # bread-milk is in the frequent family
    # With 5 shuffles no adjusted p-value is below 1 / 6, above the 0.1 of "borderline".
    assert frequent.positive >= 1 / 6
    assert bread.verdict is AdjustedPVerdict.WITHIN_CHANCE


def test_a_pair_below_the_validation_threshold_is_not_tested(service: AlgorithmService):
    # eggs-milk share 1 basket, below the threshold 2: its p-value in the family of all pairs
    # must not be shown next to the frequent-pair p-values, so the pair gets no verdict.
    service.validate_associations(shuffles=5, seed=3, min_pair_count=2)

    eggs = next(
        row for row in service.recommend("milk", 5, "count") if row.recommendation.item == "eggs"
    )

    assert eggs.deviation is not None  # its z-score is still known
    assert (eggs.adjusted_p, eggs.verdict) == (None, None)
    assert eggs.pair_threshold == 2


def test_without_validation_there_is_no_adjusted_p_or_verdict(service: AlgorithmService):
    row = service.recommend("milk", 1, "count")[0]

    assert row.adjusted_p is None
    assert row.verdict is None
    assert row.pair_threshold is None
