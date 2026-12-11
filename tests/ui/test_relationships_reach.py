"""Dashboard tests of the breadth-first section of the Relationships page (ALG-4, FR-5.8).

Data: ``tiny_clean.csv`` (tests/fixtures/README.md). In the basket scope bread and milk share
3 baskets, butter shares 2 with each of them, and every other pair shares 1: jam is linked
once each to bread, butter and milk, eggs once each to bread and milk. The page opens on
bread, the first item from A to Z, because the usual example item (sausage) is not in it.
"""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from basket_analytics.config import AppConfig
from basket_analytics.pipeline import IngestionPipeline
from basket_analytics.ui import wording

OpenPage = Callable[[str], AppTest]
PAGE = "web_pages/relationships.py"
REACH_COLUMNS = ["item", "steps"]
STEPS = "relationships_steps"
MIN_WEIGHT = "relationships_min_weight"
FROM_BREAD = [["butter", 1], ["eggs", 1], ["jam", 1], ["milk", 1]]


def texts(elements: Iterable[Any]) -> list[str]:
    return [str(element.value) for element in elements]


def reach_tables(app: AppTest) -> list[list[list[object]]]:
    """The rows of every table on the page with the columns of the reach table."""
    frames = [element.value for element in app.dataframe]
    return [frame.values.tolist() for frame in frames if list(frame.columns) == REACH_COLUMNS]


def reach_table(app: AppTest) -> list[list[object]]:
    [table] = reach_tables(app)
    return table


@pytest.mark.usefixtures("loaded")
def test_reach_opens_with_two_steps_over_the_configured_minimum(
    config: AppConfig, open_page: OpenPage
):
    app = open_page(PAGE)

    assert not app.exception
    assert app.number_input(key=STEPS).value == 2
    assert app.number_input(key=MIN_WEIGHT).value == config.analytics.bfs_min_weight
    assert reach_table(app) == FROM_BREAD
    captions = texts(app.caption)
    assert (
        "4 of the 4 other items with a link at this minimum are within 2 steps. "
        "Step 1: 4 items; step 2: 0 items."
    ) in captions
    assert wording.REACH_GUIDANCE in captions


def test_the_default_minimum_is_bfs_min_weight_from_the_configuration(
    config_path: Path, open_page: OpenPage
):
    text = config_path.read_text(encoding="utf-8")
    changed = text.replace("bfs_min_weight     = 1", "bfs_min_weight     = 2")
    config_path.write_text(changed, encoding="utf-8")
    config = AppConfig.from_file(config_path)
    IngestionPipeline.from_config(config).run(config.paths.raw_csv)

    app = open_page(PAGE)

    assert app.number_input(key=MIN_WEIGHT).value == 2
    assert reach_table(app) == [["butter", 1], ["milk", 1]]


@pytest.mark.usefixtures("loaded")
def test_more_steps_reach_items_one_link_further(open_page: OpenPage):
    app = open_page(PAGE)
    app.selectbox(key="relationships_item").set_value("eggs")

    app.number_input(key=STEPS).set_value(1).run()
    assert reach_table(app) == [["bread", 1], ["milk", 1]]
    assert (
        "2 of the 4 other items with a link at this minimum are within 1 step. Step 1: 2 items."
    ) in texts(app.caption)

    app.number_input(key=STEPS).set_value(2).run()
    assert reach_table(app) == [["bread", 1], ["milk", 1], ["butter", 2], ["jam", 2]]
    assert (
        "4 of the 4 other items with a link at this minimum are within 2 steps. "
        "Step 1: 2 items; step 2: 2 items."
    ) in texts(app.caption)


@pytest.mark.usefixtures("loaded")
def test_a_higher_minimum_follows_only_the_stronger_links(open_page: OpenPage):
    app = open_page(PAGE)

    app.number_input(key=MIN_WEIGHT).set_value(2).run()

    assert reach_table(app) == [["butter", 1], ["milk", 1]]
    # At 2 shared baskets only bread, butter and milk have a link: two others for bread.
    assert (
        "2 of the 2 other items with a link at this minimum are within 2 steps. "
        "Step 1: 2 items; step 2: 0 items."
    ) in texts(app.caption)


@pytest.mark.usefixtures("loaded")
def test_no_link_at_the_minimum_is_explained_with_a_way_to_lower_it(open_page: OpenPage):
    app = open_page(PAGE)
    app.selectbox(key="relationships_item").set_value("jam")

    app.number_input(key=MIN_WEIGHT).set_value(2).run()

    assert reach_tables(app) == []
    [warning] = texts(app.warning)
    assert "'jam' shares at least 2 baskets with no other item" in warning
    app.button(key="relationships_reach_lower").click().run()

    assert app.number_input(key=MIN_WEIGHT).value == 1
    assert reach_table(app) == [["bread", 1], ["butter", 1], ["milk", 1], ["eggs", 2]]


@pytest.mark.parametrize(("key", "value"), [(STEPS, 0), (STEPS, 4), (MIN_WEIGHT, 0)])
@pytest.mark.usefixtures("loaded")
def test_out_of_range_inputs_fall_back_to_the_defaults(open_page: OpenPage, key: str, value: int):
    app = open_page(PAGE)

    app.number_input(key=key).set_value(value).run()

    assert not app.exception
    assert texts(app.error) == []
    assert app.number_input(key=STEPS).value == 2
    assert app.number_input(key=MIN_WEIGHT).value == 1
    assert reach_table(app) == FROM_BREAD
