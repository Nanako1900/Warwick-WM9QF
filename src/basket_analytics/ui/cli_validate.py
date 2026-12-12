"""The ``validate`` subcommand: the permutation null model (FR-4.13, FR-4.15, FR-6.11).

Runs :meth:`AlgorithmService.validate_associations` at basket level, or at member level with
``--scope member``, with the ``[validation]`` settings of the configuration (number of
shuffles, seed, frequent-pair threshold), saves the result with :class:`ValidationStore` so the
dashboard and ``charts`` can use it without recomputing it, and prints the global indicators,
how many frequent pairs get each verdict and the strongest frequent pair with its z-score,
family-wise adjusted p-value and verdict. With 1,000 shuffles this takes some tens of seconds
on the full dataset at basket level, and longer at member level.

Files under ``<evidence_dir>/algorithms/``, at basket level:

- ``validation_basket.json``: the saved result (written by the store);
- ``validation_summary.csv``: each indicator, real against the shuffles;
- ``validation_summary.md``: the same with the settings, the family-wise critical values,
  the verdict counts and the strongest pair, ready for the report;
- ``ch7_observed_vs_shuffled.png``: CH-7 for this result.

At member level the same four files carry the scope in their names
(``validation_member.json``, ``validation_summary_member.csv`` and so on), so neither scope
overwrites the other; the basket-level names stay as they were, because the report refers to
them. ``charts`` draws CH-7 from the basket-level result only.
"""

import argparse
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from basket_analytics.algorithms.familywise import (
    BORDERLINE_P_VALUE,
    CLEAR_P_VALUE,
    NOMINAL_Z,
    AdjustedPVerdict,
)
from basket_analytics.algorithms.validation_results import PairDeviation, ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.analytics.validation_store import StoredValidation, ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import ExportError
from basket_analytics.export.exporters import CsvExporter, prepare_directory
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import frames, wording
from basket_analytics.ui.cli_common import (
    EXIT_SUCCESS,
    LEFT,
    RIGHT,
    aligned,
    display_path,
    run_recorded,
)
from basket_analytics.visualisation.charts import CHART_FILES, VisualisationService
from basket_analytics.visualisation.null_model import format_value

VALIDATE = "validate"
SUMMARY_CSV = "validation_summary.csv"
SUMMARY_MARKDOWN = "validation_summary.md"
CH7 = "CH-7"
FILE_ENCODING = "utf-8"
P_VALUE_DIGITS = wording.P_VALUE_DIGITS
INDICATOR_ALIGNMENT = LEFT + RIGHT * 5 + LEFT
NUMBER_DECIMALS = 3
SCOPE_OPTION = "--scope"
VERDICT_LABELS = {
    AdjustedPVerdict.BEYOND_CHANCE: f"beyond chance (adjusted p below {CLEAR_P_VALUE:g})",
    AdjustedPVerdict.BORDERLINE: (
        f"borderline (adjusted p from {CLEAR_P_VALUE:g} to below {BORDERLINE_P_VALUE:g})"
    ),
    AdjustedPVerdict.WITHIN_CHANCE: f"within chance (adjusted p {BORDERLINE_P_VALUE:g} or more)",
}
"""How the summary names each verdict: the three wordings of the recommendation table."""


@dataclass(frozen=True)
class ValidationRun:
    """The saved result and every file ``validate`` wrote."""

    stored: StoredValidation
    files: tuple[Path, ...]


def add_validate_options(parser: argparse.ArgumentParser) -> None:
    """The options of ``validate``: the scope at which items count as bought together."""
    parser.add_argument(
        SCOPE_OPTION,
        choices=[scope.value for scope in Scope],
        default=Scope.BASKET.value,
        help="basket: one member on one day (default); member: everything a member bought",
    )


def run_validate_command(config: AppConfig, stdout: TextIO, options: argparse.Namespace) -> int:
    """Run ``validate`` with its parsed options."""
    return run_validate(config, stdout, Scope(options.scope))


def run_validate(config: AppConfig, stdout: TextIO, scope: Scope = Scope.BASKET) -> int:
    """Run the null model with the configured settings, save it and print the findings."""
    repository = BasketRepository(DatabaseManager(config.paths.database))
    settings = config.validation
    params = {
        "database": config.paths.database.name,
        "scope": scope.value,
        "shuffles": settings.shuffles,
        "seed": settings.seed,
        "pair_threshold": settings.pair_threshold,
    }
    run = run_recorded(
        config,
        VALIDATE,
        params,
        lambda: validate_and_save(repository, config, scope),
        lambda done: wording.validation_finding(done.stored.result, done.stored.scope),
    )
    stdout.write(format_validation_report(run))
    return EXIT_SUCCESS


def validate_and_save(
    repository: BasketRepository, config: AppConfig, scope: Scope = Scope.BASKET
) -> ValidationRun:
    """Run the null model at ``scope``, then write the result, the summaries and CH-7.

    The evidence directory is checked first, so a destination that cannot be written fails
    before the shuffles rather than after them.

    Raises:
        StorageError: If no data have been imported yet or the database cannot be read.
        InvalidInputError: If a ``[validation]`` setting is out of range.
        ExportError: If a file cannot be written.
    """
    settings = config.validation
    store = ValidationStore(config.paths.evidence_dir)
    version = repository.data_version()  # fails first if no data have been imported
    directory = prepare_directory(store.path(scope).parent)
    algorithms = AlgorithmService(repository)
    result = algorithms.validate_associations(
        settings.shuffles, settings.seed, scope, settings.pair_threshold
    )
    stored = StoredValidation(result, scope, version)
    saved = store.save(stored)
    [summary_csv] = CsvExporter().export(
        {"indicators": frames.indicator_frame(result)}, directory / scoped(SUMMARY_CSV, scope)
    )
    markdown = _write_text(directory / scoped(SUMMARY_MARKDOWN, scope), render_markdown(stored))
    charts = VisualisationService(BasketAnalytics(repository), algorithms, config.analytics)
    chart = charts.save(
        charts.observed_vs_shuffled(result, scope), directory / scoped(CHART_FILES[CH7], scope)
    )
    return ValidationRun(stored, (saved, summary_csv, markdown, chart))


def scoped(name: str, scope: Scope) -> str:
    """The file name for ``scope``: unchanged for baskets, ``<stem>_member<suffix>`` otherwise."""
    if scope is Scope.BASKET:
        return name
    path = Path(name)
    return f"{path.stem}_{scope.value}{path.suffix}"


def format_validation_report(run: ValidationRun) -> str:
    """Render the settings, the indicators, the strongest pair and the files as plain text."""
    result = run.stored.result
    sections = [
        [_settings_line(run.stored)],
        ["Real data against the shuffles", *_indicator_lines(result)],
        [_family_title(run.stored.scope), *aligned(_family_rows(result), LEFT + RIGHT)],
        ["Strongest frequent pair", *aligned(_strongest_rows(run.stored), LEFT + LEFT)],
        [wording.validation_finding(result, run.stored.scope)],
        [f"Wrote {len(run.files)} files:", *aligned([(display_path(p),) for p in run.files], LEFT)],
    ]
    return "\n\n".join("\n".join(lines) for lines in sections) + "\n"


def render_markdown(stored: StoredValidation) -> str:
    """The summary as a Markdown document for the report's appendix."""
    result = stored.result
    header, *rows = _indicator_cells(result)
    rule = "|" + "|".join("---" if align == LEFT else "---:" for align in INDICATOR_ALIGNMENT) + "|"
    table = [_markdown_row(header), rule, *(_markdown_row(row) for row in rows)]
    sections = [
        "# Association validation",
        f"Generated by `basket-analytics {VALIDATE}`. {_settings_line(stored)}",
        "## Real data against the shuffles\n\n" + "\n".join(table),
        f"## {_family_title(stored.scope)}\n\n" + _markdown_list(_family_rows(result)),
        "## Strongest frequent pair\n\n" + _markdown_list(_strongest_rows(stored)),
        wording.validation_finding(result, stored.scope),
    ]
    return "\n\n".join(sections) + "\n"


def _settings_line(stored: StoredValidation) -> str:
    result = stored.result
    return (
        f"Permutation null model at {stored.scope.value} level: {result.repetitions:,} "
        f"shuffles, seed {result.seed}; frequent pairs share at least "
        f"{result.min_pair_count:,} {stored.scope.unit}. "
        f"Computed {stored.computed_at:%Y-%m-%d %H:%M} UTC."
    )


def _indicator_lines(result: ValidationResult) -> list[str]:
    header, *rows = _indicator_cells(result)
    return aligned([header, *rows], INDICATOR_ALIGNMENT)


def _indicator_cells(result: ValidationResult) -> list[tuple[str, ...]]:
    """The header and one row of text per indicator, real against the shuffles."""
    frame = frames.indicator_frame(result)
    header = tuple(str(column) for column in frame.columns)
    rows = [
        tuple(_cell(value) for value in row) for row in frame.itertuples(index=False, name=None)
    ]
    return [header, *rows]


def _family_title(scope: Scope) -> str:
    return f"Frequent-pair family (pairs in at least the threshold number of {scope.unit})"


def _family_rows(result: ValidationResult) -> list[tuple[str, str]]:
    """Critical values of the frequent-pair family and how many of its pairs get each verdict.

    The verdicts are those of the recommendation table: the pair's adjusted p-value for being
    bought together more often than chance. The count of pairs with a large ``|z|`` is given
    too, labelled as taking no account of the many pairs compared.
    """
    family = result.frequent_pairs
    verdicts = result.verdict_counts()
    nominal = sum(
        not deviation.within_chance
        for deviation in result.pair_deviations
        if deviation.frequent_adjusted_p is not None
    )
    return [
        ("critical value, upper", _number(family.upper)),
        ("critical value, lower", _number(family.lower)),
        ("pairs tested", f"{sum(verdicts.values()):,}"),
        *((VERDICT_LABELS[verdict], f"{count:,}") for verdict, count in verdicts.items()),
        (f"|z| of {NOMINAL_Z:g} or more, before allowing for multiple comparisons", f"{nominal:,}"),
    ]


def _strongest_rows(stored: StoredValidation) -> list[tuple[str, str]]:
    strongest = stored.result.strongest_pair()
    if strongest is None or strongest.frequent_adjusted_p is None:
        return [("pair", "none: no pair reaches the threshold")]
    return _pair_rows(strongest, strongest.frequent_adjusted_p.positive, stored.scope)


def _pair_rows(pair: PairDeviation, p_value: float, scope: Scope) -> list[tuple[str, str]]:
    return [
        ("pair", f"{pair.first} and {pair.second}"),
        (
            f"{scope.unit} together",
            f"{pair.observed:,} (shuffled mean {pair.shuffled_mean:.1f})",
        ),
        ("z-score", f"{pair.z_score:.{wording.Z_DECIMALS}f}"),
        ("family-wise adjusted p", f"{p_value:.{P_VALUE_DIGITS}g}"),
        ("verdict", AdjustedPVerdict.of(p_value).value),
    ]


def _cell(value: object) -> str:
    """Yes or no for a flag, a number as :func:`_number` writes it, anything else as text."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return _number(float(value))
    return str(value)


def _number(value: float) -> str:
    """Thousands separators; whole numbers without decimals; infinity as a symbol."""
    if not math.isfinite(value):
        return format_value(value)
    decimals = 0 if value.is_integer() else NUMBER_DECIMALS
    return f"{value:,.{decimals}f}"


def _markdown_list(rows: Sequence[tuple[str, str]]) -> str:
    return "\n".join(f"- {label}: {value}" for label, value in rows)


def _markdown_row(cells: Sequence[object]) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def _write_text(path: Path, text: str) -> Path:
    try:
        path.write_text(text, encoding=FILE_ENCODING)
    except OSError as error:
        raise ExportError(f"Cannot write {display_path(path)}: {error.strerror}") from error
    return path
