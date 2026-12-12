"""Tests for the command-line interface (FR-6.11, NFR-3)."""

import csv
import re
import runpy
import sqlite3
from pathlib import Path

import pytest

from basket_analytics.config import CONFIG_ENV_VAR, AppConfig
from basket_analytics.pipeline import IngestionPipeline
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import QueryLibrary
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import cli_queries
from basket_analytics.ui.cli import SUBCOMMANDS, main
from basket_analytics.ui.cli_ingest import format_ingest_report

CONFIG_TEMPLATE = """\
[paths]
raw_csv      = "{raw_csv}"
database     = "data/processed/basket.db"
cleaned_csv  = "data/processed/cleaned_basket_lines.csv"
rejects_csv  = "data/processed/rejected_rows.csv"
export_dir   = "exports"
evidence_dir = "evidence"
log_file     = "logs/activity.log"

[cleaning]
required_columns = ["Member_number", "Date", "itemDescription"]
date_format      = "%d-%m-%Y"

[analytics]
default_top_n      = 10
default_metric     = "lift"
min_pair_count     = 10
network_min_weight = 50
bfs_min_weight     = 30

[ui]
page_size         = 50
sql_row_limit     = 1000
sql_timeout_secs  = 2
"""


def write_config(directory: Path, raw_csv: Path, sql_row_limit: int = 1000) -> Path:
    path = directory / "config.toml"
    text = CONFIG_TEMPLATE.format(raw_csv=raw_csv.as_posix()).replace(
        "sql_row_limit     = 1000", f"sql_row_limit     = {sql_row_limit}"
    )
    path.write_text(text, encoding="utf-8")
    return path


def ingested_config(directory: Path, raw_csv: Path, sql_row_limit: int = 1000) -> Path:
    config = write_config(directory, raw_csv, sql_row_limit)
    assert main(["--config", str(config), "ingest"]) == 0
    return config


def read_csv(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def section(output: str, title: str) -> list[str]:
    """The lines under a heading of the plain-text output, up to the next blank line."""
    lines = output.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith(title))
    end = next((i for i in range(start, len(lines)) if not lines[i].strip()), len(lines))
    return lines[start + 1 : end]


def test_cli_01_ingest_builds_database_and_outputs(
    tmp_path: Path, tiny_dirty_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = write_config(tmp_path, tiny_dirty_csv)

    exit_code = main(["--config", str(config), "ingest"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert (tmp_path / "data/processed/cleaned_basket_lines.csv").exists()
    assert (tmp_path / "data/processed/rejected_rows.csv").exists()
    connection = sqlite3.connect(tmp_path / "data/processed/basket.db")
    try:
        assert connection.execute("SELECT COUNT(*) FROM basket_items").fetchone() == (13,)
    finally:
        connection.close()
    for expected in ["tiny_dirty.csv", "Raw rows", "24", "13", "invalid_date", "'NA'", "'na'"]:
        assert expected in out


def test_ingest_report_tables_are_aligned(
    tmp_path: Path, tiny_dirty_csv: Path, capsys: pytest.CaptureFixture[str]
):
    main(["--config", str(write_config(tmp_path, tiny_dirty_csv)), "ingest"])

    lines = capsys.readouterr().out.splitlines()
    start = lines.index("Database tables")
    table = lines[start + 1 : start + 6]
    assert [line.split()[0] for line in table] == [
        "members",
        "items",
        "baskets",
        "basket_items",
        "import_runs",
    ]
    assert len({len(line) for line in table}) == 1


def test_ingest_report_says_how_long_load_clean_and_store_took(
    tmp_path: Path, tiny_dirty_csv: Path
):
    config = AppConfig.from_file(write_config(tmp_path, tiny_dirty_csv))
    readings = iter([100.0, 102.5])
    result = IngestionPipeline.from_config(config).run(
        config.paths.raw_csv, clock=lambda: next(readings)
    )

    lines = format_ingest_report(result).splitlines()

    assert lines[1] == "24 raw rows -> 13 basket lines (4 duplicate rows merged, 7 rejected)"
    assert lines[2] == "Loaded, cleaned and stored in 2.50 seconds"
    assert lines[3] == ""


def test_ingest_prints_the_measured_time(
    tmp_path: Path, tiny_dirty_csv: Path, capsys: pytest.CaptureFixture[str]
):
    main(["--config", str(write_config(tmp_path, tiny_dirty_csv)), "ingest"])

    assert re.fullmatch(
        r"Loaded, cleaned and stored in \d+\.\d\d seconds", capsys.readouterr().out.splitlines()[2]
    )


def test_ingest_is_recorded_in_the_activity_log(tmp_path: Path, tiny_dirty_csv: Path):
    main(["--config", str(write_config(tmp_path, tiny_dirty_csv)), "ingest"])

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=ingest" in log
    assert "result=success" in log
    assert "source='tiny_dirty.csv'" in log
    assert re.search(
        r"result=success \| 24 raw rows -> 13 basket lines, 7 rejected, in \d+\.\d\d seconds$",
        log,
        re.MULTILINE,
    )


def test_config_can_come_from_the_environment(
    tmp_path: Path, tiny_clean_csv: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(CONFIG_ENV_VAR, str(write_config(tmp_path, tiny_clean_csv)))

    assert main(["ingest"]) == 0
    assert (tmp_path / "data/processed/basket.db").exists()


def test_domain_error_gives_one_line_and_failure_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    config = write_config(tmp_path, tmp_path / "missing.csv")

    exit_code = main(["--config", str(config), "ingest"])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith("Error: ")
    assert "missing.csv" in err
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err
    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "result=failure" in log
    assert "Traceback" in log


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ('date_format      = "%d-%m-%Y"', 'date_format      = "%Q"', "cleaning.date_format"),
        ('"Member_number", "Date"', '"member", "Date"', "cleaning.required_columns"),
        ("sql_timeout_secs  = 2", "sql_timeout_secs  = nan", "ui.sql_timeout_secs"),
        ('"exports"', '"ex\\u0000ports"', "paths.export_dir"),
    ],
)
def test_settings_that_would_break_a_command_are_refused_in_one_line(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    key: str,
):
    config = write_config(tmp_path, tiny_clean_csv)
    config.write_text(config.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    exit_code = main(["--config", str(config), "ingest"])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith(f"Error: Setting '{key}' in ")
    assert len(err.strip().splitlines()) == 1
    assert not (tmp_path / "data/processed/basket.db").exists()


def test_a_configuration_saved_as_utf16_is_refused_in_one_line(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = write_config(tmp_path, tiny_clean_csv)
    config.write_bytes(config.read_text(encoding="utf-8").encode("utf-16"))

    exit_code = main(["--config", str(config), "ingest"])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith("Error: Configuration file ")
    assert "must be saved as UTF-8" in err
    assert len(err.strip().splitlines()) == 1


def test_an_item_name_with_a_control_character_is_quarantined_on_import(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    source = tmp_path / "bell.csv"
    source.write_text(
        "Member_number,Date,itemDescription\n1,05-01-2015,milk\n1,05-01-2015,bell\x07\n",
        encoding="utf-8",
    )

    exit_code = main(["--config", str(write_config(tmp_path, source)), "ingest"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert re.search(r"Rejected: invalid_item +1", out)
    rejected = read_csv(tmp_path / "data/processed/rejected_rows.csv")
    assert rejected[1:] == [["1", "05-01-2015", "bell\x07", "invalid_item"]]


def test_missing_config_file_is_reported_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    exit_code = main(["--config", str(tmp_path / "nope.toml"), "ingest"])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert "nope.toml" in err
    assert "Traceback" not in err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["frobnicate"], "invalid choice"),
        ([], "required"),
        (["--config"], "expected one argument"),
        (["summary", "extra"], "unrecognized arguments"),
        (["queries", "--bogus"], "unrecognized arguments"),
    ],
)
def test_cli_03_bad_usage_prints_usage_and_fails(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
):
    exit_code = main(argv)

    err = capsys.readouterr().err
    assert exit_code == 2
    assert "usage:" in err
    assert message in err
    assert "Traceback" not in err


def test_help_exits_cleanly(capsys: pytest.CaptureFixture[str]):
    assert main(["--help"]) == 0
    words = " ".join(capsys.readouterr().out.split())  # argparse wraps long help lines
    for subcommand in SUBCOMMANDS:
        assert f"{subcommand.name} {subcommand.description}" in words


def test_package_runs_as_a_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("sys.argv", ["basket_analytics", "--help"])

    with pytest.raises(SystemExit) as exit_request:
        runpy.run_module("basket_analytics", run_name="__main__")

    assert exit_request.value.code == 0


# --------------------------------------------------------------------------- queries

SQL_EVIDENCE = Path("evidence") / "sql"
EXPECTED_EVIDENCE = {
    "named_queries.md",
    "query_plans.csv",
    *(f"{query.query_id}.csv" for query in QueryLibrary()),
}


def test_cli_01_queries_writes_the_appendix_files(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    exit_code = main(["--config", str(config), "queries"])

    out = capsys.readouterr().out
    evidence = tmp_path / SQL_EVIDENCE
    assert exit_code == 0
    assert {path.name for path in evidence.iterdir()} == EXPECTED_EVIDENCE
    assert read_csv(evidence / "Q01.csv") == [
        ["units", "basket_lines", "members", "items", "baskets", "first_date", "last_date"],
        ["12", "11", "3", "5", "4", "2015-01-05", "2015-07-21"],
    ]
    assert read_csv(evidence / "Q02.csv")[:3] == [
        ["item", "units", "baskets"],
        ["milk", "4", "3"],
        ["bread", "3", "3"],
    ]
    assert "Q14" in out
    assert "named_queries.md" in out


def test_queries_markdown_holds_every_query_from_the_library(tmp_path: Path, tiny_clean_csv: Path):
    config = ingested_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "queries"])

    markdown = (tmp_path / SQL_EVIDENCE / "named_queries.md").read_text(encoding="utf-8")
    for query in QueryLibrary():
        assert f"## {query.query_id} {query.title}" in markdown
        assert query.traced_purpose in markdown  # the requirement ids stay in the evidence
        assert query.sql.strip() in markdown
    assert "| milk | 4 | 3 |" in markdown
    assert markdown.count("```text") == 3
    assert "SEARCH" in markdown


def test_query_plans_cover_member_date_and_item_retrieval(tmp_path: Path, tiny_clean_csv: Path):
    config = ingested_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "queries"])

    rows = read_csv(tmp_path / SQL_EVIDENCE / "query_plans.csv")
    assert rows[0] == ["plan", "id", "parent", "detail"]
    assert {row[0] for row in rows[1:]} == {
        "Retrieval by member",
        "Retrieval by date range",
        "Retrieval by item",
    }


def test_queries_write_every_row_whatever_the_consoles_row_limit(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    config = ingested_config(tmp_path, tiny_clean_csv, sql_row_limit=2)
    monkeypatch.setattr(cli_queries, "PREVIEW_ROWS", 2)
    capsys.readouterr()

    assert main(["--config", str(config), "queries"]) == 0

    out = capsys.readouterr().out
    evidence = tmp_path / SQL_EVIDENCE
    assert len(read_csv(evidence / "Q08.csv")) == 1 + 8
    assert next(line for line in out.splitlines() if "Q08" in line).split()[-1] == "8"
    markdown = (evidence / "named_queries.md").read_text(encoding="utf-8")
    q08 = markdown[markdown.index("## Q08") : markdown.index("## Q09")]
    assert "showing 2 of 8 rows" in q08
    assert q08.count("\n| ") == 1 + 2  # header and two rows


def test_queries_are_recorded_in_the_activity_log(tmp_path: Path, tiny_clean_csv: Path):
    config = ingested_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "queries"])

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=queries" in log
    assert "14 queries" in log


def test_unwritable_evidence_directory_gives_one_line(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    (tmp_path / "evidence").write_text("a file where the directory should be", encoding="utf-8")
    capsys.readouterr()

    exit_code = main(["--config", str(config), "queries"])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith("Error: Cannot write the SQL evidence")
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err


@pytest.mark.parametrize("command", ["queries", "summary"])
def test_reading_before_any_import_says_no_data_yet(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str], command: str
):
    config = write_config(tmp_path, tiny_clean_csv)

    exit_code = main(["--config", str(config), command])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith("Error: No data has been imported yet")
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "evidence").exists()
    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert f"| WARNING | operation={command}" in log  # a user's mistake, not a failure
    assert "result=failure" in log
    assert "Traceback" not in log


# --------------------------------------------------------------------------- summary


def test_cli_02_summary_prints_overview_and_rankings(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    exit_code = main(["--config", str(config), "summary"])

    out = capsys.readouterr().out
    assert exit_code == 0
    overview = {line.split()[0]: line.split()[-1] for line in section(out, "Dataset overview")}
    assert overview["Units"] == "12"
    assert overview["Baskets"] == "4"
    top = section(out, "Most purchased items")
    assert top[0].split() == ["item", "units", "baskets"]
    assert [line.split()[0] for line in top[1:]] == ["milk", "bread", "butter", "eggs", "jam"]
    bottom = section(out, "Least purchased items")
    assert [line.split()[0] for line in bottom[1:]] == ["jam", "butter", "eggs", "bread", "milk"]
    members = section(out, "Most active members")
    assert [line.split() for line in members[1:]] == [
        ["1", "2", "7"],
        ["2", "1", "4"],
        ["3", "1", "1"],
    ]


def test_summary_of_an_emptied_database_shows_a_dash_for_the_dates(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    repository = BasketRepository(DatabaseManager(AppConfig.from_file(config).paths.database))
    for basket_id in (1, 2, 3, 4):
        repository.delete_basket(basket_id)
    capsys.readouterr()

    main(["--config", str(config), "summary"])

    overview = section(capsys.readouterr().out, "Dataset overview")
    assert "  First basket date  -" in overview
    assert "  Last basket date   -" in overview
    assert "NULL" not in "\n".join(overview)


def test_queries_print_a_dash_where_sql_gives_no_value(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    main(["--config", str(config), "queries"])

    out = capsys.readouterr().out
    assert "NULL" not in out.replace("NOT NULL", "")
    markdown = (tmp_path / "evidence/sql/named_queries.md").read_text(encoding="utf-8")
    assert "| 2015-01 | 3 | - |" in markdown  # Q05: the first month has no change


def test_summary_tables_are_aligned(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    main(["--config", str(config), "summary"])

    out = capsys.readouterr().out
    for title in ["Dataset overview", "Most purchased items", "Most active members"]:
        assert len({len(line) for line in section(out, title)}) == 1, title


def test_summary_is_recorded_in_the_activity_log(tmp_path: Path, tiny_clean_csv: Path):
    config = ingested_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "summary"])

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=summary" in log
    assert "result=success" in log
