"""Tests for the named query library (FR-3.7).

Expected rows are worked out by hand from ``tiny_clean.csv`` in tests/fixtures/README.md.
"""

import re
from datetime import date

import pytest

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import SqlValue
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import UNLIMITED, NamedQuery, QueryLibrary
from basket_analytics.storage.repository import BasketRepository

QUERY_IDS = tuple(f"Q{number:02d}" for number in range(1, 15))
PLACEHOLDER = re.compile(r":([a-z_]+)")

# Parameters, expected columns and row count of every query on tiny_clean.csv.
QUERY_CASES: dict[str, tuple[dict[str, SqlValue], tuple[str, ...], int]] = {
    "Q01": (
        {},
        ("units", "basket_lines", "members", "items", "baskets", "first_date", "last_date"),
        1,
    ),
    "Q02": ({"n": 3}, ("item", "units", "baskets"), 3),
    "Q03": ({"n": UNLIMITED}, ("item", "units", "baskets"), 5),
    "Q04": ({"n": 10}, ("member_id", "baskets", "units"), 3),
    "Q05": ({}, ("month", "baskets", "change"), 2),
    "Q06": ({}, ("day", "baskets"), 3),
    "Q07": ({}, ("basket_size", "baskets"), 3),
    "Q08": ({"n": UNLIMITED}, ("item_a", "item_b", "baskets_together"), 8),
    "Q09": (
        {"item": "milk", "min_count": 1, "metric": "lift", "n": UNLIMITED},
        ("item", "together", "confidence", "lift"),
        4,
    ),
    "Q10": ({"n": UNLIMITED}, ("member_id", "repeated_items"), 1),
    "Q11": ({"n": 3}, ("month", "rank", "item", "units"), 4),
    "Q12": (
        {},
        ("member_id", "baskets", "units", "distinct_items", "first_date", "last_date"),
        3,
    ),
    "Q13": (
        {"min_count": 1, "n": UNLIMITED},
        ("item_a", "item_b", "item_c", "baskets_together"),
        5,
    ),
    "Q14": ({"n": UNLIMITED}, ("item_a", "item_b", "members_together"), 9),
}


@pytest.fixture
def repository(loaded_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(loaded_db)


def test_library_holds_q01_to_q14_in_order():
    library = QueryLibrary()

    assert tuple(query.query_id for query in library) == QUERY_IDS
    for query in library:
        assert query.title
        assert query.purpose
        assert query.sql.strip()


def test_the_requirement_ids_are_kept_apart_from_the_purpose():
    library = QueryLibrary()

    for query in library:
        assert "FR-" not in query.purpose
        assert "requirements" not in query.purpose
        assert query.requirement
    assert library.get("Q05").traced_purpose == (
        "Baskets in each month and the change from the previous month, using LAG (FR-4.4)."
    )
    assert library.get("Q12").traced_purpose.endswith("(FR-4.3, FR-4.12).")
    assert library.get("Q11").traced_purpose.endswith("using RANK() (beyond the requirements).")


@pytest.mark.parametrize("query_id", QUERY_IDS)
def test_declared_parameters_match_the_placeholders(query_id: str):
    query = QueryLibrary().get(query_id)

    assert set(PLACEHOLDER.findall(query.sql)) == set(query.parameters)


@pytest.mark.parametrize("query_id", ["Q02", "Q03", "Q04", "Q08", "Q09", "Q10", "Q13", "Q14"])
def test_every_limited_query_uses_limit_n(query_id: str):
    assert "LIMIT :n" in QueryLibrary().get(query_id).sql


def test_unknown_query_id_is_rejected():
    with pytest.raises(InvalidInputError, match="Q99"):
        QueryLibrary().get("Q99")


def test_bind_requires_exactly_the_declared_parameters():
    query = NamedQuery("QX", "Title", "Purpose", "SELECT :a, :b", ("a", "b"), requirement="FR-0")

    assert query.bind({"a": 1, "b": "two"}) == {"a": 1, "b": "two"}
    with pytest.raises(InvalidInputError, match=r"missing.*'b'"):
        query.bind({"a": 1})
    with pytest.raises(InvalidInputError, match=r"unexpected.*'c'"):
        query.bind({"a": 1, "b": 2, "c": 3})


def test_bind_without_parameters_accepts_none():
    query = NamedQuery("QX", "Title", "Purpose", "SELECT 1", requirement="FR-0")

    assert query.bind(None) == {}


@pytest.mark.parametrize("query_id", QUERY_IDS)
def test_qry_01_every_query_runs_with_the_expected_columns(
    repository: BasketRepository, query_id: str
):
    params, columns, row_count = QUERY_CASES[query_id]

    result = repository.run_named(query_id, params)

    assert result.columns == columns
    assert len(result.rows) == row_count


def test_q05_month_on_month_change_uses_lag(repository: BasketRepository):
    assert repository.run_named("Q05").rows == (("2015-01", 3, None), ("2015-07", 1, -2))


def test_q11_ranks_items_by_units_within_each_month(repository: BasketRepository):
    assert repository.run_named("Q11", {"n": 3}).rows == (
        ("2015-01", 1, "milk", 4),
        ("2015-01", 2, "bread", 3),
        ("2015-01", 3, "butter", 2),
        ("2015-07", 1, "eggs", 1),
    )


def test_q14_counts_members_not_baskets(repository: BasketRepository):
    assert repository.run_named("Q14", {"n": UNLIMITED}).rows == (
        ("bread", "butter", 2),
        ("bread", "milk", 2),
        ("butter", "milk", 2),
        ("bread", "eggs", 1),
        ("bread", "jam", 1),
        ("butter", "eggs", 1),
        ("butter", "jam", 1),
        ("eggs", "milk", 1),
        ("jam", "milk", 1),
    )


def test_limit_n_caps_the_rows_and_minus_one_means_all(repository: BasketRepository):
    assert len(repository.run_named("Q08", {"n": 2}).rows) == 2
    assert len(repository.run_named("Q08", {"n": UNLIMITED}).rows) == 8


def test_qry_02_item_ties_are_broken_by_name(repository: BasketRepository):
    top = repository.run_named("Q02", {"n": UNLIMITED}).rows
    bottom = repository.run_named("Q03", {"n": UNLIMITED}).rows

    # butter and eggs both have 2 units: alphabetical in both directions.
    assert [row[0] for row in top] == ["milk", "bread", "butter", "eggs", "jam"]
    assert [row[0] for row in bottom] == ["jam", "butter", "eggs", "bread", "milk"]


def test_qry_02_member_ties_are_broken_by_units_then_member(repository: BasketRepository):
    # Member 9 shops on the first day, so its basket is created after member 3's but with
    # an earlier date; members 3 and 9 then tie on both baskets (1) and units (1).
    repository.add_line(9, date(2015, 1, 5), "jam")

    rows = repository.run_named("Q04", {"n": UNLIMITED}).rows

    assert rows == ((1, 2, 7), (2, 1, 4), (3, 1, 1), (9, 1, 1))


@pytest.fixture
def late_apple(repository: BasketRepository) -> BasketRepository:
    """``tiny_clean.csv`` and "apple" in the eggs basket (3_2015-07-21).

    Apple sorts first by name but gets the last identifier (6), so wherever it ties, the
    identifier order the database meets the rows in is the opposite of the name order the
    queries document: with jam on 1 unit in 1 basket, with bread and milk next to eggs, and
    with eggs as July's best seller.
    """
    repository.add_line(3, date(2015, 7, 21), "apple")
    return repository


@pytest.mark.parametrize(
    ("query_id", "params", "expected"),
    [
        ("Q02", {"n": UNLIMITED}, ["milk", "bread", "butter", "eggs", "apple", "jam"]),
        ("Q03", {"n": UNLIMITED}, ["apple", "jam", "butter", "eggs", "bread", "milk"]),
        (
            "Q09",
            {"item": "eggs", "min_count": 1, "metric": "count", "n": UNLIMITED},
            ["apple", "bread", "milk"],
        ),
        ("Q11", {"n": 3}, ["milk", "bread", "butter", "apple", "eggs"]),
    ],
)
def test_item_ties_follow_the_names_not_the_identifiers(
    late_apple: BasketRepository, query_id: str, params: dict[str, SqlValue], expected: list[str]
):
    result = late_apple.run_named(query_id, params)
    item = result.columns.index("item")

    assert [row[item] for row in result.rows] == expected


@pytest.fixture
def members_in_reverse(tmp_db: DatabaseManager) -> BasketRepository:
    """Members 50, 40, 30, 20 and 10, created in that order, each with milk on two days: they
    tie on every count, and the database meets them highest number first."""
    repository = BasketRepository(tmp_db)
    for member in (50, 40, 30, 20, 10):
        repository.add_line(member, date(2015, 1, 5), "milk")
        repository.add_line(member, date(2015, 1, 6), "milk")
    return repository


@pytest.mark.parametrize("query_id", ["Q04", "Q10"])
def test_member_ties_follow_the_member_numbers(members_in_reverse: BasketRepository, query_id: str):
    rows = members_in_reverse.run_named(query_id, {"n": UNLIMITED}).rows

    assert [row[0] for row in rows] == [10, 20, 30, 40, 50]


def test_run_named_rejects_wrong_parameters(repository: BasketRepository):
    with pytest.raises(InvalidInputError, match="missing"):
        repository.run_named("Q02")
    with pytest.raises(InvalidInputError, match="Q00"):
        repository.run_named("Q00", {})
