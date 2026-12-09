"""T-DB-05: retrieval by member, date and item uses an index on the real data (FR-3.8).

The plans are taken for the exact statement ``find_lines`` runs, on the real dataset after
the ``ANALYZE`` that ``replace_all`` performs (docs/03 §4). ``find_lines`` reads the
``v_basket_lines`` view, so the plan names the view's aliases (``b``, ``bi``, ``i``) rather
than the tables. A full scan shows as ``SCAN``, with or without "USING INDEX", so the test
asserts the access kind per table instead of looking for "USING INDEX".
"""

from datetime import date

import pytest

from basket_analytics.models import BasketFilter
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.reader import find_lines_query

pytestmark = pytest.mark.golden

VIEW_ALIASES = {"b": "baskets", "bi": "basket_items", "i": "items"}
TRANSACTION_TABLES = {"baskets", "basket_items"}
ACCESS_KINDS = {"SCAN", "SEARCH"}


def query_plan(database: DatabaseManager, basket_filter: BasketFilter) -> list[str]:
    sql, parameters = find_lines_query(basket_filter, limit=50, offset=0)
    with database.connection() as connection:
        plan = connection.execute("EXPLAIN QUERY PLAN " + sql, parameters).fetchall()
    return [str(row[3]) for row in plan]


def table_accesses(plan: list[str]) -> list[tuple[str, str]]:
    """``(SCAN or SEARCH, table)`` for every table access, with view aliases resolved."""
    accesses: list[tuple[str, str]] = []
    for detail in plan:
        kind, name, *_ = detail.split()
        if kind in ACCESS_KINDS:
            accesses.append((kind, VIEW_ALIASES.get(name, name)))
    return accesses


def test_statistics_are_present(real_db: DatabaseManager):
    with real_db.connection() as connection:
        analysed = {row[0] for row in connection.execute("SELECT tbl FROM sqlite_stat1")}

    assert analysed >= TRANSACTION_TABLES


@pytest.mark.parametrize(
    ("basket_filter", "index"),
    [
        (BasketFilter(member_id=1808), "sqlite_autoindex_baskets_1"),
        (BasketFilter(date_from=date(2015, 7, 21), date_to=date(2015, 7, 21)), "idx_baskets_date"),
        (BasketFilter(date_from=date(2015, 1, 1), date_to=date(2015, 1, 31)), "idx_baskets_date"),
        (BasketFilter(item_contains="milk"), "idx_basket_items_item"),
    ],
    ids=["member", "single-day", "date-range", "item"],
)
def test_db_05_retrieval_searches_instead_of_scanning(
    real_db: DatabaseManager, basket_filter: BasketFilter, index: str
):
    plan = query_plan(real_db, basket_filter)
    accesses = table_accesses(plan)

    assert {table for kind, table in accesses if kind == "SEARCH"} >= TRANSACTION_TABLES, plan
    assert [access for access in accesses if access[1] in TRANSACTION_TABLES] == [
        access for access in accesses if access[1] in TRANSACTION_TABLES and access[0] == "SEARCH"
    ], plan
    assert any(index in detail for detail in plan), plan
