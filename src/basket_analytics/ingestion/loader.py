"""Reading the raw basket CSV (FR-2.1).

Every column is read as text with pandas' default missing-value detection switched off
(``dtype=str, keep_default_na=False``): otherwise items called ``NA``, ``None`` or ``null``
would silently become missing values. Deciding what counts as missing is the cleaner's job.
"""

import hashlib
import io
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from basket_analytics.exceptions import DataLoadError, MissingColumnsError

MEMBER_COLUMN = "Member_number"
DATE_COLUMN = "Date"
ITEM_COLUMN = "itemDescription"
REQUIRED_COLUMNS = (MEMBER_COLUMN, DATE_COLUMN, ITEM_COLUMN)

# utf-8-sig also accepts a leading byte-order mark, which spreadsheet programs often add.
CSV_ENCODING = "utf-8-sig"

OTHER_SEPARATORS = (";", "\t")
"""Separators some spreadsheet programs use instead of commas (``;`` in many European locales)."""

SEPARATOR_HINT = (
    "The file must be comma-separated, but its header line contains ';' or a tab: save it "
    "again as comma-separated values."
)


@dataclass(frozen=True)
class LoadedData:
    """The raw contents of a source file.

    Attributes:
        frame: Every row and column of the file as text, with header names stripped of
            surrounding whitespace. The data frame itself is mutable; treat it as read-only.
        source: The file that was read.
        md5: Hex MD5 digest of the file's bytes, recorded for traceability (FR-3.12).
    """

    frame: pd.DataFrame
    source: Path
    md5: str


def require_columns(
    frame: pd.DataFrame, required: Sequence[str], source: str = "", hint: str = ""
) -> pd.DataFrame:
    """Return a copy of ``frame`` with stripped column names, checking required columns exist.

    Args:
        frame: The data to check; it is not modified.
        required: Column names that must be present after stripping.
        source: Optional description of the data's origin, used in the error message.
        hint: Advice added to the message when none of the required columns is present.

    Returns:
        A new data frame whose column names have no surrounding whitespace.

    Raises:
        MissingColumnsError: If any required column is absent.
    """
    renamed = frame.rename(columns=lambda name: str(name).strip())
    missing = [name for name in required if name not in renamed.columns]
    if missing:
        raise MissingColumnsError(missing, source, hint if len(missing) == len(required) else "")
    return renamed


class DataLoader:
    """Reads the basket CSV and checks that the required columns are present."""

    def __init__(self, required_columns: Sequence[str] = REQUIRED_COLUMNS) -> None:
        """Create a loader.

        Args:
            required_columns: Columns that must exist in every file (from ``config.toml``).
        """
        self._required_columns = tuple(required_columns)

    def load(self, path: Path) -> LoadedData:
        """Read a CSV file.

        Lines that are empty or contain only whitespace are skipped by the CSV parser, so
        they do not appear in the frame and are not counted as raw rows. A row with missing
        trailing fields is kept, with empty strings in those fields; the cleaner then
        quarantines it as a missing value.

        Args:
            path: The file to read.

        Returns:
            The file's rows as text, its path and its MD5 digest.

        Raises:
            DataLoadError: If the file cannot be opened, is empty, is not UTF-8 text or is
                not well-formed CSV. The message names the file.
            MissingColumnsError: If a required column is absent; when none is found and the
                header line holds ``;`` or a tab, the message says the file must be
                comma-separated.
        """
        try:
            content = path.read_bytes()
        except OSError as error:
            raise DataLoadError(f"Cannot read {path}: {error.strerror}") from error
        frame = _parse_csv(content, path)
        header = "".join(str(column) for column in frame.columns)
        other = any(separator in header for separator in OTHER_SEPARATORS)
        hint = SEPARATOR_HINT if other else ""
        checked = require_columns(frame, self._required_columns, str(path), hint)
        # Hash the very bytes that were parsed, so the digest always describes this data.
        md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        return LoadedData(frame=checked, source=path, md5=md5)


def _parse_csv(content: bytes, path: Path) -> pd.DataFrame:
    try:
        with warnings.catch_warnings():
            # A first data row with too many fields makes pandas drop the extras with only a
            # ParserWarning; treat that as the malformed input it is.
            warnings.simplefilter("error", pd.errors.ParserWarning)
            return pd.read_csv(
                io.BytesIO(content),
                dtype=str,
                keep_default_na=False,
                index_col=False,
                encoding=CSV_ENCODING,
            )
    except pd.errors.EmptyDataError as error:
        raise DataLoadError(f"{path} is empty: it has no header row") from error
    except UnicodeDecodeError as error:
        raise DataLoadError(f"{path} is not UTF-8 text: {error.reason}") from error
    except (pd.errors.ParserError, pd.errors.ParserWarning) as error:
        raise DataLoadError(f"{path} is not well-formed CSV: {error}") from error
