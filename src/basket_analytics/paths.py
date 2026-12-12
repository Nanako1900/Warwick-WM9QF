"""File paths in messages, shown relative to the working directory.

The layers below the user interface name the files their errors are about by absolute path,
which for a project under a home directory contains the user's name. Where a message
reaches the user, the command line, the dashboard and the activity log pass it through
:func:`relative_paths`, so that screenshots and evidence show ``data/processed/basket.db``
rather than the directories above the project. The exceptions themselves keep the full path.
"""

import os
import sys
from pathlib import Path

ENVIRONMENT_PLACEHOLDER = "<environment>"
"""Shown in a traceback for the virtual environment's directory (``sys.prefix``)."""

PYTHON_PLACEHOLDER = "<python>"
"""Shown in a traceback for the Python installation's directory (``sys.base_prefix``)."""

HOME_PLACEHOLDER = "~"
"""Shown in a traceback for the home directory, as a shell writes it."""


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


def short_paths(text: str) -> str:
    """Like :func:`relative_paths`, and then hide the directories above every other path.

    A traceback also names the files of the standard library and of installed packages, which
    usually lie under the home directory. After the working directory, the virtual
    environment's directory becomes :data:`ENVIRONMENT_PLACEHOLDER`, the Python installation's
    :data:`PYTHON_PLACEHOLDER` and the home directory :data:`HOME_PLACEHOLDER`, the longest
    first, so that a directory inside another keeps its own name. A directory is replaced only
    where a path continues inside it, and never when it is the root of the file system.

    Args:
        text: A message or a formatted record with its traceback.

    Returns:
        The text without the absolute paths of the user's directories.
    """
    shortened = relative_paths(text)
    # An installation reached through a symbolic link names its files by the real directory.
    placeholders = {
        os.path.realpath(sys.prefix): ENVIRONMENT_PLACEHOLDER,
        sys.prefix: ENVIRONMENT_PLACEHOLDER,
        os.path.realpath(sys.base_prefix): PYTHON_PLACEHOLDER,
        sys.base_prefix: PYTHON_PLACEHOLDER,  # the same directory when there is no environment
        str(Path.home()): HOME_PLACEHOLDER,
    }
    for directory in sorted(placeholders, key=len, reverse=True):
        if Path(directory) != Path(Path(directory).anchor):
            shortened = shortened.replace(
                f"{directory}{os.sep}", f"{placeholders[directory]}{os.sep}"
            )
    return shortened
