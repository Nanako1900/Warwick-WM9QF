"""Tests for the command-line interface (FR-6.11, NFR-3, T-CLI-01 ingest, T-CLI-03)."""

import runpy
import sqlite3
from pathlib import Path

import pytest

from basket_analytics.config import CONFIG_ENV_VAR
from basket_analytics.ui.cli import main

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


def write_config(directory: Path, raw_csv: Path) -> Path:
    path = directory / "config.toml"
    path.write_text(CONFIG_TEMPLATE.format(raw_csv=raw_csv.as_posix()), encoding="utf-8")
    return path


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


def test_ingest_is_recorded_in_the_activity_log(tmp_path: Path, tiny_dirty_csv: Path):
    main(["--config", str(write_config(tmp_path, tiny_dirty_csv)), "ingest"])

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=ingest" in log
    assert "result=success" in log
    assert "source='tiny_dirty.csv'" in log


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
    assert "ingest" in capsys.readouterr().out


def test_package_runs_as_a_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("sys.argv", ["basket_analytics", "--help"])

    with pytest.raises(SystemExit) as exit_request:
        runpy.run_module("basket_analytics", run_name="__main__")

    assert exit_request.value.code == 0
