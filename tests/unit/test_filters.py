"""Tests for turning a BasketFilter into a WHERE clause (docs/03 §6, FR-3.9, FR-4.8, FR-4.9).

These check the generated SQL text and parameters; the behaviour of each filter against a
database is tested through ``find_lines`` in ``test_repository_reads.py``.
"""

from datetime import date

import pytest

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import BasketFilter
from basket_analytics.storage.filters import WhereClause, build_where, like_pattern

ITEM_MATCH = "item_id IN (SELECT item_id FROM items WHERE name LIKE ? ESCAPE '\\')"
SIZE_SUBQUERY = "basket_id IN (SELECT basket_id FROM v_basket_summary WHERE distinct_items"


def test_empty_filter_gives_no_where_clause():
    assert build_where(BasketFilter()) == WhereClause("", ())


def test_member_filter_binds_the_member():
    assert build_where(BasketFilter(member_id=1808)) == WhereClause("WHERE member_id = ?", (1808,))


def test_item_filter_uses_like_with_escape_and_binds_a_pattern():
    clause = build_where(BasketFilter(item_contains="milk"))

    assert clause == WhereClause(f"WHERE {ITEM_MATCH}", ("%milk%",))


@pytest.mark.parametrize(
    ("text", "pattern"),
    [
        ("milk", "%milk%"),
        ("50%", "%50\\%%"),
        ("a_b", "%a\\_b%"),
        ("back\\slash", "%back\\\\slash%"),
        ("", "%%"),
    ],
)
def test_like_pattern_escapes_wildcards_and_the_escape_character(text: str, pattern: str):
    assert like_pattern(text) == pattern


def test_date_range_with_both_ends_is_one_between():
    clause = build_where(BasketFilter(date_from=date(2015, 1, 5), date_to=date(2015, 1, 12)))

    assert clause == WhereClause("WHERE basket_date BETWEEN ? AND ?", ("2015-01-05", "2015-01-12"))


def test_date_range_with_one_end_leaves_the_other_open():
    assert build_where(BasketFilter(date_from=date(2015, 1, 5))) == WhereClause(
        "WHERE basket_date >= ?", ("2015-01-05",)
    )
    assert build_where(BasketFilter(date_to=date(2015, 1, 5))) == WhereClause(
        "WHERE basket_date <= ?", ("2015-01-05",)
    )


@pytest.mark.parametrize(
    ("year", "month", "first", "last"),
    [
        (2015, None, "2015-01-01", "2015-12-31"),
        (2015, 7, "2015-07-01", "2015-07-31"),
        (2016, 2, "2016-02-01", "2016-02-29"),
        (2015, 2, "2015-02-01", "2015-02-28"),
        (2014, 12, "2014-12-01", "2014-12-31"),
    ],
)
def test_year_and_month_become_a_date_range_not_strftime(
    year: int, month: int | None, first: str, last: str
):
    clause = build_where(BasketFilter(year=year, month=month))

    assert clause == WhereClause("WHERE basket_date BETWEEN ? AND ?", (first, last))
    assert "strftime" not in clause.sql


@pytest.mark.parametrize(
    ("year", "month", "message"),
    [
        (None, 7, "year"),
        (2015, 0, "Month"),
        (2015, 13, "Month"),
        (0, None, "year"),
        (10_000, 1, "year"),
        (2**70, None, "year"),
    ],
)
def test_invalid_year_or_month_is_rejected(year: int | None, month: int | None, message: str):
    with pytest.raises(InvalidInputError, match=message):
        build_where(BasketFilter(year=year, month=month))


def test_basket_size_range_is_a_subquery_on_the_whole_basket():
    assert build_where(BasketFilter(min_size=2, max_size=3)) == WhereClause(
        f"WHERE {SIZE_SUBQUERY} BETWEEN ? AND ?)", (2, 3)
    )
    assert build_where(BasketFilter(min_size=2)) == WhereClause(
        f"WHERE {SIZE_SUBQUERY} >= ?)", (2,)
    )
    assert build_where(BasketFilter(max_size=3)) == WhereClause(
        f"WHERE {SIZE_SUBQUERY} <= ?)", (3,)
    )


def test_item_frequency_filter_counts_baskets_over_all_data():
    assert build_where(BasketFilter(min_item_baskets=10)) == WhereClause(
        "WHERE item_id IN (SELECT item_id FROM basket_items GROUP BY item_id HAVING COUNT(*) >= ?)",
        (10,),
    )


def test_all_filters_are_combined_with_and_in_a_fixed_order():
    clause = build_where(
        BasketFilter(
            member_id=7,
            item_contains="'; DROP TABLE items; --",
            date_from=date(2014, 1, 1),
            date_to=date(2015, 12, 30),
            year=2015,
            month=3,
            min_size=1,
            max_size=4,
            min_item_baskets=2,
        )
    )

    assert clause.sql.startswith("WHERE ")
    assert clause.sql.count(" AND ") == 8  # 6 conditions, 3 of them BETWEEN
    assert clause.parameters == (
        7,
        "%'; DROP TABLE items; --%",
        "2014-01-01",
        "2015-12-30",
        "2015-03-01",
        "2015-03-31",
        1,
        4,
        2,
    )
    assert "DROP" not in clause.sql
    assert "2015" not in clause.sql
