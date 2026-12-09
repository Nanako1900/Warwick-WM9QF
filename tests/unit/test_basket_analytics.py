"""Tests for BasketAnalytics (FR-4.1 to FR-4.7, FR-4.10, FR-4.12, FR-4.14; T-AN-01 to T-AN-10).

T-STORE-01 (FR-1.5): every test here runs twice, once on the SQLite ``BasketRepository`` and
once on ``InMemoryBasketStore``, which answers the same named queries in plain Python. The
expected values are worked out by hand in tests/fixtures/README.md.
"""

from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from tests.support.data import import_frame
from tests.support.in_memory_store import InMemoryBasketStore

from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.exceptions import InvalidInputError, StorageError
from basket_analytics.models import (
    BasketItems,
    BasketLine,
    DatasetSummary,
    DataVersion,
    MemberItems,
    QueryResult,
    SqlValue,
)
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.store import BasketStore

STORES = ["sqlite", "memory"]


def make_store(kind: str, tmp_path: Path, cleaned: pd.DataFrame | None) -> BasketStore:
    if kind == "memory":
        return InMemoryBasketStore([] if cleaned is None else InMemoryBasketStore.rows_of(cleaned))
    database = DatabaseManager(tmp_path / "basket.db")
    database.create_schema()
    if cleaned is not None:
        import_frame(database, cleaned)
    return BasketRepository(database)


@pytest.fixture(params=STORES)
def store(
    request: pytest.FixtureRequest, tmp_path: Path, tiny_cleaned: pd.DataFrame
) -> BasketStore:
    return make_store(request.param, tmp_path, tiny_cleaned)


@pytest.fixture
def analytics(store: BasketStore) -> BasketAnalytics:
    return BasketAnalytics(store)


@pytest.fixture(params=STORES)
def empty_analytics(request: pytest.FixtureRequest, tmp_path: Path) -> BasketAnalytics:
    return BasketAnalytics(make_store(request.param, tmp_path, None))


def rows(frame: pd.DataFrame) -> list[tuple[Any, ...]]:
    return list(frame.itertuples(index=False, name=None))


def rounded(frame: pd.DataFrame, digits: int = 4) -> list[tuple[Any, ...]]:
    return [
        tuple(round(value, digits) if isinstance(value, float) else value for value in row)
        for row in rows(frame)
    ]


# ------------------------------------------------------------------------------- T-STORE-01


@pytest.mark.parametrize("store_type", [BasketRepository, InMemoryBasketStore])
def test_store_01_both_stores_satisfy_the_protocol_without_inheriting_it(store_type: type):
    assert BasketStore not in store_type.__mro__
    for method in (
        "data_version",
        "iter_baskets",
        "iter_member_items",
        "iter_basket_lines",
        "run_named",
    ):
        assert callable(getattr(store_type, method))


def test_store_01_repository_is_a_basket_store(tmp_db: DatabaseManager):
    store: BasketStore = BasketRepository(tmp_db)  # checked structurally by pyright too

    assert isinstance(store, BasketStore)


def test_store_01_both_stores_yield_the_same_baskets_and_member_item_sets(store: BasketStore):
    assert [(basket.basket_key, basket.items) for basket in store.iter_baskets()] == [
        ("1_2015-01-05", frozenset({"bread", "butter", "milk"})),
        ("2_2015-01-05", frozenset({"bread", "butter", "jam", "milk"})),
        ("1_2015-01-12", frozenset({"bread", "eggs", "milk"})),
        ("3_2015-07-21", frozenset({"eggs"})),
    ]
    assert list(store.iter_member_items()) == [
        MemberItems(1, frozenset({"bread", "butter", "eggs", "milk"})),
        MemberItems(2, frozenset({"bread", "butter", "jam", "milk"})),
        MemberItems(3, frozenset({"eggs"})),
    ]


def test_store_01_both_stores_yield_every_line_in_basket_then_item_order(store: BasketStore):
    lines = list(store.iter_basket_lines())

    # Item ids: bread 1, butter 2, eggs 3, jam 4, milk 5 (tests/fixtures/README.md).
    assert [(line.basket_id, line.item_id, line.quantity) for line in lines] == [
        (1, 1, 1),
        (1, 2, 1),
        (1, 5, 2),
        (2, 1, 1),
        (2, 2, 1),
        (2, 4, 1),
        (2, 5, 1),
        (3, 1, 1),
        (3, 3, 1),
        (3, 5, 1),
        (4, 3, 1),
    ]
    assert lines[2] == BasketLine(1, "1_2015-01-05", 1, date(2015, 1, 5), 5, "milk", 2)
    assert sum(line.quantity for line in lines) == BasketAnalytics(store).summary().units == 12


def test_in_memory_store_reports_the_query_it_does_not_implement():
    with pytest.raises(NotImplementedError, match="does not implement Q11"):
        InMemoryBasketStore([]).run_named("Q11", {"n": 3})


# ---------------------------------------------------------------------------- T-AN-01 .. 07


def test_an_01_summary(analytics: BasketAnalytics):
    assert analytics.summary() == DatasetSummary(
        units=12,
        basket_lines=11,
        members=3,
        items=5,
        baskets=4,
        first_date=date(2015, 1, 5),
        last_date=date(2015, 7, 21),
    )


def test_an_02_most_and_least_purchased_items(analytics: BasketAnalytics):
    assert rows(analytics.top_items(3)) == [("milk", 4, 3), ("bread", 3, 3), ("butter", 2, 2)]
    assert rows(analytics.bottom_items()) == [
        ("jam", 1, 1),
        ("butter", 2, 2),
        ("eggs", 2, 2),
        ("bread", 3, 3),
        ("milk", 4, 3),
    ]
    assert list(analytics.top_items(1).columns) == ["item", "units", "baskets"]


def test_an_03_most_active_members_and_per_member_activity(analytics: BasketAnalytics):
    assert rows(analytics.top_members(2)) == [(1, 2, 7), (2, 1, 4)]
    assert rows(analytics.member_features()) == [
        (1, 2, 7, 4, "2015-01-05", "2015-01-12"),
        (2, 1, 4, 4, "2015-01-05", "2015-01-05"),
        (3, 1, 1, 1, "2015-07-21", "2015-07-21"),
    ]


def test_an_04_baskets_per_month_and_per_day(analytics: BasketAnalytics):
    monthly = analytics.monthly_baskets()

    assert list(monthly.columns) == ["month", "baskets", "change"]
    assert rows(monthly[["month", "baskets"]]) == [("2015-01", 3), ("2015-07", 1)]
    assert pd.isna(monthly["change"].iloc[0])
    assert monthly["change"].iloc[1] == -2
    assert rows(analytics.daily_baskets()) == [
        ("2015-01-05", 2),
        ("2015-01-12", 1),
        ("2015-07-21", 1),
    ]


def test_an_05_basket_size_distribution(analytics: BasketAnalytics):
    assert rows(analytics.basket_sizes()) == [(1, 1), (3, 2), (4, 1)]


def test_an_06_most_common_pairs(analytics: BasketAnalytics):
    assert rows(analytics.top_pairs()) == [
        ("bread", "milk", 3),
        ("bread", "butter", 2),
        ("butter", "milk", 2),
        ("bread", "eggs", 1),
        ("bread", "jam", 1),
        ("butter", "jam", 1),
        ("eggs", "milk", 1),
        ("jam", "milk", 1),
    ]
    assert len(analytics.top_pairs(2)) == 2


def test_an_07_also_bought_by_count_breaks_ties_by_name(analytics: BasketAnalytics):
    frame = analytics.also_bought("milk", metric="count", min_count=1)

    assert list(frame.columns) == ["item", "together", "confidence", "lift"]
    assert rounded(frame) == [
        ("bread", 3, 1.0, 1.3333),
        ("butter", 2, 0.6667, 1.3333),
        ("eggs", 1, 0.3333, 0.6667),
        ("jam", 1, 0.3333, 1.3333),
    ]


def test_an_07_also_bought_by_lift_with_a_three_way_tie(analytics: BasketAnalytics):
    frame = analytics.also_bought("milk", metric="lift", min_count=1, n=3)

    # 3*4/(3*3) = 2*4/(3*2) = 1*4/(3*1) = 4/3 exactly; eggs is 1*4/(3*2) = 2/3.
    assert [item for item, *_ in rows(frame)] == ["bread", "butter", "jam"]
    assert len(set(frame["lift"])) == 1


def test_an_07_also_bought_by_confidence_and_minimum_count(analytics: BasketAnalytics):
    frame = analytics.also_bought("milk", metric="confidence", min_count=2)

    assert rounded(frame) == [("bread", 3, 1.0, 1.3333), ("butter", 2, 0.6667, 1.3333)]


def test_also_bought_unknown_item_is_empty(analytics: BasketAnalytics):
    assert analytics.also_bought("caviar", metric="lift", min_count=1).empty


def test_member_level_pairs(analytics: BasketAnalytics):
    frame = analytics.member_pairs()

    assert list(frame.columns) == ["item_a", "item_b", "members_together"]
    # Members 1 and 2 share bread, butter and milk; basket-level (bread, butter) is also 2,
    # but member-level (butter, eggs) exists only because member 1 bought them on two days.
    assert rows(frame) == [
        ("bread", "butter", 2),
        ("bread", "milk", 2),
        ("butter", "milk", 2),
        ("bread", "eggs", 1),
        ("bread", "jam", 1),
        ("butter", "eggs", 1),
        ("butter", "jam", 1),
        ("eggs", "milk", 1),
        ("jam", "milk", 1),
    ]
    assert rows(analytics.member_pairs(2)) == [("bread", "butter", 2), ("bread", "milk", 2)]


def test_top_triples(analytics: BasketAnalytics):
    assert rows(analytics.top_triples()) == [
        ("bread", "butter", "milk", 2),
        ("bread", "butter", "jam", 1),
        ("bread", "eggs", "milk", 1),
        ("bread", "jam", "milk", 1),
        ("butter", "jam", "milk", 1),
    ]
    assert rows(analytics.top_triples(min_count=2)) == [("bread", "butter", "milk", 2)]


# ---------------------------------------------------------------------------- T-AN-08 .. 10


def test_an_08_every_analysis_on_an_empty_store_returns_an_empty_table(
    empty_analytics: BasketAnalytics,
):
    assert empty_analytics.summary() == DatasetSummary(0, 0, 0, 0, 0, None, None)
    tables = [
        empty_analytics.top_items(),
        empty_analytics.bottom_items(),
        empty_analytics.top_members(),
        empty_analytics.member_features(),
        empty_analytics.monthly_baskets(),
        empty_analytics.daily_baskets(),
        empty_analytics.basket_sizes(),
        empty_analytics.top_pairs(),
        empty_analytics.also_bought("milk", metric="lift", min_count=1),
        empty_analytics.repeat_purchasers(),
        empty_analytics.top_triples(),
        empty_analytics.member_pairs(),
        empty_analytics.basket_transactions(),
    ]
    for table in tables:
        assert table.empty
        assert len(table.columns) >= 2


def test_an_09_repeat_purchasers(analytics: BasketAnalytics):
    # Member 1 bought milk and bread in both of their baskets; others have one basket each.
    assert rows(analytics.repeat_purchasers()) == [(1, 2)]
    assert list(analytics.repeat_purchasers().columns) == ["member_id", "repeated_items"]


def test_an_10_ai_ready_tables(analytics: BasketAnalytics):
    features = analytics.member_features()
    transactions = analytics.basket_transactions()

    assert list(features.columns) == [
        "member_id",
        "baskets",
        "units",
        "distinct_items",
        "first_date",
        "last_date",
    ]
    assert len(features) == analytics.summary().members
    assert list(transactions.columns) == ["basket_key", "member_id", "basket_date", "items"]
    assert rows(transactions) == [
        ("1_2015-01-05", 1, "2015-01-05", "bread;butter;milk"),
        ("2_2015-01-05", 2, "2015-01-05", "bread;butter;jam;milk"),
        ("1_2015-01-12", 1, "2015-01-12", "bread;eggs;milk"),
        ("3_2015-07-21", 3, "2015-07-21", "eggs"),
    ]
    assert len(transactions) == analytics.summary().baskets


# ------------------------------------------------------------------------------ validation


@pytest.mark.parametrize("n", [0, -1, -5])
def test_n_must_be_positive(analytics: BasketAnalytics, n: int):
    with pytest.raises(InvalidInputError, match="n must be"):
        analytics.top_items(n)


def test_also_bought_rejects_unknown_metric_and_bad_minimum(analytics: BasketAnalytics):
    with pytest.raises(InvalidInputError, match="metric"):
        analytics.also_bought("milk", metric="jaccard", min_count=1)
    with pytest.raises(InvalidInputError, match="min_count"):
        analytics.also_bought("milk", metric="lift", min_count=0)
    with pytest.raises(InvalidInputError, match="min_count"):
        analytics.top_triples(min_count=0)


class MalformedStore:
    """A store whose overview has a text where a count should be."""

    def data_version(self) -> DataVersion:
        return DataVersion("broken", 0)

    def iter_baskets(self) -> Iterator[BasketItems]:
        return iter(())

    def iter_member_items(self) -> Iterator[MemberItems]:
        return iter(())

    def iter_basket_lines(self) -> Iterator[BasketLine]:
        return iter(())

    def run_named(self, query_id: str, params: Mapping[str, SqlValue] | None = None) -> QueryResult:
        del query_id, params  # every query gets the same broken answer
        return QueryResult(("units",), (("many", 0, 0, 0, 0, None, None),))


def test_malformed_store_output_raises_storage_error():
    with pytest.raises(StorageError, match="'many'"):
        BasketAnalytics(MalformedStore()).summary()
