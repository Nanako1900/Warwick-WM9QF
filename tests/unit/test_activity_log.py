"""Tests for ActivityLogger (EXT-3)."""

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from basket_analytics.activity_log import ActivityLogger, read_recent_records
from basket_analytics.exceptions import (
    BasketSystemError,
    ConfigError,
    DataLoadError,
    InvalidInputError,
    MissingColumnsError,
    NoDataError,
    QueryError,
    RecordConflictError,
    RecordNotFoundError,
    StorageError,
)
from basket_analytics.paths import PYTHON_PLACEHOLDER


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


def test_paths_under_the_working_directory_are_written_relative_to_it(
    tmp_path: Path, log_file: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "data" / "basket.csv"
    logger = ActivityLogger(log_file)
    try:
        logger.record_success("export", {"file": str(source)}, f"Wrote {source}")
        try:
            raise DataLoadError(f"Cannot read {source}")
        except DataLoadError as error:
            logger.record_failure("ingest", error, {"file": str(source)})
    finally:
        logger.close()

    text = log_file.read_text(encoding="utf-8")
    assert str(tmp_path) not in text
    assert "DataLoadError: Cannot read data/basket.csv" in text
    assert [record.detail for record in read_recent_records(log_file, 2)] == [
        "DataLoadError: Cannot read data/basket.csv",
        "Wrote data/basket.csv",
    ]


def test_tracebacks_name_no_file_by_its_path_under_the_home_directory(
    tmp_path: Path, log_file: Path, monkeypatch: pytest.MonkeyPatch
):
    # The working directory is elsewhere, so only the other shortenings can hide the frames
    # of this test file (in the project), of the standard library and of installed packages.
    monkeypatch.chdir(tmp_path)
    logger = ActivityLogger(log_file)
    try:
        try:
            json.loads("{")  # fails inside the standard library, whose frames name its files
        except ValueError as error:
            raise StorageError("The saved file is not valid") from error
    except StorageError as error:
        logger.record_failure("read", error, {})
    finally:
        logger.close()

    text = log_file.read_text(encoding="utf-8").replace("\\", "/")
    assert "Traceback" in text
    for directory in {Path.home(), Path(sys.prefix), Path(sys.base_prefix)}:
        assert directory.as_posix() not in text
    assert f"{PYTHON_PLACEHOLDER}/" in text  # the frames of json/decoder.py
    if Path(__file__).is_relative_to(Path.home()):  # a project under the home directory
        assert "~/" in text


@pytest.mark.parametrize(
    ("error", "level"),
    [
        (InvalidInputError("Date must be a real calendar date"), "WARNING"),
        (RecordNotFoundError("Basket 99 does not exist."), "WARNING"),
        (RecordConflictError("An item called 'jam' already exists."), "WARNING"),
        (QueryError("The statement was rejected: only queries that read data"), "WARNING"),
        (NoDataError("No data has been imported yet."), "WARNING"),
        (MissingColumnsError(["Date"], "data.csv"), "WARNING"),
        (DataLoadError("Cannot read data.csv"), "ERROR"),
        (StorageError("The database is locked."), "ERROR"),
        (ConfigError("Cannot open activity log"), "ERROR"),
    ],
)
def test_a_refused_request_is_a_warning_and_a_failure_of_the_system_an_error(
    activity_logger: ActivityLogger, log_file: Path, error: BasketSystemError, level: str
):
    activity_logger.record_failure("operation", error, {})

    [record] = read_recent_records(log_file, 1)
    assert (record.level, record.result) == (level, "failure")
    assert "Traceback" not in record.detail


def raised(error: BasketSystemError) -> BasketSystemError:
    """``error`` after it was raised, so that it has a traceback."""
    try:
        raise error
    except BasketSystemError as caught:
        return caught


def test_only_a_failure_of_the_system_carries_its_traceback(
    activity_logger: ActivityLogger, log_file: Path
):
    activity_logger.record_failure("sql", raised(QueryError("rejected")), {})
    assert "Traceback" not in log_file.read_text(encoding="utf-8")

    activity_logger.record_failure("browse", raised(StorageError("disk I/O error")), {})
    assert "Traceback" in log_file.read_text(encoding="utf-8")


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


# --------------------------------------------------------------------------- reading back


def test_recent_records_are_newest_first_without_tracebacks(
    activity_logger: ActivityLogger, log_file: Path
):
    activity_logger.record_success("ingest", {"source": "tiny.csv"}, "12 rows loaded")
    try:
        raise DataLoadError("Cannot read data.csv")
    except DataLoadError as error:
        activity_logger.record_failure("export", error, {"path": "out.csv"})
    activity_logger.record_success("summary")

    records = read_recent_records(log_file, 10)

    assert [record.operation for record in records] == ["summary", "export", "ingest"]
    failure = records[1]
    assert (failure.level, failure.result) == ("ERROR", "failure")
    assert failure.params == "path='out.csv'"
    assert failure.detail == "DataLoadError: Cannot read data.csv"
    assert records[0].params == "-"
    assert records[0].detail == ""
    assert records[2].timestamp[:4].isdigit()
    assert all("Traceback" not in str(record) for record in records)


def test_recent_records_are_limited_to_the_newest(activity_logger: ActivityLogger, log_file: Path):
    for index in range(5):
        activity_logger.record_success("summary", {"run": index})

    records = read_recent_records(log_file, 2)

    assert [record.params for record in records] == ["run=4", "run=3"]


def test_a_separator_inside_the_parameters_does_not_split_the_record(
    activity_logger: ActivityLogger, log_file: Path
):
    activity_logger.record_success("sql", {"sql": "a | b"}, "3 rows")

    [record] = read_recent_records(log_file, 1)

    assert record.params == "sql='a | b'"
    assert (record.result, record.detail) == ("success", "3 rows")


def test_no_log_file_yet_gives_no_records(tmp_path: Path):
    assert read_recent_records(tmp_path / "missing.log", 10) == []


def test_reading_records_needs_a_positive_limit(log_file: Path):
    with pytest.raises(InvalidInputError, match="at least 1"):
        read_recent_records(log_file, 0)


def test_an_unreadable_log_raises_config_error(tmp_path: Path):
    (tmp_path / "activity.log").mkdir()  # a directory where the file should be

    with pytest.raises(ConfigError, match=r"activity\.log"):
        read_recent_records(tmp_path / "activity.log", 10)
