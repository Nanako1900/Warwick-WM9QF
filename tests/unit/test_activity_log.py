"""Tests for ActivityLogger (EXT-3, T-LOG-01)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from basket_analytics.activity_log import ActivityLogger
from basket_analytics.exceptions import ConfigError, DataLoadError


@pytest.fixture
def log_file(tmp_path: Path) -> Path:
    return tmp_path / "logs" / "activity.log"


@pytest.fixture
def activity_logger(log_file: Path) -> Iterator[ActivityLogger]:
    logger = ActivityLogger(log_file)
    yield logger
    logger.close()


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_success_adds_one_record_with_operation_and_result(
    activity_logger: ActivityLogger, log_file: Path
):
    activity_logger.record_success("ingest", {"rows": 12, "source": "tiny.csv"}, "12 rows loaded")

    lines = read_lines(log_file)
    assert len(lines) == 1
    assert "INFO" in lines[0]
    assert "operation=ingest" in lines[0]
    assert "result=success" in lines[0]
    assert "rows=12" in lines[0]
    assert "source='tiny.csv'" in lines[0]
    assert "12 rows loaded" in lines[0]


def test_each_operation_adds_a_record(activity_logger: ActivityLogger, log_file: Path):
    activity_logger.record_success("ingest")
    activity_logger.record_success("summary")

    lines = read_lines(log_file)
    assert len(lines) == 2
    assert "operation=summary" in lines[1]


def test_failure_records_reason_and_traceback(activity_logger: ActivityLogger, log_file: Path):
    try:
        raise DataLoadError("Cannot read data.csv")
    except DataLoadError as error:
        activity_logger.record_failure("ingest", error, {"path": "data.csv"})

    text = log_file.read_text(encoding="utf-8")
    first_line = text.splitlines()[0]
    assert "ERROR" in first_line
    assert "operation=ingest" in first_line
    assert "result=failure" in first_line
    assert "DataLoadError: Cannot read data.csv" in first_line
    assert "Traceback" in text


def test_long_parameter_summary_is_truncated(activity_logger: ActivityLogger, log_file: Path):
    activity_logger.record_success("filter", {"item_contains": "x" * 10_000})

    assert len(read_lines(log_file)[0]) < 1_000


def test_log_file_rotates_when_full(tmp_path: Path):
    log_file = tmp_path / "activity.log"
    logger = ActivityLogger(log_file, max_bytes=200, backup_count=2)
    try:
        for index in range(10):
            logger.record_success("summary", {"run": index})
    finally:
        logger.close()

    assert (tmp_path / "activity.log.1").exists()
    assert not (tmp_path / "activity.log.3").exists()


def test_two_loggers_on_one_file_do_not_duplicate_records(log_file: Path):
    first = ActivityLogger(log_file)
    second = ActivityLogger(log_file)
    try:
        first.record_success("ingest")
    finally:
        first.close()
        second.close()

    assert len(read_lines(log_file)) == 1


def test_unwritable_location_raises_config_error(tmp_path: Path):
    blocker = tmp_path / "not_a_directory"
    blocker.write_text("", encoding="utf-8")

    with pytest.raises(ConfigError, match="not_a_directory"):
        ActivityLogger(blocker / "activity.log")
