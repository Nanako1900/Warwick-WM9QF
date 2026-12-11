"""Dashboard tests of the pages that change or compute things (FR-6.5 to FR-6.9).

Manage: add a line and find it on Browse, an invalid date, a new item that needs
confirmation, quantity, replace, delete line and basket, rename with its confirmation.
Relationships: recommendations with and without a saved validation, the empty case, and
running the validation from the page. Analytics: figures and exports. Activity log: records
without tracebacks. Data: ``tiny_clean.csv`` (tests/fixtures/README.md); basket 2 is
member 2 on 2015-01-05 with bread, butter, jam and milk.
"""

from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

import pytest
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from basket_analytics.analytics.validation_store import ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.models import BasketFilter
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

OpenPage = Callable[[str], AppTest]


def store(config: AppConfig) -> BasketRepository:
    return BasketRepository(DatabaseManager(config.paths.database))


def texts(elements: Iterable[Any]) -> list[str]:
    return [str(element.value) for element in elements]


def log_text(config: AppConfig) -> str:
    return config.paths.log_file.read_text(encoding="utf-8")


def add_line(app: AppTest, member: str, day: str, item: str | None, **new: str) -> AppTest:
    app.text_input(key="add_member").input(member)
    app.text_input(key="add_date").input(day)
    if item is not None:
        app.selectbox(key="add_item").set_value(item)
    if new:
        app.checkbox(key="add_new").check()
        app.text_input(key="add_name").input(new["name"])
    return app.button(key="add_submit").click().run()


def choose_basket(app: AppTest, basket_id: int) -> AppTest:
    return app.number_input(key="manage_basket").set_value(basket_id).run()


def choose_line(app: AppTest, config: AppConfig, form: str, basket_id: int, item: str) -> None:
    lines = store(config).get_basket(basket_id).lines
    line = next(line for line in lines if line.item_name == item)
    app.selectbox(key=f"{form}_line_{basket_id}").set_value(line)


# --------------------------------------------------------------------------- Manage, add


@pytest.mark.usefixtures("loaded")
def test_ui_02_an_added_line_can_be_found_on_browse(config: AppConfig, open_page: OpenPage):
    app = add_line(open_page("web_pages/manage.py"), "7", "2015-02-28", "milk")

    assert not app.exception
    [success] = texts(app.success)
    assert "Added 1 unit of 'milk' to basket 5 (member 7, 2015-02-28)" in success
    browse = open_page("web_pages/browse.py")
    browse.text_input(key="browse_member").input("7")
    browse.button(key="browse_apply").click().run()
    rows = browse.dataframe[0].value
    assert rows[["basket_key", "item_name", "quantity"]].values.tolist() == [
        ["7_2015-02-28", "milk", 1]
    ]
    assert "operation=add_line" in log_text(config)


@pytest.mark.usefixtures("loaded")
def test_ui_02_an_invalid_date_is_explained_and_nothing_is_added(
    config: AppConfig, open_page: OpenPage
):
    app = add_line(open_page("web_pages/manage.py"), "7", "2015-02-31", "milk")

    assert not app.exception
    assert texts(app.error) == [
        "Date must be a real calendar date in the form YYYY-MM-DD, got '2015-02-31'."
    ]
    assert store(config).count_lines(BasketFilter()) == 11
    log = log_text(config)
    assert "| WARNING | operation=add_line" in log  # refused input, not a fault of the system
    assert "result=failure" in log
    assert "Traceback" in log  # in the file only; the page shows one line


@pytest.mark.usefixtures("loaded")
def test_an_item_must_be_chosen_or_typed(open_page: OpenPage):
    app = add_line(open_page("web_pages/manage.py"), "7", "2015-02-28", None)

    assert texts(app.error) == ["Choose an item from the list, or tick 'New item' and type a name."]


@pytest.mark.usefixtures("loaded")
def test_a_new_item_needs_confirmation_and_cancel_creates_nothing(
    config: AppConfig, open_page: OpenPage
):
    app = add_line(open_page("web_pages/manage.py"), "7", "2015-02-28", None, name="  Green  Tea ")

    [question] = texts(app.warning)
    assert "There is no item called 'green tea' yet" in question
    app.button(key="add_line_cancel").click().run()
    assert "green tea" not in store(config).item_ids()
    assert store(config).count_lines(BasketFilter()) == 11


@pytest.mark.usefixtures("loaded")
def test_a_confirmed_new_item_is_created_with_its_line(config: AppConfig, open_page: OpenPage):
    app = add_line(open_page("web_pages/manage.py"), "7", "2015-02-28", None, name="Green Tea")

    app.button(key="add_line_confirm").click().run()

    assert "Added 1 unit of 'green tea'" in texts(app.success)[0]
    assert "green tea" in store(config).item_ids()


@pytest.mark.usefixtures("loaded")
def test_a_typed_name_of_an_existing_item_needs_no_confirmation(open_page: OpenPage):
    app = add_line(open_page("web_pages/manage.py"), "1", "2015-01-05", None, name=" MILK ")

    assert texts(app.warning) == []
    assert "the line now has quantity 3" in texts(app.success)[0]


# --------------------------------------------------------------------------- Manage, lines


@pytest.mark.usefixtures("loaded")
def test_change_a_quantity(config: AppConfig, open_page: OpenPage):
    app = choose_basket(open_page("web_pages/manage.py"), 2)
    choose_line(app, config, "update_quantity", 2, "jam")

    app.number_input(key="quantity_value").set_value(4)
    app.button(key="quantity_submit").click().run()

    assert texts(app.success) == ["Set the quantity of 'jam' in basket 2 to 4 (it was 1)."]
    assert {line.item_name: line.quantity for line in store(config).get_basket(2).lines}["jam"] == 4


@pytest.mark.usefixtures("loaded")
def test_replace_the_item_of_one_line(config: AppConfig, open_page: OpenPage):
    app = choose_basket(open_page("web_pages/manage.py"), 2)
    choose_line(app, config, "replace_line_item", 2, "jam")

    app.selectbox(key="replace_item").set_value("eggs")
    app.button(key="replace_submit").click().run()

    assert texts(app.success) == ["Basket 2 now has 'eggs' instead of 'jam' (quantity 1)."]
    assert [line.item_name for line in store(config).get_basket(2).lines] == [
        "bread",
        "butter",
        "eggs",
        "milk",
    ]


@pytest.mark.usefixtures("loaded")
def test_delete_a_line_after_confirmation(config: AppConfig, open_page: OpenPage):
    app = choose_basket(open_page("web_pages/manage.py"), 2)
    choose_line(app, config, "delete_line", 2, "jam")

    app.button(key="delete_line_submit").click().run()

    [question] = texts(app.warning)
    assert "Delete 'jam' from basket 2 (member 2, 2015-01-05)?" in question
    assert "keeps its other 3 lines" in question
    assert len(store(config).get_basket(2).lines) == 4
    app.button(key="delete_line_confirm").click().run()
    assert texts(app.success) == ["Deleted 'jam' from basket 2."]
    assert len(store(config).get_basket(2).lines) == 3


@pytest.mark.usefixtures("loaded")
def test_delete_a_basket_after_confirmation_shows_its_line_count(
    config: AppConfig, open_page: OpenPage
):
    app = choose_basket(open_page("web_pages/manage.py"), 2)

    app.button(key="delete_basket_submit").click().run()
    [question] = texts(app.warning)
    app.button(key="delete_basket_confirm").click().run()

    assert "Delete basket 2 (member 2, 2015-01-05) with 4 lines?" in question
    assert not app.exception
    assert texts(app.error) == []
    assert texts(app.success) == ["Deleted basket 2 and its 4 lines."]
    assert app.number_input(key="manage_basket").value is None
    assert store(config).table_counts()["baskets"] == 3


@pytest.mark.usefixtures("loaded")
def test_a_missing_basket_is_explained(open_page: OpenPage):
    app = choose_basket(open_page("web_pages/manage.py"), 99)

    assert texts(app.error) == ["There is no basket 99."]


# --------------------------------------------------------------------------- Manage, rename


@pytest.mark.usefixtures("loaded")
def test_ui_02_rename_shows_the_affected_baskets_and_waits_for_confirmation(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/manage.py")
    app.selectbox(key="rename_item").set_value("milk")
    app.text_input(key="rename_new").input("Whole Milk")

    app.button(key="rename_submit").click().run()

    [question] = texts(app.warning)
    assert question == (
        "Renaming 'milk' to 'whole milk' changes every basket that contains it: 3 baskets. "
        "Rename it?"
    )
    assert "milk" in store(config).item_ids()
    app.button(key="rename_item_confirm").click().run()
    assert texts(app.success) == ["Renamed 'milk' to 'whole milk' in every basket."]
    assert "whole milk" in store(config).item_ids()
    assert "milk" not in store(config).item_ids()


@pytest.mark.usefixtures("loaded")
def test_rename_to_an_existing_name_is_refused_after_confirmation(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/manage.py")
    app.selectbox(key="rename_item").set_value("milk")
    app.text_input(key="rename_new").input("bread")
    app.button(key="rename_submit").click().run()

    app.button(key="rename_item_confirm").click().run()

    assert not app.exception
    assert texts(app.error) == ["Another item (item 1) is called 'bread'."]
    assert "milk" in store(config).item_ids()


# --------------------------------------------------------------------------- Relationships


@pytest.mark.usefixtures("loaded")
def test_recommendations_without_a_saved_validation(open_page: OpenPage):
    app = open_page("web_pages/relationships.py")

    table = app.dataframe[0].value
    assert table["item"].tolist() == ["butter", "jam", "milk", "eggs"]  # bread, by lift
    assert set(table["verdict"]) == {"not validated"}
    assert "**State: missing.**" in texts(app.markdown)[0]


@pytest.mark.usefixtures("loaded")
def test_running_the_validation_saves_it_and_annotates_every_row(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/relationships.py")

    app.button(key="run_validation").click().run()

    assert not app.exception
    assert texts(app.success)[0].startswith("Validation saved to validation_basket.json.")
    table = app.dataframe[0].value
    assert set(table["verdict"]) == {"within chance"}
    assert table["adjusted_p"].notna().all()
    assert any(text.startswith("**State: current.**") for text in texts(app.markdown))
    assert ValidationStore(config.paths.evidence_dir).load() is not None
    assert "operation=validate" in log_text(config)


@pytest.mark.usefixtures("loaded")
def test_a_change_to_the_data_makes_the_saved_validation_stale(
    config: AppConfig, open_page: OpenPage
):
    open_page("web_pages/relationships.py").button(key="run_validation").click().run()
    store(config).add_line(3, date(2015, 7, 21), "jam")

    app = open_page("web_pages/relationships.py")

    assert any(text.startswith("**State: stale.**") for text in texts(app.markdown))
    assert set(app.dataframe[0].value["verdict"]) == {"not validated"}


@pytest.mark.usefixtures("loaded")
def test_no_recommendation_is_explained_with_a_way_to_lower_the_minimum(open_page: OpenPage):
    app = open_page("web_pages/relationships.py")
    app.selectbox(key="relationships_item").set_value("eggs")
    app.number_input(key="relationships_min_count").set_value(2).run()

    [warning] = texts(app.warning)
    assert "'eggs' does not have enough co-occurrence records" in warning
    app.button(key="relationships_lower").click().run()

    assert app.number_input(key="relationships_min_count").value == 1
    assert app.dataframe[0].value["item"].tolist() == ["bread", "milk"]


@pytest.mark.usefixtures("loaded")
def test_member_scope_counts_members(open_page: OpenPage):
    app = open_page("web_pages/relationships.py")
    scope = app.radio(key="relationships_scope")

    scope.set_value(scope.options[1]).run()

    assert "members_together" in app.dataframe[0].value.columns
    assert len(app.image) == 2  # CH-5 and CH-7


# --------------------------------------------------------------------------- Analytics


@pytest.mark.usefixtures("loaded")
def test_analytics_shows_the_figures_tables_and_charts(open_page: OpenPage):
    app = open_page("web_pages/analytics.py")

    assert texts(app.metric) == ["12", "3", "5", "4"]
    assert app.dataframe[0].value["item"].tolist() == ["milk", "bread", "butter", "eggs", "jam"]
    assert len(app.image) == 5  # CH-1 to CH-4 and CH-6


@pytest.mark.usefixtures("loaded")
def test_statistics_export_writes_csv_files_and_one_workbook(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/analytics.py")

    app.button(key="export_statistics").click().run()

    workbook = config.paths.export_dir / "basket_statistics.xlsx"
    assert load_workbook(workbook).sheetnames == [
        "overview",
        "top_items",
        "bottom_items",
        "top_members",
        "repeat_purchasers",
        "monthly_baskets",
        "basket_sizes",
        "top_pairs",
    ]
    assert len(list((config.paths.export_dir / "statistics").glob("*.csv"))) == 8
    assert len(app.download_button) == 9
    assert "Exported 8 tables" in texts(app.success)[0]


@pytest.mark.usefixtures("loaded")
def test_ai_ready_export(config: AppConfig, open_page: OpenPage):
    app = open_page("web_pages/analytics.py")

    app.button(key="export_ai_ready").click().run()

    ai_ready = config.paths.export_dir / "ai_ready"
    assert sorted(path.name for path in ai_ready.iterdir()) == [
        "basket_transactions.csv",
        "member_features.csv",
    ]
    assert len(app.download_button) == 2


# --------------------------------------------------------------------------- Activity log


@pytest.mark.usefixtures("loaded")
def test_activity_log_lists_records_newest_first_without_tracebacks(open_page: OpenPage):
    add_line(open_page("web_pages/manage.py"), "7", "2015-02-31", "milk")  # a failure
    add_line(open_page("web_pages/manage.py"), "7", "2015-02-28", "milk")  # a success

    app = open_page("web_pages/activity_log.py")

    table = app.dataframe[0].value
    assert table[["operation", "result"]].values.tolist()[:2] == [
        ["add_line", "success"],
        ["add_line", "failure"],
    ]
    assert not table["detail"].str.contains("Traceback").any()
