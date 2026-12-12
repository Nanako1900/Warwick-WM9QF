"""Tests for the write side of BasketRepository (FR-3.4 to FR-3.6, FR-3.11).

Basket and item identifiers in ``tiny_clean.csv`` (tests/fixtures/README.md):
basket 1 = ``1_2015-01-05``, 2 = ``2_2015-01-05``, 3 = ``1_2015-01-12``, 4 = ``3_2015-07-21``;
item 1 = bread, 2 = butter, 3 = eggs, 4 = jam, 5 = milk.
"""

from collections.abc import Callable
from datetime import date

import pytest

from basket_analytics.exceptions import (
    InvalidInputError,
    RecordConflictError,
    RecordNotFoundError,
)
from basket_analytics.models import BasketFilter, BasketLine
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.validation import MAX_QUANTITY

BREAD, BUTTER, EGGS, JAM, MILK = 1, 2, 3, 4, 5
TINY_COUNTS = {"members": 3, "items": 5, "baskets": 4, "basket_items": 11}


@pytest.fixture
def repository(loaded_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(loaded_db)


def data_counts(repository: BasketRepository) -> dict[str, int]:
    counts = repository.table_counts()
    return {table: counts[table] for table in TINY_COUNTS}


def basket_contents(repository: BasketRepository, basket_id: int) -> dict[str, int]:
    return {line.item_name: line.quantity for line in repository.get_basket(basket_id).lines}


def test_repo_10_new_member_item_and_basket_are_all_created(repository: BasketRepository):
    line = repository.add_line(9, date(2015, 8, 1), "honey")

    assert line == BasketLine(5, "9_2015-08-01", 9, date(2015, 8, 1), 6, "honey", 1)
    assert data_counts(repository) == {"members": 4, "items": 6, "baskets": 5, "basket_items": 12}


def test_repo_10_new_basket_for_an_existing_member_and_item(repository: BasketRepository):
    line = repository.add_line(3, date(2015, 7, 22), "milk", quantity=2)

    assert (line.basket_key, line.item_id, line.quantity) == ("3_2015-07-22", MILK, 2)
    assert data_counts(repository) == {"members": 3, "items": 5, "baskets": 5, "basket_items": 12}


def test_repo_11_existing_line_accumulates_quantity(repository: BasketRepository):
    line = repository.add_line(1, date(2015, 1, 5), "milk", quantity=3)

    assert line.quantity == 5  # 2 already stored + 3
    assert data_counts(repository) == TINY_COUNTS


def test_add_line_normalises_the_item_name(repository: BasketRepository):
    line = repository.add_line(1, date(2015, 1, 5), "  Butter ")

    assert (line.item_id, line.item_name, line.quantity) == (BUTTER, "butter", 2)


@pytest.mark.parametrize(
    ("member_id", "item", "quantity"),
    [(0, "milk", 1), (1, "   ", 1), (1, "milk", 0)],
    ids=["member-0", "blank-item", "quantity-0"],
)
def test_add_line_rejects_invalid_values_without_writing(
    repository: BasketRepository, member_id: int, item: str, quantity: int
):
    version = repository.data_version()

    with pytest.raises(InvalidInputError):
        repository.add_line(member_id, date(2015, 1, 5), item, quantity=quantity)

    assert data_counts(repository) == TINY_COUNTS
    assert repository.data_version() == version


@pytest.mark.parametrize(
    "day", [date(1999, 12, 31), date(1900, 1, 1), date.max], ids=["1999", "1900", "after-today"]
)
def test_add_line_refuses_a_day_outside_the_basket_dates_without_writing(
    repository: BasketRepository, day: date
):
    version = repository.data_version()

    with pytest.raises(InvalidInputError, match=r"Basket date must be from 2000-01-01 to today"):
        repository.add_line(9, day, "honey")  # a new member, item and basket: none is created

    assert data_counts(repository) == TINY_COUNTS
    assert repository.data_version() == version


def test_repo_12_update_quantity(repository: BasketRepository):
    repository.update_quantity(1, MILK, 7)

    assert basket_contents(repository, 1)["milk"] == 7


@pytest.mark.parametrize("quantity", [0, -1])
def test_repo_12_quantity_below_one_is_rejected(repository: BasketRepository, quantity: int):
    with pytest.raises(InvalidInputError, match="Quantity"):
        repository.update_quantity(1, MILK, quantity)

    assert basket_contents(repository, 1)["milk"] == 2


def test_adding_may_fill_a_line_up_to_the_largest_quantity(repository: BasketRepository):
    line = repository.add_line(1, date(2015, 1, 5), "milk", quantity=MAX_QUANTITY - 2)

    assert line.quantity == MAX_QUANTITY  # 2 already stored


def test_adding_beyond_the_largest_quantity_of_a_line_is_refused_and_changes_nothing(
    repository: BasketRepository,
):
    version = repository.data_version()

    with pytest.raises(InvalidInputError, match=r"already holds 2 .* at most 1,000"):
        repository.add_line(1, date(2015, 1, 5), "milk", quantity=MAX_QUANTITY - 1)

    assert basket_contents(repository, 1)["milk"] == 2
    assert repository.data_version() == version


def test_a_huge_quantity_never_reaches_the_database(repository: BasketRepository):
    overview = repository.run_named("Q01").rows

    with pytest.raises(InvalidInputError, match="Quantity"):
        repository.add_line(1, date(2015, 1, 5), "milk", quantity=2**63 - 1)

    assert repository.run_named("Q01").rows == overview  # the units still add up


def test_a_quantity_above_the_largest_quantity_cannot_be_set(repository: BasketRepository):
    with pytest.raises(InvalidInputError, match="1,000"):
        repository.update_quantity(1, MILK, MAX_QUANTITY + 1)

    assert basket_contents(repository, 1)["milk"] == 2


def test_replacing_an_item_cannot_merge_two_lines_beyond_the_largest_quantity(
    repository: BasketRepository,
):
    repository.update_quantity(1, MILK, MAX_QUANTITY)

    with pytest.raises(InvalidInputError, match=r"already holds 1,000 .* at most 1,000"):
        repository.replace_line_item(1, BREAD, "milk")

    assert basket_contents(repository, 1) == {"bread": 1, "butter": 1, "milk": MAX_QUANTITY}


def test_repo_13_delete_one_line(repository: BasketRepository):
    basket_deleted = repository.delete_line(1, BUTTER)

    assert basket_deleted is False
    assert basket_contents(repository, 1) == {"bread": 1, "milk": 2}
    assert data_counts(repository)["basket_items"] == 10


def test_repo_13_deleting_the_last_line_deletes_the_basket(repository: BasketRepository):
    basket_deleted = repository.delete_line(4, EGGS)

    assert basket_deleted is True
    with pytest.raises(RecordNotFoundError):
        repository.get_basket(4)
    assert data_counts(repository) == {"members": 3, "items": 5, "baskets": 3, "basket_items": 10}


def test_repo_14_delete_basket_cascades_but_keeps_member_and_items(repository: BasketRepository):
    repository.delete_basket(2)  # member 2's only basket, and the only one with jam

    assert data_counts(repository) == {"members": 3, "items": 5, "baskets": 3, "basket_items": 7}
    assert repository.find_lines(BasketFilter(member_id=2)) == []
    assert repository.find_lines(BasketFilter(item_contains="jam")) == []


@pytest.mark.parametrize(
    "operation",
    [
        lambda repository: repository.update_quantity(99, MILK, 2),
        lambda repository: repository.update_quantity(1, JAM, 2),
        lambda repository: repository.delete_line(1, JAM),
        lambda repository: repository.delete_basket(99),
        lambda repository: repository.replace_line_item(1, JAM, "honey"),
        lambda repository: repository.rename_item(99, "honey"),
    ],
    ids=[
        "update-missing-basket",
        "update-missing-line",
        "delete-missing-line",
        "delete-missing-basket",
        "replace-missing-line",
        "rename-missing-item",
    ],
)
def test_repo_15_missing_records_raise_not_found(
    repository: BasketRepository, operation: Callable[[BasketRepository], object]
):
    version = repository.data_version()

    with pytest.raises(RecordNotFoundError):
        operation(repository)

    assert data_counts(repository) == TINY_COUNTS
    assert repository.data_version() == version


def test_repo_16_replace_line_item_changes_only_that_line(repository: BasketRepository):
    line = repository.replace_line_item(1, BUTTER, "Jam")

    assert (line.basket_id, line.item_id, line.item_name, line.quantity) == (1, JAM, "jam", 1)
    assert basket_contents(repository, 1) == {"bread": 1, "jam": 1, "milk": 2}
    assert basket_contents(repository, 2) == {"bread": 1, "butter": 1, "jam": 1, "milk": 1}


def test_repo_16_replacing_with_an_item_already_in_the_basket_merges(
    repository: BasketRepository,
):
    line = repository.replace_line_item(1, MILK, "bread")

    assert line.quantity == 3  # bread 1 + milk 2
    assert basket_contents(repository, 1) == {"bread": 3, "butter": 1}


def test_replace_line_item_with_a_new_item_creates_it(repository: BasketRepository):
    line = repository.replace_line_item(4, EGGS, "honey")

    assert (line.item_id, line.item_name) == (6, "honey")
    assert repository.table_counts()["items"] == 6


def test_replace_line_item_with_the_same_item_changes_nothing(repository: BasketRepository):
    line = repository.replace_line_item(1, MILK, " MILK ")

    assert (line.item_id, line.quantity) == (MILK, 2)
    assert basket_contents(repository, 1) == {"bread": 1, "butter": 1, "milk": 2}


def test_repo_16_rename_item_changes_every_basket(repository: BasketRepository):
    assert repository.count_baskets_with_item(JAM) == 1

    new_name = repository.rename_item(JAM, "  Strawberry   JAM ")

    assert new_name == "strawberry jam"
    assert "strawberry jam" in basket_contents(repository, 2)


def test_repo_16_rename_to_an_existing_name_is_a_conflict(repository: BasketRepository):
    with pytest.raises(RecordConflictError, match="milk"):
        repository.rename_item(JAM, "Milk")

    assert "jam" in basket_contents(repository, 2)


def test_rename_item_to_its_own_name_is_allowed(repository: BasketRepository):
    assert repository.rename_item(JAM, "jam") == "jam"


def test_writes_increase_the_data_version(repository: BasketRepository):
    before = repository.data_version().data_version

    repository.add_line(1, date(2015, 1, 5), "milk")  # update of an existing line: +1
    repository.delete_basket(4)  # one line deleted by the cascade: +1

    assert repository.data_version().data_version == before + 2


def test_repo_17_overview_counts_from_transactions_after_deleting_everything(
    repository: BasketRepository,
):
    for basket_id in (1, 2, 3, 4):
        repository.delete_basket(basket_id)

    overview = repository.run_named("Q01").rows[0]

    assert overview == (0, 0, 0, 0, 0, None, None)
    assert data_counts(repository) == {"members": 3, "items": 5, "baskets": 0, "basket_items": 0}
