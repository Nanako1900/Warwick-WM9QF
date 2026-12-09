"""The ``dashboard`` subcommand: start the Streamlit dashboard (NFR-1).

A shortcut for ``streamlit run src/basket_analytics/ui/streamlit_app.py``: it starts
Streamlit with the same Python interpreter and passes on the configuration file this command
was given, so ``basket-analytics --config other.toml dashboard`` opens the dashboard on
``other.toml`` (docs/02 §5.1). The command returns when Streamlit stops (Ctrl+C).
"""

import subprocess
import sys
from pathlib import Path
from typing import TextIO

from basket_analytics.config import AppConfig
from basket_analytics.ui.cli_common import EXIT_SUCCESS, display_path

DASHBOARD = "dashboard"
APP_SCRIPT = Path(__file__).resolve().with_name("streamlit_app.py")


def dashboard_command(config: AppConfig) -> list[str]:
    """The command that starts the dashboard on ``config``'s file."""
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(APP_SCRIPT),
        "--",
        "--config",
        str(config.source),
    ]


def run_dashboard(config: AppConfig, stdout: TextIO) -> int:
    """Start the dashboard and wait until it stops; return Streamlit's exit status."""
    stdout.write(
        f"Starting the dashboard with {display_path(config.source)}. Stop it with Ctrl+C.\n"
    )
    stdout.flush()
    try:
        # The arguments are fixed apart from two paths, and no shell is involved.
        return subprocess.call(dashboard_command(config))  # noqa: S603
    except KeyboardInterrupt:  # Ctrl+C stops Streamlit and this command together
        return EXIT_SUCCESS
