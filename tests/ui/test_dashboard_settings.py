"""The dashboard's Streamlit settings apply wherever it is started from (NFR-1).

The settings live in ``.streamlit/config.toml`` next to the entry script. ``streamlit run``
reads that file after the user's global file and the working directory's file, so it wins
over both, whether the dashboard is started by ``basket-analytics dashboard`` or by
``streamlit run`` from any directory. Flags on the command line still win over it.
"""

import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from streamlit import config as streamlit_config

from basket_analytics.ui.cli_dashboard import APP_SCRIPT

SETTINGS_FILE = APP_SCRIPT.parent / ".streamlit" / "config.toml"
EXPECTED = {
    "theme.base": "light",
    "browser.gatherUsageStats": False,
    "server.address": "localhost",
    "server.showEmailPrompt": False,
    "client.toolbarMode": "viewer",
}
"""A light theme for the screenshots, no usage statistics, no email prompt on the first run,
a server reachable from this computer only, since the Manage page changes data, and no
developer options (such as the Deploy button) in the toolbar."""


@pytest.fixture
def options_read_from_elsewhere(tmp_path: Path) -> Iterator[None]:
    """Streamlit's options as ``streamlit run`` reads them for the entry script from tmp_path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(tmp_path)
        patch.setattr(streamlit_config, "_main_script_path", str(APP_SCRIPT))
        streamlit_config.get_config_options(force_reparse=True)
        yield
    streamlit_config.get_config_options(force_reparse=True)


def test_the_settings_file_holds_exactly_the_dashboard_settings():
    with SETTINGS_FILE.open("rb") as handle:
        settings = tomllib.load(handle)

    found = {
        f"{section}.{name}": value
        for section, table in settings.items()
        for name, value in table.items()
    }
    assert found == EXPECTED


@pytest.mark.usefixtures("options_read_from_elsewhere")
@pytest.mark.parametrize(("option", "value"), EXPECTED.items())
def test_streamlit_applies_each_setting_from_any_working_directory(option: str, value: object):
    assert streamlit_config.get_option(option) == value
