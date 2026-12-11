"""File paths in messages, shown relative to the working directory.

The layers below the user interface name the files their errors are about by absolute path,
which for a project under a home directory contains the user's name. Where a message
reaches the user, the command line, the dashboard and the activity log pass it through
:func:`relative_paths`, so that screenshots and evidence show ``data/processed/basket.db``
rather than the directories above the project. The exceptions themselves keep the full path.
"""

import os
from pathlib import Path


def relative_paths(text: str) -> str:
    """Show every path under the working directory in ``text`` relative to it.

    The working directory and the separator after it are removed wherever they occur, as
    :func:`basket_analytics.ui.cli_common.display_path` does for a single path. Paths
    elsewhere are left as they are; so is everything when the working directory is the
    root of the file system, under which every absolute path would lose its leading
    separator.

    Args:
        text: A message that may contain absolute paths.

    Returns:
        The message with paths under the working directory made relative.
    """
    working_directory = Path.cwd()
    if working_directory == Path(working_directory.anchor):
        return text
    return text.replace(f"{working_directory}{os.sep}", "")
