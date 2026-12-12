"""Tests for showing paths in messages relative to the working directory."""

import os
import sys
from pathlib import Path

import pytest

from basket_analytics.paths import (
    ENVIRONMENT_PLACEHOLDER,
    HOME_PLACEHOLDER,
    PYTHON_PLACEHOLDER,
    relative_paths,
    short_paths,
)


def test_every_path_under_the_working_directory_loses_its_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    database = tmp_path / "data" / "processed" / "basket.db"
    config = tmp_path / "config.toml"

    shown = relative_paths(f"Copy {database} next to {config}: done")

    assert shown == "Copy data/processed/basket.db next to config.toml: done"


def test_paths_outside_the_working_directory_are_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    text = f"Cannot read {tmp_path / 'project2' / 'config.toml'} or {tmp_path / 'other.csv'}"

    assert relative_paths(text) == text


def test_the_file_system_root_as_working_directory_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.chdir(Path.cwd().anchor)

    assert relative_paths("Cannot read /etc/hosts or data/x.csv") == (
        "Cannot read /etc/hosts or data/x.csv"
    )


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory holding the Python installation, an environment and the project."""
    home = tmp_path / "home" / "someone"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(sys, "base_prefix", str(home / ".local" / "python3.12"))
    monkeypatch.setattr(sys, "prefix", str(home / "project" / ".venv"))
    (home / "project").mkdir(parents=True)
    monkeypatch.chdir(home / "project")
    return home


def test_short_paths_hide_the_home_directory_python_and_its_environment(machine: Path):
    sep = os.sep
    text = (
        f"{machine / '.local' / 'python3.12' / 'lib' / 'contextlib.py'}, "
        f"{machine / 'project' / '.venv' / 'lib' / 'site-packages' / 'pandas' / 'io.py'}, "
        f"{machine / 'project' / 'src' / 'app.py'}, {machine / 'other' / 'notes.txt'}"
    )

    assert short_paths(text) == (
        f"{PYTHON_PLACEHOLDER}{sep}lib{sep}contextlib.py, "
        f".venv{sep}lib{sep}site-packages{sep}pandas{sep}io.py, "
        f"src{sep}app.py, {HOME_PLACEHOLDER}{sep}other{sep}notes.txt"
    )


def test_an_environment_outside_the_working_directory_gets_its_own_placeholder(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(sys, "prefix", str(machine / "envs" / "basket"))

    shown = short_paths(str(machine / "envs" / "basket" / "lib" / "x.py"))

    assert shown == f"{ENVIRONMENT_PLACEHOLDER}{os.sep}lib{os.sep}x.py"


def test_a_directory_is_replaced_only_where_a_path_continues_inside_it(machine: Path):
    sibling = f"{machine}2{os.sep}file.txt"  # shares the home directory's name as a prefix

    assert short_paths(sibling) == sibling


def test_a_home_directory_that_is_the_file_system_root_is_left_alone(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    root = Path(machine.anchor)
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    text = str(root / "etc" / "hosts")

    assert short_paths(text) == text


@pytest.mark.usefixtures("machine")
def test_a_python_installation_behind_a_symbolic_link_is_hidden_by_its_real_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Homebrew, for one, gives ``sys.base_prefix`` as a link, and tracebacks name the target.
    real = tmp_path / "cellar" / "python" / "3.12.1"
    real.mkdir(parents=True)
    link = tmp_path / "opt-python"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(sys, "base_prefix", str(link))
    sep = os.sep

    text = f"{real / 'lib' / 'json' / 'decoder.py'}, {link / 'lib' / 'json' / 'decoder.py'}"

    assert short_paths(text) == (
        f"{PYTHON_PLACEHOLDER}{sep}lib{sep}json{sep}decoder.py, "
        f"{PYTHON_PLACEHOLDER}{sep}lib{sep}json{sep}decoder.py"
    )
