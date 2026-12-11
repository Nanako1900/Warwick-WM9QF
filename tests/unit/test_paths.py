"""Tests for showing paths in messages relative to the working directory."""

from pathlib import Path

import pytest

from basket_analytics.paths import relative_paths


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
