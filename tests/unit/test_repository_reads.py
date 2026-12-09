"""Tests for the read side of BasketRepository (docs/03 §6; FR-3.3, FR-4.8, FR-4.9, FR-3.9).

T-REPO-05 to T-REPO-09 plus ``get_basket``, the two basket iterators and reads of a database
that has not been created yet (the carry-over from M1, docs/06 §2). Expected values are worked
out by hand in tests/fixtures/README.md.
"""

import inspect
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from basket_analytics.exceptions import (
    InvalidInputError,
    RecordNotFoundError,
    StorageError,
)
from basket_analytics.models import Basket, BasketFilter, BasketItems, BasketLine, MemberItems
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

ALL_LINES = [
    ("1_2015-01-05", "bread"),
    ("1_2015-01-05", "butter"),
    ("1_2015-01-05", "milk"),
    ("2_2015-01-05", "bread"),
    ("2_2015-01-05", "butter"),
    ("2_2015-01-05", "jam"),
    ("2_2015-01-05", "milk"),
    ("1_2015-01-12", "bread"),
    ("1_2015-01-12", "eggs"),
    ("1_2015-01-12", "milk"),
    ("3_2015-07-21", "eggs"),
]
"""Every line of tiny_clean.csv as (basket key, item), in the fixed date/member/item order."""

NO_DATA = "No data has been imported"


@pytest.fixture
def repository(loaded_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(loaded_db)


def keys(lines: list[BasketLine]) -> list[tuple[str, str]]:
    return [(line.basket_key, line.item_name) for line in lines]


def found(repository: BasketRepository, **criteria: Any) -> list[tuple[str, str]]:
    basket_filter = BasketFilter(**criteria)
    lines = repository.find_lines(basket_filter)
    assert repository.count_lines(basket_filter) == len(lines)
    return keys(lines)


def test_no_filter_returns_every_line_in_date_member_item_order(repository: BasketRepository):
    assert found(repository) == ALL_LINES


def test_lines_carry_identifiers_dates_and_quantities(repository: BasketRepository):
    first = repository.find_lines(BasketFilter(), limit=3)

    assert first[2] == BasketLine(1, "1_2015-01-05", 1, date(2015, 1, 5), 5, "milk", 2)


def test_repo_05_by_member(repository: BasketRepository):
    assert found(repository, member_id=1) == [
        line for line in ALL_LINES if line[0].startswith("1_")
    ]


@pytest.mark.parametrize("text", ["milk", "MILK", "il"])
def test_repo_05_by_item_returns_only_the_matching_lines(repository: BasketRepository, text: str):
    assert found(repository, item_contains=text) == [
        ("1_2015-01-05", "milk"),
        ("2_2015-01-05", "milk"),
        ("1_2015-01-12", "milk"),
    ]


def test_repo_05_by_single_day(repository: BasketRepository):
    day = date(2015, 1, 5)

    assert found(repository, date_from=day, date_to=day) == ALL_LINES[:7]


def test_repo_05_by_date_range(repository: BasketRepository):
    assert (
        found(repository, date_from=date(2015, 1, 6), date_to=date(2015, 12, 31)) == (ALL_LINES[7:])
    )
    assert found(repository, date_from=date(2015, 1, 12)) == ALL_LINES[7:]
    assert found(repository, date_to=date(2015, 1, 11)) == ALL_LINES[:7]
    assert found(repository, date_from=date(2015, 7, 22)) == []


def test_repo_06_three_conditions_give_the_intersection(repository: BasketRepository):
    assert found(repository, member_id=1, item_contains="b", date_to=date(2015, 1, 5)) == [
        ("1_2015-01-05", "bread"),
        ("1_2015-01-05", "butter"),
    ]


@pytest.mark.parametrize(
    ("year", "month", "expected"),
    [
        (2015, None, ALL_LINES),
        (2014, None, []),
        (2015, 1, ALL_LINES[:10]),
        (2015, 7, ALL_LINES[10:]),
        (2015, 2, []),
    ],
)
def test_repo_07_year_and_month(
    repository: BasketRepository,
    year: int,
    month: int | None,
    expected: list[tuple[str, str]],
):
    assert found(repository, year=year, month=month) == expected


def test_repo_07_basket_size_counts_the_whole_basket(repository: BasketRepository):
    assert found(repository, min_size=4) == ALL_LINES[3:7]
    assert found(repository, max_size=1) == [("3_2015-07-21", "eggs")]
    assert found(repository, min_size=3, max_size=3) == ALL_LINES[:3] + ALL_LINES[7:10]
    # Only the jam line matches the item filter, but its basket has 4 distinct items.
    assert found(repository, item_contains="jam", min_size=4) == [("2_2015-01-05", "jam")]
    assert found(repository, item_contains="eggs", max_size=1) == [("3_2015-07-21", "eggs")]


def test_repo_07_item_frequency_counts_baskets_in_all_data(repository: BasketRepository):
    assert found(repository, min_item_baskets=3) == [
        line for line in ALL_LINES if line[1] in {"bread", "milk"}
    ]
    assert found(repository, min_item_baskets=2) == [line for line in ALL_LINES if line[1] != "jam"]
    assert found(repository, min_item_baskets=4) == []
    # The frequency is over all data, not over the lines that pass the other filters.
    assert found(repository, member_id=3, min_item_baskets=2) == [("3_2015-07-21", "eggs")]


@pytest.mark.parametrize("text", ["'; DROP TABLE items; --", "%", "_", "mi_k", "\\"])
def test_repo_08_filter_text_is_plain_text(repository: BasketRepository, text: str):
    assert found(repository, item_contains=text) == []
    assert repository.table_counts()["items"] == 5


def test_repo_09_pages_cover_every_line_once_in_a_stable_order(repository: BasketRepository):
    pages = [repository.find_lines(BasketFilter(), limit=4, offset=offset) for offset in (0, 4, 8)]

    assert [len(page) for page in pages] == [4, 4, 3]
    assert [key for page in pages for key in keys(page)] == ALL_LINES
    assert repository.find_lines(BasketFilter(), limit=4, offset=12) == []


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (-1, 0), (10, -1)])
def test_invalid_page_is_rejected(repository: BasketRepository, limit: int, offset: int):
    with pytest.raises(InvalidInputError):
        repository.find_lines(BasketFilter(), limit=limit, offset=offset)


def test_get_basket_returns_its_lines_in_item_order(repository: BasketRepository):
    day = date(2015, 1, 5)

    assert repository.get_basket(1) == Basket(
        basket_id=1,
        member_id=1,
        basket_date=day,
        lines=(
            BasketLine(1, "1_2015-01-05", 1, day, 1, "bread", 1),
            BasketLine(1, "1_2015-01-05", 1, day, 2, "butter", 1),
            BasketLine(1, "1_2015-01-05", 1, day, 5, "milk", 2),
        ),
    )


def test_get_missing_basket_raises_not_found(repository: BasketRepository):
    with pytest.raises(RecordNotFoundError, match="99"):
        repository.get_basket(99)


def test_iter_baskets_yields_each_basket_with_its_item_set(repository: BasketRepository):
    assert list(repository.iter_baskets()) == [
        BasketItems(1, "1_2015-01-05", 1, date(2015, 1, 5), frozenset({"bread", "butter", "milk"})),
        BasketItems(
            2, "2_2015-01-05", 2, date(2015, 1, 5), frozenset({"bread", "butter", "jam", "milk"})
        ),
        BasketItems(3, "1_2015-01-12", 1, date(2015, 1, 12), frozenset({"bread", "eggs", "milk"})),
        BasketItems(4, "3_2015-07-21", 3, date(2015, 7, 21), frozenset({"eggs"})),
    ]


def test_iter_member_items_merges_all_baskets_of_a_member(repository: BasketRepository):
    assert list(repository.iter_member_items()) == [
        MemberItems(1, frozenset({"bread", "butter", "eggs", "milk"})),
        MemberItems(2, frozenset({"bread", "butter", "jam", "milk"})),
        MemberItems(3, frozenset({"eggs"})),
    ]


def test_iterators_on_an_empty_database_yield_nothing(tmp_db: DatabaseManager):
    repository = BasketRepository(tmp_db)

    assert list(repository.iter_baskets()) == []
    assert list(repository.iter_member_items()) == []
    assert list(repository.iter_basket_lines()) == []


def test_iter_basket_lines_is_a_generator_that_releases_the_database(
    repository: BasketRepository,
):
    lines = repository.iter_basket_lines()

    assert inspect.isgenerator(lines)
    assert next(lines).item_name == "bread"
    lines.close()
    repository.add_line(1, date(2015, 1, 5), "jam")  # would wait on a read still open

    assert sum(1 for _ in repository.iter_basket_lines()) == 12


def test_closing_an_iterator_early_releases_the_database(repository: BasketRepository):
    baskets = repository.iter_baskets()
    next(baskets)
    baskets.close()

    # A read still in progress would block this write until the busy timeout expired.
    repository.add_line(1, date(2015, 1, 5), "jam")

    assert repository.count_lines(BasketFilter()) == 12


def test_count_baskets_with_item(repository: BasketRepository):
    assert repository.count_baskets_with_item(5) == 3  # milk
    assert repository.count_baskets_with_item(4) == 1  # jam
    with pytest.raises(RecordNotFoundError, match="99"):
        repository.count_baskets_with_item(99)


def test_number_too_large_for_sqlite_is_invalid_input(repository: BasketRepository):
    with pytest.raises(InvalidInputError, match="too large"):
        repository.find_lines(BasketFilter(member_id=2**70))


# --------------------------------------------------------------------- database not created yet


@pytest.fixture
def missing(tmp_path: Path) -> BasketRepository:
    return BasketRepository(DatabaseManager(tmp_path / "data" / "basket.db"))


@pytest.mark.parametrize(
    "read",
    [
        lambda repository: repository.table_counts(),
        lambda repository: repository.data_version(),
        lambda repository: repository.find_lines(BasketFilter()),
        lambda repository: repository.count_lines(BasketFilter()),
        lambda repository: repository.get_basket(1),
        lambda repository: next(repository.iter_baskets()),
        lambda repository: next(repository.iter_member_items()),
        lambda repository: next(repository.iter_basket_lines()),
        lambda repository: repository.run_named("Q01"),
        lambda repository: repository.recent_import_runs(1),
    ],
    ids=[
        "table_counts",
        "data_version",
        "find_lines",
        "count_lines",
        "get_basket",
        "iter_baskets",
        "iter_member_items",
        "iter_basket_lines",
        "run_named",
        "recent_import_runs",
    ],
)
def test_reading_a_missing_database_creates_nothing(
    missing: BasketRepository, tmp_path: Path, read: Any
):
    with pytest.raises(StorageError, match=NO_DATA):
        read(missing)

    assert not (tmp_path / "data").exists()


def test_writing_to_a_missing_database_creates_nothing(missing: BasketRepository, tmp_path: Path):
    with pytest.raises(StorageError, match=NO_DATA):
        missing.add_line(1, date(2015, 1, 5), "milk")

    assert not (tmp_path / "data").exists()


def test_database_deleted_just_before_opening_is_not_recreated(tmp_path: Path):
    path = tmp_path / "basket.db"
    DatabaseManager(path).create_schema()

    def delete_then_connect(target: str, **kwargs: Any) -> sqlite3.Connection:
        path.unlink()
        return sqlite3.connect(target, **kwargs)

    repository = BasketRepository(DatabaseManager(path, connector=delete_then_connect))

    with pytest.raises(StorageError, match="Cannot open"):
        repository.table_counts()
    assert not path.exists()


# --------------------------------------------------------------------- item list for pickers


def test_item_ids_maps_every_item_name_to_its_identifier_in_name_order(
    repository: BasketRepository,
):
    assert list(repository.item_ids().items()) == [
        ("bread", 1),
        ("butter", 2),
        ("eggs", 3),
        ("jam", 4),
        ("milk", 5),
    ]


def test_item_ids_keeps_items_no_basket_contains_any_more(repository: BasketRepository):
    repository.delete_line(2, 4)  # jam, only in basket 2 (2_2015-01-05)
    repository.add_line(9, date(2016, 1, 1), "Green Tea")

    names = repository.item_ids()

    assert "jam" in names
    assert names["green tea"] == 6
    assert repository.count_baskets_with_item(names["jam"]) == 0


def test_item_ids_before_any_import_says_no_data_yet(tmp_path: Path):
    with pytest.raises(StorageError, match=NO_DATA):
        BasketRepository(DatabaseManager(tmp_path / "missing.db")).item_ids()
