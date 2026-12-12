"""Dashboard tests of what tables show and where findings appear.

Data: ``tiny_clean.csv`` (tests/fixtures/README.md). Q05 counts 3 baskets in January 2015 and
1 in July, so its first ``change`` is NULL and its second is -2.
"""

import json
from collections.abc import Callable, Iterable
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from basket_analytics.ui import frames

OpenPage = Callable[[str], AppTest]
FINDING_START = "Among pairs bought together in at least"
EXPORT_FILTERS = {
    "browse_member": "1",
    "browse_item": "milk",
    "browse_from": "2015-01-01",
    "browse_to": "2015-12-31",
}


def texts(elements: Iterable[Any]) -> list[str]:
    return [str(element.value) for element in elements]


def page_texts(app: AppTest) -> list[str]:
    """The text of every element of the page that has one, in page order."""
    return [str(getattr(node, "value", "")) for node in app.main]


@pytest.mark.usefixtures("loaded")
def test_the_dataset_finding_appears_under_the_validation_not_under_the_chosen_item(
    open_page: OpenPage,
):
    app = open_page("web_pages/relationships.py")
    app.button(key="run_validation").click().run()

    shown = page_texts(app)
    findings = [index for index, text in enumerate(shown) if FINDING_START in text]
    validation = shown.index("Validation against shuffled data")
    hubs = shown.index("Hub items")
    assert findings  # the success message and the finding itself
    assert all(validation < index < hubs for index in findings)
    assert any(shown[index].startswith("**For the whole dataset:**") for index in findings)


@pytest.mark.usefixtures("loaded")
def test_the_recommendation_legend_gives_the_full_verdict_wording(open_page: OpenPage):
    app = open_page("web_pages/relationships.py")

    legend = next(text for text in texts(app.caption) if text.startswith("Ranked by"))
    assert "borderline (not robust to the number of shuffles)" in legend


@pytest.mark.usefixtures("loaded")
def test_nulls_show_as_null_and_the_caption_has_no_requirement_id(open_page: OpenPage):
    app = open_page("web_pages/sql.py")
    query = app.selectbox(key="sql_query")
    query.set_value(next(option for option in query.options if option.startswith("Q05"))).run()

    app.button(key="sql_run_named").click().run()

    assert not app.exception
    caption = texts(app.caption)[1]
    assert caption.startswith("Baskets in each month and the change from the previous month")
    assert "FR-" not in caption
    assert app.dataframe[0].value["change"].tolist() == ["NULL", "-2"]


@pytest.mark.usefixtures("loaded")
def test_recommendations_without_validation_show_null_rather_than_none(open_page: OpenPage):
    app = open_page("web_pages/relationships.py")

    table = app.dataframe[0].value
    assert set(table["z_score"]) == {"NULL"}
    assert set(table["adjusted_p"]) == {"NULL"}


@pytest.mark.usefixtures("loaded")
def test_recent_imports_are_two_narrow_tables(open_page: OpenPage):
    app = open_page("web_pages/data.py")

    columns = [list(frame.value.columns) for frame in app.dataframe]
    assert ["run_id", "imported_at_utc", "source_file", "source_md5"] in columns
    assert ["run_id", "raw_rows", "rejected_rows", "merged_duplicates", "basket_lines"] in columns


@pytest.mark.usefixtures("loaded")
def test_the_activity_log_keeps_result_on_the_page_after_a_filtered_export(
    open_page: OpenPage,
):
    browse = open_page("web_pages/browse.py")
    for key, value in EXPORT_FILTERS.items():
        browse.text_input(key=key).input(value)
    browse.button(key="browse_apply").click().run()
    browse.button(key="export_filtered").click().run()

    app = open_page("web_pages/activity_log.py")

    table = app.dataframe[0]
    settings = json.loads(table.proto.columns).items()
    widths = {name: setting["width"] for name, setting in settings if "width" in setting}
    assert table.value["operation"].iloc[0] == "export_filtered_csv"
    assert set(widths) == set(table.value.columns)
    assert sum(widths.values()) <= frames.PAGE_WIDTH_PX
    assert widths["result"] == frames.text_column_widths(table.value)["result"]
