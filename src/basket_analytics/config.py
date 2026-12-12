"""Application configuration read from ``config.toml`` (EXT-6).

The file is located in this order: an explicit path, then the path in the
``BASKET_CONFIG`` environment variable, then ``config.toml`` in the current directory.
Relative paths inside the file are resolved against the directory that contains it, so a
temporary configuration can redirect every output into a temporary directory. Reading the file
and checking each key is the job of :mod:`basket_analytics.config_reader`.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from basket_analytics.algorithms.benchmark import (
    DEFAULT_CANDIDATE_COUNTS,
    DEFAULT_REPEATS,
    DEFAULT_SCALES,
    DEFAULT_SEED,
    DEFAULT_TOP_K,
)
from basket_analytics.algorithms.metrics import metric_names
from basket_analytics.algorithms.validation import MAX_REPETITIONS, MIN_REPETITIONS
from basket_analytics.config_reader import SectionReader, read_toml
from basket_analytics.ingestion.loader import REQUIRED_COLUMNS

CONFIG_ENV_VAR = "BASKET_CONFIG"
DEFAULT_CONFIG_FILE = Path("config.toml")

VALIDATION_SECTION = "validation"
DEFAULT_VALIDATION_SHUFFLES = 1000
"""Shuffles of the permutation null model when the configuration names none."""

DEFAULT_VALIDATION_SEED = 20261209
"""Seed of the shuffles when the configuration names none."""

DEFAULT_PAIR_THRESHOLD = 30
"""Shared baskets that make a pair "frequent" for the null model."""

BENCHMARK_SECTION = "benchmark"

MAX_TOP_N = 50
"""Largest ``analytics.default_top_n``, the most related items the Relationships page offers:
the setting starts the pages' number boxes, and Streamlit stops a page whose box starts above
its maximum."""

MAX_MIN_COUNT = 1_000_000
"""Largest ``min_pair_count``, ``network_min_weight`` and ``bfs_min_weight``: far above any
number of baskets, and well within what a dashboard number box can hold (2**53 - 1)."""

MAX_SQL_ROW_LIMIT = 1_000_000
"""Largest ``ui.sql_row_limit``; the SQLite driver cannot fetch more than 2**31 - 1 rows at once."""

MAX_PAGE_SIZE = 1_000
"""Largest ``ui.page_size``, the lines the Browse page shows at a time. SQLite takes it as the
``LIMIT`` of a query and fails for 2**63 or more; a table of 1,000 lines is already far more
than a page can usefully show."""

MAX_BENCHMARK_SCALE = 16
"""Largest multiple in ``benchmark.scales``, twice the largest default. Each scale is stored as a
temporary database with that many copies of the real baskets (about 38,000 lines each), so 16
holds about 610,000 lines, and the run takes longer with the sum of the scales."""

MAX_CANDIDATE_COUNT = 1_000_000
"""Largest number in ``benchmark.candidate_counts``, the largest default. The experiment holds
every candidate in memory and sorts a copy: at 1,000,000 the sort's copy alone took 104 MB
(``evidence/algorithms/benchmark_top_k.csv``), and memory grows in proportion."""

MAX_BENCHMARK_TOP_K = 100
"""Largest ``benchmark.top_k``: the smallest default number of candidates, so that the heap
keeps fewer results than it is given."""

MAX_BENCHMARK_REPEATS = 10
"""Largest ``benchmark.repeats``: each measurement is repeated this often, so the run takes
about this many times as long as one pass; 10 is more than three times the default."""


@dataclass(frozen=True)
class PathSettings:
    """File-system locations used by the application (all absolute)."""

    raw_csv: Path
    database: Path
    cleaned_csv: Path
    rejects_csv: Path
    export_dir: Path
    evidence_dir: Path
    log_file: Path


@dataclass(frozen=True)
class CleaningSettings:
    """Settings for loading and cleaning the source CSV."""

    required_columns: tuple[str, ...]
    date_format: str


@dataclass(frozen=True)
class AnalyticsSettings:
    """Default parameters for analytics and algorithms."""

    default_top_n: int
    default_metric: str
    min_pair_count: int
    network_min_weight: int
    bfs_min_weight: int


@dataclass(frozen=True)
class ValidationSettings:
    """Settings of the permutation null model.

    Attributes:
        shuffles: Number of shuffles R, from
            :data:`~basket_analytics.algorithms.validation.MIN_REPETITIONS` to
            :data:`~basket_analytics.algorithms.validation.MAX_REPETITIONS`.
        seed: Seed of the shuffles.
        pair_threshold: Pairs sharing at least this many baskets form the frequent family.
    """

    shuffles: int = DEFAULT_VALIDATION_SHUFFLES
    seed: int = DEFAULT_VALIDATION_SEED
    pair_threshold: int = DEFAULT_PAIR_THRESHOLD


@dataclass(frozen=True)
class BenchmarkSettings:
    """Settings of the timing experiments of the ``benchmark`` subcommand.

    The defaults are those of :mod:`basket_analytics.algorithms.benchmark`.

    Attributes:
        scales: Multiples of the real basket-size distribution to generate synthetic data at.
        candidate_counts: Numbers of candidates for the heap-versus-sort experiment.
        top_k: Number of results kept by the heap, the sort, the graph and the SQL query.
        repeats: Runs of each measurement; the best (or, for lookups, the median) is kept.
        seed: Seed of every random choice, so that a run can be repeated exactly.
    """

    scales: tuple[int, ...] = DEFAULT_SCALES
    candidate_counts: tuple[int, ...] = DEFAULT_CANDIDATE_COUNTS
    top_k: int = DEFAULT_TOP_K
    repeats: int = DEFAULT_REPEATS
    seed: int = DEFAULT_SEED


@dataclass(frozen=True)
class UiSettings:
    """Presentation-layer limits."""

    page_size: int
    sql_row_limit: int
    sql_timeout_secs: float


@dataclass(frozen=True)
class AppConfig:
    """Validated application configuration.

    Attributes:
        source: Absolute path of the configuration file that was read.
        paths: File-system locations.
        cleaning: Loading and cleaning settings.
        analytics: Analytics and algorithm defaults.
        ui: Presentation-layer limits.
        validation: Null-model settings; the ``[validation]`` section may be left out, which
            gives the defaults, but if it is present every key in it is required.
        benchmark: Timing-experiment settings; the ``[benchmark]`` section is optional in the
            same way as ``[validation]``.
    """

    source: Path
    paths: PathSettings
    cleaning: CleaningSettings
    analytics: AnalyticsSettings
    ui: UiSettings
    validation: ValidationSettings = ValidationSettings()
    benchmark: BenchmarkSettings = BenchmarkSettings()

    @classmethod
    def from_file(cls, path: Path) -> "AppConfig":
        """Read and validate a configuration file.

        Args:
            path: Location of the TOML file.

        Returns:
            The validated configuration.

        Raises:
            ConfigError: If the file cannot be read, is not valid TOML, or a setting is
                missing or has the wrong type. The message names the offending key.
        """
        source = path.resolve()
        document = read_toml(source)
        return cls(
            source=source,
            paths=_read_paths(SectionReader(document, "paths", source)),
            cleaning=_read_cleaning(SectionReader(document, "cleaning", source)),
            analytics=_read_analytics(SectionReader(document, "analytics", source)),
            ui=_read_ui(SectionReader(document, "ui", source)),
            validation=_read_validation(document, source),
            benchmark=_read_benchmark(document, source),
        )

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        """Locate the configuration file (see :func:`locate_config`) and read it."""
        return cls.from_file(locate_config(path))


def locate_config(explicit: Path | None = None) -> Path:
    """Return the configuration file to use.

    Args:
        explicit: A path given on the command line or by the caller; wins if present.

    Returns:
        ``explicit`` if given, otherwise the path in ``BASKET_CONFIG`` if that variable is set
        and non-empty, otherwise ``config.toml`` in the current directory.
    """
    if explicit is not None:
        return explicit
    from_environment = os.environ.get(CONFIG_ENV_VAR, "")
    if from_environment:
        return Path(from_environment)
    return DEFAULT_CONFIG_FILE


def _read_paths(reader: SectionReader) -> PathSettings:
    return PathSettings(
        raw_csv=reader.read_path("raw_csv"),
        database=reader.read_path("database"),
        cleaned_csv=reader.read_path("cleaned_csv"),
        rejects_csv=reader.read_path("rejects_csv"),
        export_dir=reader.read_path("export_dir"),
        evidence_dir=reader.read_path("evidence_dir"),
        log_file=reader.read_path("log_file"),
    )


def _read_cleaning(reader: SectionReader) -> CleaningSettings:
    return CleaningSettings(
        required_columns=reader.read_column_names("required_columns", REQUIRED_COLUMNS),
        date_format=reader.read_date_format("date_format"),
    )


def _read_analytics(reader: SectionReader) -> AnalyticsSettings:
    return AnalyticsSettings(
        default_top_n=reader.read_bounded_int("default_top_n", MAX_TOP_N),
        default_metric=reader.read_choice("default_metric", metric_names()),
        min_pair_count=reader.read_bounded_int("min_pair_count", MAX_MIN_COUNT),
        network_min_weight=reader.read_bounded_int("network_min_weight", MAX_MIN_COUNT),
        bfs_min_weight=reader.read_bounded_int("bfs_min_weight", MAX_MIN_COUNT),
    )


def _read_ui(reader: SectionReader) -> UiSettings:
    return UiSettings(
        page_size=reader.read_bounded_int("page_size", MAX_PAGE_SIZE),
        sql_row_limit=reader.read_bounded_int("sql_row_limit", MAX_SQL_ROW_LIMIT),
        sql_timeout_secs=reader.read_positive_number("sql_timeout_secs"),
    )


def _read_validation(document: Mapping[str, object], source: Path) -> ValidationSettings:
    if VALIDATION_SECTION not in document:
        return ValidationSettings()
    reader = SectionReader(document, VALIDATION_SECTION, source)
    return ValidationSettings(
        shuffles=reader.read_bounded_int("shuffles", MAX_REPETITIONS, MIN_REPETITIONS),
        seed=reader.read_non_negative_int("seed"),
        pair_threshold=reader.read_positive_int("pair_threshold"),
    )


def _read_benchmark(document: Mapping[str, object], source: Path) -> BenchmarkSettings:
    if BENCHMARK_SECTION not in document:
        return BenchmarkSettings()
    reader = SectionReader(document, BENCHMARK_SECTION, source)
    return BenchmarkSettings(
        scales=reader.read_bounded_int_list("scales", MAX_BENCHMARK_SCALE),
        candidate_counts=reader.read_bounded_int_list("candidate_counts", MAX_CANDIDATE_COUNT),
        top_k=reader.read_bounded_int("top_k", MAX_BENCHMARK_TOP_K),
        repeats=reader.read_bounded_int("repeats", MAX_BENCHMARK_REPEATS),
        seed=reader.read_non_negative_int("seed"),
    )
