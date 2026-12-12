"""Writing tables to files: CSV, Excel and the AI-ready data set.

:class:`ReportExporter` is the abstract base of the two formats, :class:`CsvExporter` (EXT-1)
and :class:`ExcelExporter` (EXT-2); it only knows ``export(tables, destination)``. The
Analytics page writes its statistics through both by that one call; the other callers need
only one format and create it directly. Missing parent directories are created, and every
file-system failure is reported as :class:`~basket_analytics.exceptions.ExportError` naming the
path, so the dashboard can show a readable message instead of crashing (NFR-3). Each file is
written beside its destination under a temporary name and moved into place only once it is
complete, so a failed export leaves the previous file as it was and no partial file behind.

:func:`export_ai_ready` writes the two AI-ready CSV files (FR-4.12). Both tables already
come from
:class:`~basket_analytics.analytics.basket_analytics.BasketAnalytics`; nothing here queries
the data.
"""

import contextlib
import io
import re
import secrets
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

import pandas as pd
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.worksheet.worksheet import Worksheet

from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.exceptions import ExportError, InvalidInputError

Tables = Mapping[str, pd.DataFrame]
"""Tables to export, by name, in the order they should appear."""

CSV_SUFFIX = ".csv"
TEXT_ENCODING = "utf-8"

EXCEL_SHEET_NAME_LIMIT = 31
"""Longest sheet name Excel accepts."""

EXCEL_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")
"""Characters Excel does not allow in a sheet name."""

EXCEL_RESERVED_NAMES = frozenset({"history"})
"""Sheet names Excel reserves for itself (compared without case)."""

DEFAULT_SHEET_NAME = "Sheet"
"""Used when a table's name has nothing left after sanitising."""

FORMULA_STARTS = ("=", "+", "-", "@")
"""Characters with which a spreadsheet program may take typed text for a formula."""

TEXT_CELL = "s"
"""openpyxl's data type of a cell that holds text."""

FIRST_DATA_ROW = 2
"""Row of a worksheet that holds a table's first row; row 1 holds the column headings."""

PARTIAL_SUFFIX = ".partial"
"""End of the temporary name a file is written under before it replaces its destination."""

FILE_STEM_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")
"""Runs of characters that are replaced in CSV file names, so a table name is never a path."""

DEFAULT_FILE_STEM = "table"

MEMBER_FEATURES = "member_features"
BASKET_TRANSACTIONS = "basket_transactions"
AI_READY_FILES = (MEMBER_FEATURES + CSV_SUFFIX, BASKET_TRANSACTIONS + CSV_SUFFIX)
"""File names of the AI-ready data set, in the order they are written."""


class ReportExporter(ABC):
    """Writes named tables to a destination in one file format."""

    @abstractmethod
    def export(self, tables: Tables, destination: Path) -> list[Path]:
        """Write ``tables`` to ``destination``, creating missing parent directories.

        Args:
            tables: At least one table, by name.
            destination: Where to write; what it names depends on the format.

        Returns:
            The files written, in table order.

        Raises:
            InvalidInputError: If there is no table, or the names cannot be told apart.
            ExportError: If a directory or a file cannot be written.
        """


class CsvExporter(ReportExporter):
    """Comma-separated values in UTF-8, one file per table, without the row index (EXT-1)."""

    def export(self, tables: Tables, destination: Path) -> list[Path]:
        """Write one table to the file ``destination``, or several into that directory.

        With several tables, ``destination`` is a directory and each table goes to
        ``<name>.csv``, the name reduced to letters, digits, ``_`` and ``-``.

        Raises:
            InvalidInputError: If there is no table, or two names give the same file name.
            ExportError: If a directory or a file cannot be written.
        """
        _require_tables(tables)
        if len(tables) == 1:
            [frame] = tables.values()
            return [_write_csv(frame, destination)]
        paths = {name: destination / (csv_file_stem(name) + CSV_SUFFIX) for name in tables}
        _require_distinct(list(paths.values()), destination)
        return [_write_csv(tables[name], path) for name, path in paths.items()]


class ExcelExporter(ReportExporter):
    """An ``.xlsx`` workbook with one worksheet per table (EXT-2)."""

    def export(self, tables: Tables, destination: Path) -> list[Path]:
        """Write every table to its own worksheet of the workbook ``destination``.

        Sheet names follow Excel's rules (see :func:`excel_sheet_names`). Every text cell is
        stored as text, so the workbook never holds a formula: openpyxl would store an item
        name beginning with ``=`` as one. Text beginning with a character in
        :data:`FORMULA_STARTS` also gets Excel's quote prefix, so that editing the cell keeps
        it text.

        The workbook is built in memory: ``pd.ExcelWriter`` saves its file even when writing
        a sheet failed, and fails itself if no sheet was written yet.

        Raises:
            InvalidInputError: If there is no table.
            ExportError: If the directory or the workbook cannot be written, or a heading or a
                cell holds a control character, which an Excel sheet cannot store; the message
                names the place rather than repeating the character.
        """
        _require_tables(tables)
        sheets = excel_sheet_names(tables)
        _refuse_control_characters(destination, sheets, tables)
        try:
            content = _workbook(sheets, tables)
            _write_then_replace(destination, lambda partial: partial.write_bytes(content))
        except OSError as error:
            raise _export_error(destination, error) from error
        return [destination]


def excel_sheet_names(names: Iterable[str]) -> list[str]:
    """Turn table names into distinct sheet names that Excel accepts, in the same order.

    Forbidden characters become ``_``, leading and trailing apostrophes and spaces are removed,
    a reserved name gets a trailing ``_``, the result is cut to 31 characters, and a name that
    repeats an earlier one (ignoring case, as Excel does) gets `` (2)``, `` (3)`` and so on.
    """
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        base = excel_sheet_name(name)
        candidate, copy = base, 1
        while candidate.lower() in used:
            copy += 1
            suffix = f" ({copy})"
            candidate = base[: EXCEL_SHEET_NAME_LIMIT - len(suffix)] + suffix
        used.add(candidate.lower())
        result.append(candidate)
    return result


def excel_sheet_name(name: str) -> str:
    """One table name made into a valid sheet name (without the uniqueness rule)."""
    cleaned = EXCEL_FORBIDDEN.sub("_", name).strip("' ") or DEFAULT_SHEET_NAME
    if cleaned.lower() in EXCEL_RESERVED_NAMES:
        cleaned += "_"
    return cleaned[:EXCEL_SHEET_NAME_LIMIT]


def csv_file_stem(name: str) -> str:
    """A table name reduced to a safe file name without suffix."""
    return FILE_STEM_UNSAFE.sub("_", name).strip("_") or DEFAULT_FILE_STEM


def ai_ready_tables(analytics: BasketAnalytics) -> dict[str, pd.DataFrame]:
    """The two AI-ready tables, by name, in :data:`AI_READY_FILES` order.

    ``member_features``: one row per member (Q12). ``basket_transactions``: one row per basket,
    its items joined with ``;`` in alphabetical order.
    """
    return {
        MEMBER_FEATURES: analytics.member_features(),
        BASKET_TRANSACTIONS: analytics.basket_transactions(),
    }


def export_ai_ready(analytics: BasketAnalytics, directory: Path) -> list[Path]:
    """Write ``member_features.csv`` and ``basket_transactions.csv`` into ``directory``.

    Returns:
        The two files, in :data:`AI_READY_FILES` order.

    Raises:
        ExportError: If the directory or a file cannot be written.
    """
    return CsvExporter().export(ai_ready_tables(analytics), directory)


def _require_tables(tables: Tables) -> None:
    if not tables:
        raise InvalidInputError("There is nothing to export: no table was given.")


def _require_distinct(paths: list[Path], destination: Path) -> None:
    seen: set[Path] = set()
    for path in paths:
        if path in seen:
            raise InvalidInputError(
                f"Two tables would be written to the same file {path.name} in {destination}; "
                "give them names that differ in letters or digits."
            )
        seen.add(path)


def _write_csv(frame: pd.DataFrame, path: Path) -> Path:
    try:
        _write_then_replace(
            path, lambda partial: frame.to_csv(partial, index=False, encoding=TEXT_ENCODING)
        )
    except OSError as error:
        raise _export_error(path, error) from error
    return path


def _write_then_replace(destination: Path, write: Callable[[Path], object]) -> None:
    """Write a file with ``write`` under a temporary name beside ``destination``, then rename it.

    Renaming within one directory replaces the destination in one step, so it holds either
    the previous file or the complete new one. If anything fails, the temporary file is
    removed and the error raised again.
    """
    _make_parent(destination)
    partial = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}{PARTIAL_SUFFIX}")
    try:
        write(partial)
        partial.replace(destination)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        raise


def _workbook(sheets: list[str], tables: Tables) -> bytes:
    """The ``.xlsx`` file of ``tables``, one sheet each, with text kept as text."""
    buffer = io.BytesIO()
    writer = pd.ExcelWriter(buffer, engine="openpyxl")
    for sheet, frame in zip(sheets, tables.values(), strict=True):
        frame.to_excel(writer, sheet_name=sheet, index=False)
        _keep_text_as_text(writer.sheets[sheet])
    writer.close()
    return buffer.getvalue()


def _refuse_control_characters(destination: Path, sheets: list[str], tables: Tables) -> None:
    """Refuse text that an Excel sheet cannot store, before anything is written.

    openpyxl would refuse it cell by cell with a message that repeats the text, control
    character included; this message says where it is and which character it is instead.
    """
    for place, text in _texts(sheets, tables):
        found = ILLEGAL_CHARACTERS_RE.search(text)
        if found is not None:
            raise ExportError(
                f"Cannot write {destination}: {place} holds a control character "
                f"(U+{ord(found.group()):04X}), which an Excel sheet cannot store."
            )


def _texts(sheets: list[str], tables: Tables) -> Iterator[tuple[str, str]]:
    """Every heading and text cell of the workbook, with where it is."""
    for sheet, frame in zip(sheets, tables.values(), strict=True):
        for position, column in enumerate(frame.columns):
            where = f"column {str(column)!r} on sheet {sheet!r}"
            yield f"the heading of {where}", str(column)
            values = frame.iloc[:, position].tolist()
            for row, value in enumerate(values, start=FIRST_DATA_ROW):
                if isinstance(value, str):
                    yield f"row {row} of {where}", value


def prepare_directory(directory: Path) -> Path:
    """Create ``directory`` if needed and check that a file can be written in it.

    A command that computes for minutes calls this before it starts, so a destination it
    cannot write fails at once instead of after all the work. A temporary file is created and
    removed again; nothing is left behind.

    Returns:
        ``directory``.

    Raises:
        ExportError: If the directory cannot be created or written.
    """
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory):
            pass
    except OSError as error:
        raise _export_error(directory, error) from error
    return directory


def _keep_text_as_text(sheet: Worksheet) -> None:
    """Store every cell that pandas wrote from text as text, with a quote prefix if needed."""
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_STARTS):
                cell.data_type = TEXT_CELL
                cell.quotePrefix = True


def _make_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _export_error(path: Path, error: OSError) -> ExportError:
    reason = error.strerror or str(error)
    return ExportError(f"Cannot write {path}: {reason}")
