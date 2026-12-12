"""The ingestion pipeline: load, clean, write the cleaning outputs and store.

This is a service: it owns no SQL and no user interface. Its collaborators are passed to the
constructor, so tests can point it at temporary files and databases. Each run is timed
(NFR-2), with a clock that tests can replace.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType

import pandas as pd

from basket_analytics.config import AppConfig
from basket_analytics.exceptions import ExportError
from basket_analytics.ingestion.cleaner import DataCleaner
from basket_analytics.ingestion.loader import DataLoader, LoadedData
from basket_analytics.models import CleaningReport, ImportRun, ImportRunInfo
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

CSV_ENCODING = "utf-8"
CSV_LINE_TERMINATOR = "\n"

Clock = Callable[[], float]
"""A monotonic clock in seconds, such as :func:`time.perf_counter`."""


@dataclass(frozen=True)
class IngestionResult:
    """What one run of the pipeline did.

    Attributes:
        report: The cleaning report.
        import_run: The ``import_runs`` record written for this run.
        table_counts: Row counts of the database tables after the import (read-only).
        database: The database file that was written.
        cleaned_csv: Where the cleaned lines were written.
        rejects_csv: Where the quarantined rows were written.
        elapsed_seconds: Time from the start of loading to the end of the database import,
            writing both CSV outputs included (NFR-2). It is not stored in ``import_runs``:
            that record is written inside the import being timed.
    """

    report: CleaningReport
    import_run: ImportRun
    table_counts: Mapping[str, int]
    database: Path
    cleaned_csv: Path
    rejects_csv: Path
    elapsed_seconds: float


class IngestionPipeline:
    """Loads, cleans and stores the dataset, writing the cleaning outputs on the way."""

    def __init__(
        self,
        loader: DataLoader,
        cleaner: DataCleaner,
        database: DatabaseManager,
        repository: BasketRepository,
        cleaned_csv: Path,
        rejects_csv: Path,
    ) -> None:
        """Create a pipeline from its collaborators.

        Args:
            loader: Reads the source CSV.
            cleaner: Cleans the raw rows.
            database: Database whose schema is created if absent before importing.
            repository: Stores the cleaned lines (must use ``database``).
            cleaned_csv: Destination of ``cleaned_basket_lines.csv``.
            rejects_csv: Destination of ``rejected_rows.csv``.
        """
        self._loader = loader
        self._cleaner = cleaner
        self._database = database
        self._repository = repository
        self._cleaned_csv = cleaned_csv
        self._rejects_csv = rejects_csv

    @classmethod
    def from_config(cls, config: AppConfig) -> "IngestionPipeline":
        """Build a pipeline wired to the paths and settings in ``config``."""
        database = DatabaseManager(config.paths.database)
        return cls(
            loader=DataLoader(config.cleaning.required_columns),
            cleaner=DataCleaner(config.cleaning.date_format),
            database=database,
            repository=BasketRepository(database),
            cleaned_csv=config.paths.cleaned_csv,
            rejects_csv=config.paths.rejects_csv,
        )

    def run(self, source: Path, clock: Clock = time.perf_counter) -> IngestionResult:
        """Load ``source``, clean it, write both CSV outputs and replace the database contents.

        Nothing is written if the source cannot be loaded. The database import is atomic:
        if it fails, the database keeps its previous contents (the CSV outputs, written just
        before, already describe the new data). It creates the database and its schema if
        needed, and upgrades a database made by an earlier version of the program in the same
        transaction (:meth:`~basket_analytics.storage.writer.BasketWriter.replace_all`).

        Args:
            source: The CSV file to import.
            clock: Read once before loading and once after the import; the difference is
                :attr:`IngestionResult.elapsed_seconds`.

        Raises:
            DataLoadError: If the source cannot be read or lacks a required column.
            InvalidInputError: If more rows than one basket line may hold describe one line.
            ExportError: If an output file cannot be written.
            ConfigError: If the database connection cannot be configured.
            StorageError: If the database cannot be written, was made by a newer version of
                the program, or refuses the cleaned data (a fault of the program).
        """
        start = clock()
        loaded = self._loader.load(source)
        cleaning = self._cleaner.clean(loaded.frame)
        _write_csv(cleaning.cleaned, self._cleaned_csv)
        _write_csv(cleaning.rejected, self._rejects_csv)
        import_run = self._repository.replace_all(
            cleaning.cleaned, _run_info(loaded, cleaning.report)
        )
        elapsed = clock() - start
        return IngestionResult(
            report=cleaning.report,
            import_run=import_run,
            table_counts=MappingProxyType(self._repository.table_counts()),
            database=self._database.path,
            cleaned_csv=self._cleaned_csv,
            rejects_csv=self._rejects_csv,
            elapsed_seconds=elapsed,
        )


def _run_info(loaded: LoadedData, report: CleaningReport) -> ImportRunInfo:
    return ImportRunInfo(
        # The file name only: a full path would put the user's home directory in the database.
        source_file=loaded.source.name,
        source_md5=loaded.md5,
        imported_at=datetime.now(UTC),
        raw_rows=report.raw_rows,
        rejected_rows=report.rejected_rows,
        merged_duplicates=report.merged_duplicates,
        basket_lines=report.basket_lines,
    )


def _write_csv(frame: pd.DataFrame, destination: Path) -> None:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(
            destination, index=False, encoding=CSV_ENCODING, lineterminator=CSV_LINE_TERMINATOR
        )
    except OSError as error:
        raise ExportError(f"Cannot write {destination}: {error}") from error
