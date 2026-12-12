"""What the dashboard writes to the activity log for failures (EXT-3).

Every action a user takes (submitting a form, applying filters, starting a load) is recorded
each time, even if it fails the same way as before. A read the page makes whenever it is
drawn is recorded once while it keeps failing the same way, because pages rerun on every
click. Data: ``tiny_clean.csv`` (tests/fixtures/README.md).
"""

from collections.abc import Callable, Iterable
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from basket_analytics.activity_log import ActivityRecord, read_recent_records
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import ConfigError, StorageError
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import web_feedback
from basket_analytics.visualisation.charts import VisualisationService

OpenPage = Callable[[str], AppTest]
INVALID_DATE = "2015-02-31"
RECORDS = 100


def failures(config: AppConfig, operation: str) -> list[ActivityRecord]:
    """The failure records of ``operation``, oldest first."""
    records = read_recent_records(config.paths.log_file, RECORDS)
    return [r for r in reversed(records) if r.operation == operation and r.result == "failure"]


def texts(elements: Iterable[Any]) -> list[str]:
    return [str(element.value) for element in elements]


def locked(*_args: object) -> object:
    raise StorageError("Reading failed: database is locked")


@pytest.mark.usefixtures("loaded")
def test_the_same_refused_form_submitted_twice_is_recorded_twice(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/manage.py")
    app.text_input(key="add_member").input("7")
    app.text_input(key="add_date").input(INVALID_DATE)
    app.selectbox(key="add_item").set_value("milk")

    app.button(key="add_submit").click().run()
    app.button(key="add_submit").click().run()

    records = failures(config, "add_line")
    assert [record.level for record in records] == ["WARNING", "WARNING"]
    assert records[0].detail == records[1].detail


@pytest.mark.usefixtures("loaded")
def test_applying_the_same_refused_filter_twice_is_recorded_twice(
    config: AppConfig, open_page: OpenPage
):
    app = open_page("web_pages/browse.py")
    app.text_input(key="browse_from").input(INVALID_DATE)

    app.button(key="browse_apply").click().run()
    app.button(key="browse_apply").click().run()

    assert [record.level for record in failures(config, "filter_lines")] == ["WARNING", "WARNING"]


@pytest.mark.usefixtures("loaded")
def test_each_refresh_that_cannot_count_the_stored_rows_is_recorded(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    monkeypatch.setattr(BasketRepository, "table_counts", locked)
    app = open_page("web_pages/data.py")

    app.button(key="load_dataset").click().run()
    app.button(key="load_dataset").click().run()

    assert len(failures(config, "load_dataset")) == 2
    assert len(failures(config, "table_counts")) == 1  # drawn on every run, recorded once


@pytest.mark.usefixtures("loaded")
def test_a_read_failure_the_log_could_not_record_is_recorded_on_the_next_run(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    def unwritable(*_args: object) -> object:
        raise ConfigError("Cannot open activity log logs/activity.log: Permission denied")

    activity_logger = web_feedback.ActivityLogger
    monkeypatch.setattr(BasketRepository, "count_lines", locked)
    monkeypatch.setattr(web_feedback, "ActivityLogger", unwritable)
    app = open_page("web_pages/browse.py")

    assert texts(app.warning) == [
        "The activity log could not record this: "
        "Cannot open activity log logs/activity.log: Permission denied"
    ]
    assert not config.paths.log_file.exists()

    monkeypatch.setattr(web_feedback, "ActivityLogger", activity_logger)
    app.run()
    app.run()

    assert len(failures(config, "filter_lines")) == 1


@pytest.mark.usefixtures("loaded")
def test_ch7_failures_at_the_two_scopes_are_recorded_separately(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch, open_page: OpenPage
):
    monkeypatch.setattr(VisualisationService, "observed_vs_shuffled", locked)
    app = open_page("web_pages/relationships.py")
    scope = app.radio(key="relationships_scope")

    scope.set_value(scope.options[1]).run()
    scope.set_value(scope.options[0]).run()

    records = failures(config, "chart")
    assert [record.params for record in records] == [
        "chart='CH-7', scope='basket'",
        "chart='CH-7', scope='member'",
    ]
