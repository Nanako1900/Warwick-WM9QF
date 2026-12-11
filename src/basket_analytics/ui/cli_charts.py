"""The ``charts`` subcommand: every chart as a PNG file under ``<evidence_dir>/charts/``.

The figures are the ones the dashboard shows, drawn by :class:`VisualisationService`
(FR-6.9, FR-6.10, FR-6.11), saved by :meth:`VisualisationService.save_all` under the
names of :data:`~basket_analytics.visualisation.charts.CHART_FILES`. CH-7 compares the real
data with the shuffles of the permutation null model: the result ``validate`` saved is used
if it describes the data as they are now. Otherwise CH-7 is not drawn, so a CH-7 file that is
already there (for example the one committed with the evidence) is not replaced by an empty
chart, and the output says why and what to run.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from basket_analytics.analytics.algorithm_service import AlgorithmService
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.analytics.validation_store import SavedState, ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui.cli_common import EXIT_SUCCESS, LEFT, aligned, display_path, run_recorded
from basket_analytics.visualisation.charts import VisualisationService

CHARTS = "charts"
CHART_DIR = "charts"
"""Subdirectory of the evidence directory for the chart files."""

_LEFT_ALONE = "Any CH-7 file already there was left unchanged."

VALIDATION_NOTES: Mapping[SavedState, str] = {
    SavedState.CURRENT: "CH-7 uses the saved validation result, which describes the current data.",
    SavedState.MISSING: (
        "CH-7 was not drawn: no validation result has been saved. Run `validate` first, then "
        f"`charts`. {_LEFT_ALONE}"
    ),
    SavedState.OTHER_DATABASE: (
        "CH-7 was not drawn: the saved validation result was computed on a different database "
        "(a result belongs to the database it was computed on), so there is none for this "
        f"one. Run `validate` first, then `charts`. {_LEFT_ALONE}"
    ),
    SavedState.STALE: (
        "CH-7 was not drawn: the data have changed since the saved validation result was "
        "computed, or it was saved by an older version of the program. Run `validate` again, "
        f"then `charts`. {_LEFT_ALONE}"
    ),
}


@dataclass(frozen=True)
class ChartRun:
    """What ``charts`` wrote, and the state of the validation result CH-7 needed."""

    files: Mapping[str, Path]
    validation: SavedState


def run_charts(config: AppConfig, stdout: TextIO) -> int:
    """Save CH-1 to CH-7 and print where they went."""
    repository = BasketRepository(DatabaseManager(config.paths.database))
    directory = config.paths.evidence_dir / CHART_DIR
    run = run_recorded(
        config,
        CHARTS,
        {"database": config.paths.database.name},
        lambda: save_charts(repository, config, directory),
        lambda done: f"{len(done.files)} charts, validation {done.validation.value}",
    )
    stdout.write(format_charts_summary(run, directory))
    return EXIT_SUCCESS


def save_charts(repository: BasketRepository, config: AppConfig, directory: Path) -> ChartRun:
    """Draw every chart from ``repository`` and save it into ``directory``.

    Raises:
        StorageError: If no data have been imported yet or the database cannot be read.
        DataLoadError: If the saved validation result cannot be read.
        ExportError: If a file cannot be written.
    """
    store = ValidationStore(config.paths.evidence_dir)
    version = repository.data_version()
    state = store.state(version)
    validation = store.load_current(version) if state is SavedState.CURRENT else None
    service = VisualisationService(
        BasketAnalytics(repository), AlgorithmService(repository), config.analytics
    )
    return ChartRun(service.save_all(directory, validation), state)


def format_charts_summary(run: ChartRun, directory: Path) -> str:
    """Render the chart files and the note on CH-7 as plain text."""
    rows = [(chart, display_path(path)) for chart, path in run.files.items()]
    lines = [
        f"Saved {len(run.files)} charts to {display_path(directory)}",
        *aligned(rows, LEFT * 2),
        "",
        VALIDATION_NOTES[run.validation],
    ]
    return "\n".join(lines) + "\n"
