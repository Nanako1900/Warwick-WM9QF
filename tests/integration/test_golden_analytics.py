"""Golden tests: analytics and named queries on the real dataset (docs/05 §3.2, FR-4.1 to 4.15).

Every figure in docs/05 §3.2, plus the query-based figures of §3.3 (pairs, triples,
member-level pairs, sausage recommendations) and the AI-ready table sizes of FR-4.12.
"""

from datetime import date
from typing import Any

import pandas as pd
import pytest

from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.models import DatasetSummary
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import UNLIMITED
from basket_analytics.storage.repository import BasketRepository

pytestmark = pytest.mark.golden


@pytest.fixture(scope="module")
def repository(real_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(real_db)


@pytest.fixture(scope="module")
def analytics(repository: BasketRepository) -> BasketAnalytics:
    return BasketAnalytics(repository)


def rows(frame: pd.DataFrame) -> list[tuple[Any, ...]]:
    return list(frame.itertuples(index=False, name=None))


def test_overview(analytics: BasketAnalytics):
    summary = analytics.summary()

    assert summary == DatasetSummary(
        units=38_765,
        basket_lines=38_006,
        members=3_898,
        items=167,
        baskets=14_963,
        first_date=date(2014, 1, 1),
        last_date=date(2015, 12, 30),
    )
    assert round(summary.basket_lines / summary.baskets, 3) == 2.540
    assert round(summary.units / summary.baskets, 3) == 2.591


def test_most_purchased_items(analytics: BasketAnalytics):
    assert rows(analytics.top_items(5)) == [
        ("whole milk", 2_502, 2_363),
        ("other vegetables", 1_898, 1_827),
        ("rolls/buns", 1_716, 1_646),
        ("soda", 1_514, 1_453),
        ("yogurt", 1_334, 1_285),
    ]


def test_least_purchased_items_with_alphabetical_ties(analytics: BasketAnalytics):
    assert [row[:2] for row in rows(analytics.bottom_items(5))] == [
        ("kitchen utensil", 1),
        ("preservation products", 1),
        ("baby cosmetics", 3),
        ("bags", 4),
        ("frozen chicken", 5),
    ]
    all_items = analytics.bottom_items()
    assert list(all_items.loc[all_items["units"] == 5, "item"]) == [
        "frozen chicken",
        "make up remover",
        "rubbing alcohol",
        "toilet cleaner",
    ]


def test_most_active_members(analytics: BasketAnalytics):
    top = rows(analytics.top_members(6))

    assert {member for member, baskets, _ in top[:5] if baskets == 11} == {
        1379,
        2193,
        2271,
        3737,
        4338,
    }
    assert top[5][1] == 10
    # Ties on baskets are broken by units, then by member number (1379 and 4338: 28 units).
    assert top[:5] == [
        (3737, 11, 33),
        (2271, 11, 31),
        (1379, 11, 28),
        (4338, 11, 28),
        (2193, 11, 27),
    ]


def test_member_activity(analytics: BasketAnalytics):
    features = analytics.member_features()
    member, baskets, units, *_ = max(rows(features), key=lambda row: row[2])

    assert (member, units, baskets) == (3180, 36, 10)
    assert features["baskets"].min() == 1
    assert round(features["baskets"].mean(), 2) == 3.84
    assert features["baskets"].max() == 11


def test_baskets_per_month(analytics: BasketAnalytics):
    monthly = {
        month: (baskets, change) for month, baskets, change in rows(analytics.monthly_baskets())
    }
    counts = {month: baskets for month, (baskets, _) in monthly.items()}

    assert len(monthly) == 24
    assert min(counts.items(), key=lambda entry: entry[1]) == ("2015-12", 539)
    assert max(counts.items(), key=lambda entry: entry[1]) == ("2014-05", 711)
    assert counts["2014-01"] == 665
    assert pd.isna(monthly["2014-01"][1])
    assert monthly["2014-02"] == (623, -42)


def test_baskets_per_day(analytics: BasketAnalytics):
    daily = analytics.daily_baskets()

    assert len(daily) == 728
    assert daily["baskets"].sum() == 14_963


def test_basket_size_distribution(analytics: BasketAnalytics):
    assert rows(analytics.basket_sizes()) == [
        (1, 205),
        (2, 10_012),
        (3, 2_727),
        (4, 1_273),
        (5, 338),
        (6, 179),
        (7, 113),
        (8, 96),
        (9, 19),
        (10, 1),
    ]


def test_repeat_purchasers(analytics: BasketAnalytics):
    assert len(analytics.repeat_purchasers()) == 1_789


def test_q08_every_pair(repository: BasketRepository, analytics: BasketAnalytics):
    pairs = repository.run_named("Q08", {"n": UNLIMITED}).rows

    assert len(pairs) == 6_260
    assert sum(int(row[2]) for row in pairs if isinstance(row[2], int)) == 37_686
    assert rows(analytics.top_pairs(3)) == [
        ("other vegetables", "whole milk", 222),
        ("rolls/buns", "whole milk", 209),
        ("soda", "whole milk", 174),
    ]


def test_q13_triples(analytics: BasketAnalytics):
    assert rows(analytics.top_triples(3)) == [
        ("sausage", "whole milk", "yogurt", 22),
        ("rolls/buns", "whole milk", "yogurt", 20),
        ("other vegetables", "rolls/buns", "whole milk", 18),
    ]
    assert len(analytics.top_triples(min_count=10)) == 33


def test_q14_member_level_pairs(repository: BasketRepository):
    pairs = repository.run_named("Q14", {"n": UNLIMITED}).rows

    assert len(pairs) == 9_824
    assert pairs[0] == ("other vegetables", "whole milk", 746)


def test_member_level_pairs_through_analytics(analytics: BasketAnalytics):
    assert len(analytics.member_pairs()) == 9_824
    assert rows(analytics.member_pairs(1)) == [("other vegetables", "whole milk", 746)]


def test_sausage_recommendations(analytics: BasketAnalytics):
    items = analytics.top_items().set_index("item")
    by_count = analytics.also_bought("sausage", metric="count", min_count=1, n=5)
    lift_10 = analytics.also_bought("sausage", metric="lift", min_count=10, n=3)
    lift_30 = analytics.also_bought("sausage", metric="lift", min_count=30, n=3)

    assert items.loc["sausage", "baskets"] == 903
    assert rows(by_count[["item", "together"]]) == [
        ("whole milk", 134),
        ("other vegetables", 90),
        ("soda", 89),
        ("yogurt", 86),
        ("rolls/buns", 80),
    ]
    assert [(item, round(lift, 2)) for item, _, _, lift in rows(lift_10)] == [
        ("cake bar", 1.80),
        ("beverages", 1.54),
        ("pasta", 1.51),
    ]
    assert [(item, round(lift, 2)) for item, _, _, lift in rows(lift_30)] == [
        ("curd", 1.45),
        ("frozen vegetables", 1.23),
        ("bottled beer", 1.22),
    ]


def test_iter_basket_lines_covers_every_line_and_unit(repository: BasketRepository):
    lines = list(repository.iter_basket_lines())
    order = [(line.basket_id, line.item_id) for line in lines]

    assert len(lines) == 38_006
    assert sum(line.quantity for line in lines) == 38_765
    assert order == sorted(order)


def test_ai_ready_tables(analytics: BasketAnalytics):
    features = analytics.member_features()
    transactions = analytics.basket_transactions()

    assert len(features) == 3_898
    assert len(transactions) == 14_963
    assert transactions["basket_key"].is_unique
    assert all(items.split(";") == sorted(items.split(";")) for items in transactions["items"])
    assert transactions["items"].str.count(";").add(1).sum() == 38_006
