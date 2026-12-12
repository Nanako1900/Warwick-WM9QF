"""Cross-validation of the graph against Q08, Q13 and Q14 after items are added and renamed.

Item identifiers follow the item names only right after a full import: ``add_line`` gives a
new item the next identifier, and ``rename_item`` keeps the identifier. The queries still use
``item_id <`` to take each pair or triple once, so they must name the items of a row in name
order and break ties by those names, exactly as the graph does; otherwise the two sides list
the same pair the other way round, and with ties at ``LIMIT`` they can even pick other rows.

Data: ``tiny_clean.csv`` (tests/fixtures/README.md), then

- ``apple`` is added to member 2's basket of 5 January 2015: a new item with the largest
  identifier and the first name;
- ``bread`` is renamed ``yoghurt``: the smallest identifier, now with the last name.
"""

from datetime import date

import pytest

from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import UNLIMITED
from basket_analytics.storage.repository import BasketRepository


@pytest.fixture
def edited(loaded_db: DatabaseManager) -> BasketRepository:
    repository = BasketRepository(loaded_db)
    repository.add_line(2, date(2015, 1, 5), "apple")
    repository.rename_item(repository.item_ids()["bread"], "yoghurt")
    ids = repository.item_ids()
    assert ids["apple"] > ids["milk"]  # names and identifiers now disagree
    assert ids["yoghurt"] < ids["butter"]
    return repository


@pytest.fixture
def service(edited: BasketRepository) -> AlgorithmService:
    return AlgorithmService(edited)


def test_q08_names_each_pair_in_name_order_like_the_graph(
    edited: BasketRepository, service: AlgorithmService
):
    sql = edited.run_named("Q08", {"n": UNLIMITED}).rows

    python = service.top_pairs(len(sql) + 1)

    assert ("butter", "yoghurt", 2) in sql
    assert [(edge.first, edge.second, edge.weight) for edge in python] == list(sql)


def test_q08_keeps_the_same_tied_pairs_as_the_graph_at_every_limit(
    edited: BasketRepository, service: AlgorithmService
):
    every = len(edited.run_named("Q08", {"n": UNLIMITED}).rows)

    for k in range(1, every + 1):
        sql = edited.run_named("Q08", {"n": k}).rows
        python = service.top_pairs(k)
        assert [(edge.first, edge.second, edge.weight) for edge in python] == list(sql), k


def test_q13_names_each_triple_in_name_order_like_the_graph(
    edited: BasketRepository, service: AlgorithmService
):
    for k in (1, 2, 3, 4, UNLIMITED):
        sql = edited.run_named("Q13", {"min_count": 1, "n": k}).rows
        python = service.frequent_triples(len(sql) if k == UNLIMITED else k, 1)
        assert [(*triple.items, triple.together) for triple in python] == list(sql), k
    assert ("butter", "milk", "yoghurt", 2) in edited.run_named(
        "Q13", {"min_count": 1, "n": UNLIMITED}
    ).rows


def test_q14_names_each_pair_in_name_order_like_the_member_graph(
    edited: BasketRepository, service: AlgorithmService
):
    every = edited.run_named("Q14", {"n": UNLIMITED}).rows

    for k in range(1, len(every) + 1):
        sql = edited.run_named("Q14", {"n": k}).rows
        python = service.top_pairs(k, scope=Scope.MEMBER)
        assert [(edge.first, edge.second, edge.weight) for edge in python] == list(sql), k
    assert ("milk", "yoghurt", 2) in every
