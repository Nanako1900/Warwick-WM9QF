"""Tests for the ``charts``, ``validate`` and ``dashboard`` subcommands (FR-6.11).

A temporary configuration with five shuffles and a frequent-pair threshold of 2 keeps the null
model fast on ``tiny_clean.csv``, whose strongest pair is bread and milk (3 baskets).
"""

import json
import subprocess
from datetime import date
from pathlib import Path

import pytest
from tests.integration.test_cli import ingested_config, write_config

from basket_analytics.analytics.validation_store import ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import cli_dashboard
from basket_analytics.ui.cli import main
from basket_analytics.visualisation.charts import CHART_FILES

VALIDATION_SECTION = """
[validation]
shuffles       = 5
seed           = 3
pair_threshold = 2
"""
ALGORITHMS = Path("evidence") / "algorithms"
CHARTS = Path("evidence") / "charts"
WITHOUT_CH7 = {name for chart, name in CHART_FILES.items() if chart != "CH-7"}


def validated_config(directory: Path, raw_csv: Path) -> Path:
    """An ingested configuration with a fast null model."""
    config = ingested_config(directory, raw_csv)
    with config.open("a", encoding="utf-8") as handle:
        handle.write(VALIDATION_SECTION)
    return config


def test_cli_02_validate_prints_the_findings_and_writes_the_evidence(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = validated_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    exit_code = main(["--config", str(config), "validate"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert out.startswith("Permutation null model at basket level: 5 shuffles, seed 3;")
    for expected in [
        "Real data against the shuffles",
        "pairs",
        "max_lift",
        "critical value, upper",
        "pair                    bread and milk",
        "family-wise adjusted p  0.5",
        "verdict                 within chance",
        "not enough to claim an association",
    ]:
        assert expected in out
    assert {path.name for path in (tmp_path / ALGORITHMS).iterdir()} == {
        "validation_basket.json",
        "validation_summary.csv",
        "validation_summary.md",
        "ch7_observed_vs_shuffled.png",
    }


def test_validate_saves_a_current_result_for_the_dashboard(tmp_path: Path, tiny_clean_csv: Path):
    config = validated_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "validate"])

    settings = AppConfig.from_file(config)
    version = BasketRepository(DatabaseManager(settings.paths.database)).data_version()
    result = ValidationStore(settings.paths.evidence_dir).load_current(version)
    assert result is not None
    assert (result.repetitions, result.seed, result.min_pair_count) == (5, 3, 2)
    header = json.loads((tmp_path / ALGORITHMS / "validation_basket.json").read_text("utf-8"))
    assert header["shuffles"] == 5


def test_validate_summary_files(tmp_path: Path, tiny_clean_csv: Path):
    config = validated_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "validate"])

    summary = (tmp_path / ALGORITHMS / "validation_summary.csv").read_text("utf-8").splitlines()
    assert summary[0] == (
        "measure,real,shuffled_min,shuffled_mean,shuffled_max,percentile,within_chance"
    )
    assert [line.split(",")[0] for line in summary[1:4]] == ["pairs", "lift_above_one", "max_lift"]
    markdown = (tmp_path / ALGORITHMS / "validation_summary.md").read_text("utf-8")
    assert markdown.startswith("# Association validation")
    assert "| measure | real |" in markdown
    assert "- pair: bread and milk" in markdown
    assert "- pairs beyond chance: 0" in markdown


def test_validate_is_recorded_in_the_activity_log(tmp_path: Path, tiny_clean_csv: Path):
    config = validated_config(tmp_path, tiny_clean_csv)

    main(["--config", str(config), "validate"])

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=validate" in log
    assert "shuffles=5" in log
    assert "result=success" in log


def test_cli_01_charts_without_a_validation_saves_ch1_to_ch6_and_says_why(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = ingested_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    exit_code = main(["--config", str(config), "charts"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert {path.name for path in (tmp_path / CHARTS).iterdir()} == WITHOUT_CH7
    assert all(path.stat().st_size > 0 for path in (tmp_path / CHARTS).iterdir())
    assert "Saved 6 charts to" in out
    assert (
        "CH-7 was not drawn: no validation result has been saved. Run `validate` first, "
        "then `charts`."
    ) in out


def test_charts_use_a_current_validation(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = validated_config(tmp_path, tiny_clean_csv)
    main(["--config", str(config), "validate"])
    capsys.readouterr()

    main(["--config", str(config), "charts"])

    out = capsys.readouterr().out
    assert "Saved 7 charts to" in out
    assert "CH-7 uses the saved validation result" in out


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("rebuild", "the saved validation result was computed on a different database"),
        ("add a line", "the data have changed since the saved validation result was computed"),
    ],
)
def test_charts_leave_an_existing_ch7_alone_without_a_current_validation(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    change: str,
    reason: str,
):
    config = validated_config(tmp_path, tiny_clean_csv)
    main(["--config", str(config), "validate"])
    main(["--config", str(config), "charts"])
    ch7 = tmp_path / CHARTS / CHART_FILES["CH-7"]
    before = ch7.read_bytes()
    database = AppConfig.from_file(config).paths.database
    if change == "rebuild":  # a new database file, as in a fresh clone of the repository
        database.unlink()
        main(["--config", str(config), "ingest"])
    else:
        BasketRepository(DatabaseManager(database)).add_line(3, date(2015, 7, 21), "jam")
    capsys.readouterr()

    exit_code = main(["--config", str(config), "charts"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert ch7.read_bytes() == before
    assert "Saved 6 charts to" in out
    assert f"CH-7 was not drawn: {reason}" in out
    assert "Any CH-7 file already there was left unchanged." in out


@pytest.mark.parametrize("command", ["charts", "validate"])
def test_charts_and_validate_before_any_import_say_no_data_yet(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str], command: str
):
    config = write_config(tmp_path, tiny_clean_csv)

    exit_code = main(["--config", str(config), command])

    err = capsys.readouterr().err
    assert exit_code == 1
    assert err.startswith("Error: No data has been imported yet")
    assert "Traceback" not in err
    assert not (tmp_path / "evidence").exists()


def test_dashboard_starts_streamlit_with_the_same_configuration(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    config = write_config(tmp_path, tiny_clean_csv)
    started: list[list[str]] = []

    def fake_call(command: list[str]) -> int:
        started.append(command)
        return 0

    monkeypatch.setattr(subprocess, "call", fake_call)

    exit_code = main(["--config", str(config), "dashboard"])

    assert exit_code == 0
    [command] = started
    assert command[1:4] == ["-m", "streamlit", "run"]
    assert Path(command[4]).name == "streamlit_app.py"
    assert Path(command[4]).is_file()
    assert command[5:] == ["--", "--config", str(config.resolve())]
    assert "Stop it with Ctrl+C" in capsys.readouterr().out


def test_dashboard_stopped_with_ctrl_c_exits_cleanly(
    tmp_path: Path, tiny_clean_csv: Path, monkeypatch: pytest.MonkeyPatch
):
    config = write_config(tmp_path, tiny_clean_csv)

    def interrupted(_command: list[str]) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_dashboard.subprocess, "call", interrupted)

    assert main(["--config", str(config), "dashboard"]) == 0
