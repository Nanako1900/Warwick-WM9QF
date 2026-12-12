"""Dashboard tests with Streamlit's AppTest (FR-6.1 to FR-6.9).

The ``test_ui_01`` tests open every page through the entry script, as a user would, on an empty
database and on ``tiny_clean.csv``. The ``test_ui_02`` tests walk through the main operations:
load the data, filter, add a line and find it on Browse, run a named query, have a statement
refused, enter an invalid date, rename an item with its confirmation, and the other
confirmations and exports.
Expected values come from tests/fixtures/README.md.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest
from tests.ui.app_support import APP_SCRIPT, PAGE_SCRIPTS, write_config

from basket_analytics.config import (
    CONFIG_ENV_VAR,
    MAX_MIN_COUNT,
    MAX_SQL_ROW_LIMIT,
    MAX_TOP_N,
    AppConfig,
)
from basket_analytics.exceptions import StorageError
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui.web_services import NO_DATA_MESSAGE
from basket_analytics.ui.wording import NO_ITEMS_MESSAGE

OpenPage = Callable[[str], AppTest]
PAGES_WITHOUT_DATA = {"web_pages/data.py", "web_pages/activity_log.py"}
PAGES_NEEDING_DATA = [page for page in PAGE_SCRIPTS if page not in PAGES_WITHOUT_DATA]


def store(config: AppConfig) -> BasketRepository:
    return BasketRepository(DatabaseManager(config.paths.database))


def texts(elements: Iterable[Any]) -> list[str]:
    return [str(element.value) for element in elements]


def log_text(config: AppConfig) -> str:
    return config.paths.log_file.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- every page


@pytest.mark.parametrize("page", PAGE_SCRIPTS)
@pytest.mark.usefixtures("config_path")
def test_ui_01_every_page_opens_before_any_import(open_page: OpenPage, page: str):
    app = open_page(page)

    assert not app.exception
    assert texts(app.error) == []


@pytest.mark.parametrize("page", PAGES_NEEDING_DATA)
@pytest.mark.usefixtures("config_path")
def test_ui_01_pages_say_no_data_yet_and_point_to_the_data_page(open_page: OpenPage, page: str):
    app = open_page(page)

    assert NO_DATA_MESSAGE in texts(app.info)
    assert [link.label for link in app.page_link] == ["Go to the Data page"]
    assert len(app.dataframe) == 0


@pytest.mark.parametrize("page", PAGE_SCRIPTS)
@pytest.mark.usefixtures("loaded")
def test_ui_01_every_page_opens_with_data(open_page: OpenPage, page: str):
    app = open_page(page)

    assert not app.exception
    assert texts(app.error) == []
    assert NO_DATA_MESSAGE not in texts(app.info)


@pytest.mark.parametrize("page", PAGE_SCRIPTS)
@pytest.mark.usefixtures("loaded")
def test_every_page_opens_with_the_largest_settings_the_configuration_accepts(
    tmp_path: Path, tiny_clean_csv: Path, open_page: OpenPage, page: str
):
    write_config(
        tmp_path,
        tiny_clean_csv,
        default_top_n=MAX_TOP_N,
        min_count=MAX_MIN_COUNT,
        sql_row_limit=MAX_SQL_ROW_LIMIT,
    )

    app = open_page(page)

    assert not app.exception
    assert texts(app.error) == []


def test_a_broken_configuration_is_reported_on_every_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    monkeypatch.setenv(CONFIG_ENV_VAR, str(tmp_path / "missing.toml"))

    app = open_page("web_pages/browse.py")

    assert not app.exception
    [error] = texts(app.error)
    assert "cannot read its configuration" in error
    assert "missing.toml" in error


def test_errors_name_files_relative_to_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(CONFIG_ENV_VAR, str(tmp_path / "missing.toml"))

    [error] = texts(open_page("web_pages/browse.py").error)

    assert error.startswith(
        "The dashboard cannot read its configuration: Cannot read configuration file missing.toml: "
    )
    assert str(tmp_path) not in error


def fail_to_count(*_args: object) -> int:
    raise StorageError("Counting the basket lines failed: database is locked")


@pytest.mark.usefixtures("loaded")
def test_a_read_that_fails_on_every_rerun_is_logged_once_until_it_succeeds(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    # A locked database makes the same read fail on every rerun, every few seconds.
    def failures() -> int:
        return log_text(config).count("result=failure")

    count_lines = BasketRepository.count_lines
    monkeypatch.setattr(BasketRepository, "count_lines", fail_to_count)
    app = open_page("web_pages/browse.py")
    app.run()
    app.run()

    assert texts(app.error) == ["Counting the basket lines failed: database is locked"]
    assert failures() == 1

    # The other program lets go: the read succeeds and the failure is forgotten.
    monkeypatch.setattr(BasketRepository, "count_lines", count_lines)
    app.run()
    assert texts(app.error) == []
    monkeypatch.setattr(BasketRepository, "count_lines", fail_to_count)
    app.run()

    assert failures() == 2


@pytest.mark.usefixtures("loaded")
def test_a_database_that_cannot_be_reached_is_explained_without_a_traceback(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    real_stat = Path.stat

    def stat(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == config.paths.database:
            raise PermissionError(13, "Permission denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)

    app = open_page("web_pages/browse.py")

    assert not app.exception
    [error] = texts(app.error)
    assert error.startswith("Cannot open the database ")
    assert error.endswith("basket.db: Permission denied")


@pytest.mark.usefixtures("loaded")
def test_a_failed_export_names_the_file_relative_to_the_working_directory(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    root = config.source.parent
    monkeypatch.chdir(root)
    config.paths.export_dir.write_text("", encoding="utf-8")  # a file where a directory belongs
    app = open_page("web_pages/browse.py")

    app.button(key="export_filtered").click().run()

    [error] = texts(app.error)
    assert error.startswith("Cannot write exports/filtered_basket_lines.csv: ")
    assert str(root) not in log_text(config)
    assert "Cannot write exports/filtered_basket_lines.csv" in log_text(config)


# --------------------------------------------------------------------------- Data page, FR-6.1


def test_ui_02_load_shows_the_report_counts_and_import(config: AppConfig, open_page: OpenPage):
    app = open_page("web_pages/data.py")

    app.button(key="load_dataset").click().run()

    assert not app.exception
    [success] = texts(app.success)
    assert re.search(
        r"12 raw rows became 11 basket lines \(1 duplicate row merged, 0 rejected\) "
        r"in \d+\.\d\d seconds\.$",
        success,
    )
    assert any(
        re.match(r"Loaded, cleaned and stored in \d+\.\d\d seconds\. ", caption)
        for caption in texts(app.caption)
    )
    counts = app.dataframe[-3].value  # then the two tables of recent imports
    assert dict(zip(counts["table"], counts["rows"], strict=True)) == {
        "members": 3,
        "items": 5,
        "baskets": 4,
        "basket_items": 11,
        "import_runs": 1,
    }
    assert app.dataframe[-2].value["source_file"].tolist() == ["tiny_clean.csv"]
    assert app.dataframe[-1].value["basket_lines"].tolist() == [11]
    assert "Cleaning report of the last load" in texts(app.subheader)
    assert re.search(
        r"operation=load_dataset .*\| result=success \| .* in \d+\.\d\d seconds\.$",
        log_text(config),
        re.MULTILINE,
    )


@pytest.mark.usefixtures("loaded")
def test_refresh_asks_first_and_cancel_keeps_the_manual_changes(
    config: AppConfig, open_page: OpenPage
):
    store(config).add_line(9, store(config).get_basket(1).basket_date, "milk")
    app = open_page("web_pages/data.py")

    app.button(key="load_dataset").click().run()

    [question] = texts(app.warning)
    assert "Every change made on the Manage page since the last import will be lost" in question
    assert "12 basket lines in 5 baskets" in question
    app.button(key="load_dataset_cancel").click().run()
    assert texts(app.info)[-1] == "Cancelled: nothing was changed."
    assert store(config).table_counts()["basket_items"] == 12


@pytest.mark.usefixtures("loaded")
def test_confirmed_refresh_rebuilds_the_database(config: AppConfig, open_page: OpenPage):
    store(config).add_line(9, store(config).get_basket(1).basket_date, "milk")
    app = open_page("web_pages/data.py")

    app.button(key="load_dataset").click().run()
    app.button(key="load_dataset_confirm").click().run()

    assert not app.exception
    assert texts(app.warning) == []
    assert store(config).table_counts()["basket_items"] == 11
    assert store(config).table_counts()["import_runs"] == 2


# ---------------------------------------------------------------------- Browse page, FR-6.2 and 6.4


@pytest.mark.usefixtures("loaded")
def test_ui_02_browse_shows_every_line_then_the_filtered_ones(open_page: OpenPage):
    app = open_page("web_pages/browse.py")
    assert len(app.dataframe[0].value) == 11
    assert "Lines 1 to 11 of 11 matching lines (page 1 of 1)." in texts(app.caption)

    app.text_input(key="browse_item").input("MILK")
    app.text_input(key="browse_from").input("2015-01-06")
    app.button(key="browse_apply").click().run()

    table = app.dataframe[0].value
    assert table[["basket_key", "item_name"]].values.tolist() == [["1_2015-01-12", "milk"]]
    assert "Filters: item name contains 'milk'; from 2015-01-06" in texts(app.caption)


@pytest.mark.usefixtures("loaded")
def test_browse_says_once_that_nothing_matches(open_page: OpenPage):
    app = open_page("web_pages/browse.py")
    app.text_input(key="browse_member").input("99")

    app.button(key="browse_apply").click().run()

    shown = texts(app.caption) + texts(app.markdown) + texts(app.info)
    assert sum("No basket line matches these filters." in text for text in shown) == 1
    assert len(app.dataframe) == 0


@pytest.mark.usefixtures("loaded")
def test_relationships_with_every_basket_deleted_says_there_is_nothing_to_choose(
    config: AppConfig, open_page: OpenPage
):
    for basket_id in (1, 2, 3, 4):
        store(config).delete_basket(basket_id)

    app = open_page("web_pages/relationships.py")

    assert not app.exception
    assert NO_ITEMS_MESSAGE in texts(app.info)
    assert [link.label for link in app.page_link] == ["Go to the Data page"]


@pytest.mark.usefixtures("loaded")
def test_browse_pages_through_the_lines(tmp_path: Path, tiny_clean_csv: Path, open_page: OpenPage):
    write_config(tmp_path, tiny_clean_csv, page_size=4)
    app = open_page("web_pages/browse.py")

    app.number_input(key="browse_page").set_value(3).run()

    assert len(app.dataframe[0].value) == 3
    assert "Lines 9 to 11 of 11 matching lines (page 3 of 3)." in texts(app.caption)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("browse_member", "abc", "Member number must be a positive whole number"),
        ("browse_to", "05-01-2015", "form YYYY-MM-DD"),
    ],
)
@pytest.mark.usefixtures("loaded")
def test_invalid_filters_are_explained_and_not_applied(
    open_page: OpenPage, field: str, value: str, message: str
):
    app = open_page("web_pages/browse.py")

    app.text_input(key=field).input(value)
    app.button(key="browse_apply").click().run()

    assert not app.exception
    assert message in texts(app.error)[0]
    assert len(app.dataframe[0].value) == 11


@pytest.mark.usefixtures("loaded")
def test_a_month_without_a_year_is_explained(open_page: OpenPage):
    app = open_page("web_pages/browse.py")

    app.number_input(key="browse_month").set_value(1)
    app.button(key="browse_apply").click().run()

    assert texts(app.error) == ["A month filter needs a year as well, got month 1."]


@pytest.mark.usefixtures("loaded")
def test_clear_filters_shows_every_line_again(open_page: OpenPage):
    app = open_page("web_pages/browse.py")
    app.number_input(key="browse_min_size").set_value(4)
    app.button(key="browse_apply").click().run()
    assert len(app.dataframe[0].value) == 4

    app.button(key="browse_clear").click().run()

    assert len(app.dataframe[0].value) == 11
    assert app.number_input(key="browse_min_size").value is None


@pytest.mark.usefixtures("loaded")
def test_export_filtered_csv_writes_a_file_and_offers_it(config: AppConfig, open_page: OpenPage):
    app = open_page("web_pages/browse.py")
    app.text_input(key="browse_member").input("1")
    app.button(key="browse_apply").click().run()

    app.button(key="export_filtered").click().run()

    exported = config.paths.export_dir / "filtered_basket_lines.csv"
    assert exported.read_text(encoding="utf-8").count("\n") == 1 + 6
    assert "Exported 6 lines to" in texts(app.success)[0]
    assert [button.label for button in app.download_button] == [
        "Download filtered_basket_lines.csv"
    ]


# --------------------------------------------------------------------------- SQL page, FR-6.3


@pytest.mark.usefixtures("loaded")
def test_ui_02_run_a_named_query(config: AppConfig, open_page: OpenPage):
    app = open_page("web_pages/sql.py")
    query = app.selectbox(key="sql_query")

    query.set_value(query.options[1]).run()
    app.button(key="sql_run_named").click().run()

    assert not app.exception
    assert app.selectbox(key="sql_query").format_func(app.selectbox(key="sql_query").value) == (
        "Q02 Most purchased items"
    )
    assert app.dataframe[0].value.values.tolist()[:2] == [["milk", 4, 3], ["bread", 3, 3]]
    assert "operation=sql_named_query" in log_text(config)


@pytest.mark.usefixtures("loaded")
def test_named_query_plan(open_page: OpenPage):
    app = open_page("web_pages/sql.py")

    app.button(key="sql_explain_named").click().run()

    assert list(app.dataframe[0].value.columns) == ["id", "parent", "notused", "detail"]


@pytest.mark.parametrize(
    "statement",
    ["DROP TABLE items", "ATTACH DATABASE 'other.db' AS rw", "DELETE FROM basket_items"],
)
@pytest.mark.usefixtures("loaded")
def test_ui_02_a_refused_statement_shows_why_and_changes_nothing(
    config: AppConfig, open_page: OpenPage, statement: str
):
    app = open_page("web_pages/sql.py")
    app.radio(key="sql_mode").set_value("Your own statement").run()

    app.text_area(key="sql_text").input(statement)
    app.button(key="sql_run_own").click().run()

    assert not app.exception
    [error] = texts(app.error)
    assert error.startswith("The statement was rejected: only queries that read data")
    # closing(): a connection's own context manager ends the transaction but leaves it open.
    with closing(sqlite3.connect(config.paths.database)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone() == (5,)
        assert connection.execute("SELECT COUNT(*) FROM basket_items").fetchone() == (11,)
    assert "result=failure" in log_text(config)


@pytest.mark.usefixtures("loaded")
def test_long_results_are_cut_with_a_notice(open_page: OpenPage):
    app = open_page("web_pages/sql.py")
    app.radio(key="sql_mode").set_value("Your own statement").run()

    app.text_area(key="sql_text").input("SELECT * FROM v_basket_lines")
    app.button(key="sql_run_own").click().run()

    assert len(app.dataframe[0].value) == 3  # ui.sql_row_limit in the test configuration
    assert texts(app.warning)[0].startswith("Only the first 3 rows are shown")


@pytest.mark.usefixtures("loaded")
def test_an_empty_statement_is_explained(open_page: OpenPage):
    app = open_page("web_pages/sql.py")
    app.radio(key="sql_mode").set_value("Your own statement").run()

    app.button(key="sql_explain_own").click().run()

    assert texts(app.error) == ["Type a statement first."]


def test_no_old_style_pages_directory_next_to_the_entry_script():
    # Streamlit runs a page opened by its URL without the entry script while a pages/
    # directory sits next to it and no session has called st.navigation yet. AppTest resets
    # that state before every run, so only this check catches it (docs/bug_log.md).
    assert not (APP_SCRIPT.parent / "pages").exists()
    assert all((APP_SCRIPT.parent / page).is_file() for page in PAGE_SCRIPTS)
