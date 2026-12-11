"""No command-line output, log record or evidence file shows the path above the working directory.

Error messages name the file they are about. Below the user interface they are written with
absolute paths, which for a project under a home directory contain the user's name and would
appear in screenshots and evidence. Every test here runs with the working directory set to
the test's own directory, as a user runs the commands from the project root, and checks that
the absolute path of that directory appears nowhere.
"""

import shutil
from pathlib import Path

import pytest
from tests.ui.app_support import write_config

from basket_analytics.config import CONFIG_ENV_VAR
from basket_analytics.exceptions import StorageError
from basket_analytics.ui.cli import main
from basket_analytics.ui.cli_common import message_of

TEXT_SUFFIXES = {".csv", ".json", ".log", ".md", ".toml", ".txt"}


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``tmp_path`` as the working directory, with no configuration named in the environment."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(CONFIG_ENV_VAR, raising=False)
    return tmp_path


def text_files(directory: Path) -> list[Path]:
    return [path for path in directory.rglob("*") if path.suffix in TEXT_SUFFIXES]


def test_message_of_is_one_line_with_relative_paths(in_tmp: Path):
    error = StorageError(f"Cannot open\n   the database {in_tmp / 'data' / 'basket.db'}")

    assert message_of(error) == "Cannot open the database data/basket.db"


@pytest.mark.parametrize("argv", [["summary"], ["--config", "config.toml", "summary"]])
def test_a_missing_configuration_file_is_named_relative_to_the_working_directory(
    in_tmp: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
):
    assert main(argv) == 1

    err = capsys.readouterr().err
    assert err.startswith("Error: Cannot read configuration file config.toml: ")
    assert str(in_tmp) not in err


def test_reading_before_any_import_names_the_database_relative_to_the_working_directory(
    in_tmp: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    write_config(in_tmp, tiny_clean_csv)

    assert main(["summary"]) == 1

    err = capsys.readouterr().err
    assert err == (
        "Error: No data has been imported yet: the database data/processed/basket.db does not "
        "exist. Load the dataset first.\n"
    )
    log = (in_tmp / "logs" / "activity.log").read_text(encoding="utf-8")
    assert "the database data/processed/basket.db does not exist" in log
    assert str(in_tmp) not in log


def test_no_output_log_or_evidence_file_contains_the_working_directory(
    in_tmp: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    source = Path("raw") / tiny_clean_csv.name  # relative to the configuration file
    (in_tmp / "raw").mkdir()
    shutil.copyfile(tiny_clean_csv, in_tmp / source)
    write_config(in_tmp, source)
    commands = ["ingest", "summary", "queries", "validate", "charts"]

    exit_codes = [main([command]) for command in commands]
    source.unlink()
    exit_codes.append(main(["ingest"]))  # fails below the interface, naming the source file

    output = capsys.readouterr()
    assert exit_codes == [0, 0, 0, 0, 0, 1]
    assert output.err.startswith("Error: Cannot read raw/tiny_clean.csv: ")
    assert str(in_tmp) not in output.out + output.err
    files = text_files(in_tmp)
    assert {path.suffix for path in files} >= {".csv", ".json", ".log", ".md"}
    assert [path for path in files if str(in_tmp) in path.read_text(encoding="utf-8")] == []
