"""Fixtures for the dashboard tests: a temporary configuration and AppTest.

Every test gets its own configuration file in ``tmp_path``, named by ``BASKET_CONFIG`` as the
dashboard looks it up, so the database, exports, evidence and log all live in
the test's own directory. The source CSV is ``tiny_clean.csv`` (tests/fixtures/README.md).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from tests.ui.app_support import run_page, write_config

from basket_analytics.config import CONFIG_ENV_VAR, AppConfig
from basket_analytics.pipeline import IngestionPipeline


@pytest.fixture(autouse=True)
def no_project_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Name a configuration file that does not exist, until a test writes its own.

    Without ``BASKET_CONFIG`` the dashboard reads ``config.toml`` in the working directory,
    which for the test run is the project's own: a page opened by a test that forgot its
    configuration would write to the project's database and activity log.
    """
    monkeypatch.setenv(CONFIG_ENV_VAR, str(tmp_path / "no_configuration.toml"))


@pytest.fixture
def config_path(
    tmp_path: Path, tiny_clean_csv: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    path = write_config(tmp_path, tiny_clean_csv)
    monkeypatch.setenv(CONFIG_ENV_VAR, str(path))
    yield path
    st.cache_resource.clear()


@pytest.fixture
def config(config_path: Path) -> AppConfig:
    return AppConfig.from_file(config_path)


@pytest.fixture
def loaded(config: AppConfig) -> AppConfig:
    """The configuration after ``tiny_clean.csv`` has been imported."""
    IngestionPipeline.from_config(config).run(config.paths.raw_csv)
    return config


@pytest.fixture
def open_page() -> Callable[[str], AppTest]:
    """Opens a page of the dashboard; see :func:`run_page`."""
    return run_page
