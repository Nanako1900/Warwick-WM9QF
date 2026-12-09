"""Writing tables to files: CSV, Excel and the AI-ready data set (docs/02 §3, §4).

:class:`ReportExporter` is the abstract base the presentation layer works with; it only knows
``export(tables, destination)``. :class:`CsvExporter` (EXT-1) and :class:`ExcelExporter`
(EXT-2) are the two formats. Missing parent directories are created, and every file-system
failure is reported as :class:`~basket_analytics.exceptions.ExportError` naming the path, so
the dashboard can show a readable message instead of crashing (NFR-3).

:func:`export_ai_ready` writes the two AI-ready CSV files of docs/03 §8 (FR-4.12). Both
tables already come from
:class:`~basket_analytics.analytics.basket_analytics.BasketAnalytics`; nothing here queries
the data.
"""

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from pathlib import Path

import pandas as pd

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

FILE_STEM_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")
"""Runs of characters that are replaced in CSV file names, so a table name is never a path."""

DEFAULT_FILE_STEM = "table"

MEMBER_FEATURES = "member_features"
BASKET_TRANSACTIONS = "basket_transactions"
AI_READY_FILES = (MEMBER_FEATURES + CSV_SUFFIX, BASKET_TRANSACTIONS + CSV_SUFFIX)
"""File names of the AI-ready data set, in the order they are written (docs/03 §8)."""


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

        Sheet names follow Excel's rules (see :func:`excel_sheet_names`).

        Raises:
            InvalidInputError: If there is no table.
            ExportError: If the directory or the workbook cannot be written.
        """
        _require_tables(tables)
        sheets = excel_sheet_names(tables)
        try:
            _make_parent(destination)
            with pd.ExcelWriter(destination, engine="openpyxl") as writer:
                for sheet, frame in zip(sheets, tables.values(), strict=True):
                    frame.to_excel(writer, sheet_name=sheet, index=False)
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
    """The two AI-ready tables of docs/03 §8, by name, in :data:`AI_READY_FILES` order.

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
        _make_parent(path)
        frame.to_csv(path, index=False, encoding=TEXT_ENCODING)
    except OSError as error:
        raise _export_error(path, error) from error
    return path


def _make_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _export_error(path: Path, error: OSError) -> ExportError:
    reason = error.strerror or str(error)
    return ExportError(f"Cannot write {path}: {reason}")
