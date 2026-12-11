"""Application configuration read from ``config.toml`` (EXT-6).

The file is located in this order (docs/02 §5.1): an explicit path, then the path in the
``BASKET_CONFIG`` environment variable, then ``config.toml`` in the current directory.
Relative paths inside the file are resolved against the directory that contains it, so a
temporary configuration can redirect every output into a temporary directory.
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from basket_analytics.algorithms.benchmark import (
    DEFAULT_CANDIDATE_COUNTS,
    DEFAULT_REPEATS,
    DEFAULT_SCALES,
    DEFAULT_SEED,
    DEFAULT_TOP_K,
)
from basket_analytics.exceptions import ConfigError

CONFIG_ENV_VAR = "BASKET_CONFIG"
DEFAULT_CONFIG_FILE = Path("config.toml")
RANKING_METRICS = ("count", "confidence", "lift")

VALIDATION_SECTION = "validation"
DEFAULT_VALIDATION_SHUFFLES = 1000
"""Shuffles of the permutation null model when the configuration names none."""

DEFAULT_VALIDATION_SEED = 20261209
"""Seed of the shuffles when the configuration names none."""

DEFAULT_PAIR_THRESHOLD = 30
"""Shared baskets that make a pair "frequent" for the null model (docs/04 §7.2)."""

BENCHMARK_SECTION = "benchmark"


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
    """Settings of the permutation null model (docs/04 §7).

    Attributes:
        shuffles: Number of shuffles R.
        seed: Seed of the shuffles.
        pair_threshold: Pairs sharing at least this many baskets form the frequent family.
    """

    shuffles: int = DEFAULT_VALIDATION_SHUFFLES
    seed: int = DEFAULT_VALIDATION_SEED
    pair_threshold: int = DEFAULT_PAIR_THRESHOLD


@dataclass(frozen=True)
class BenchmarkSettings:
    """Settings of the timing experiments of docs/04 §5 and docs/03 §9.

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


class _SectionReader:
    """Reads and type-checks the keys of one TOML table, naming the key in every error."""

    def __init__(self, document: Mapping[str, object], name: str, source: Path) -> None:
        table = document.get(name)
        if table is None:
            raise ConfigError(f"Missing required section '{name}' in {source}")
        if not isinstance(table, dict):
            raise ConfigError(f"Setting '{name}' in {source} must be a table")
        self._table = cast("dict[str, object]", table)
        self._name = name
        self._source = source

    def _value(self, key: str) -> object:
        if key not in self._table:
            raise ConfigError(f"Missing required key '{self._name}.{key}' in {self._source}")
        return self._table[key]

    def _invalid(self, key: str, expected: str) -> ConfigError:
        found = self._table[key]
        return ConfigError(
            f"Setting '{self._name}.{key}' in {self._source} must be {expected}, got {found!r}"
        )

    def read_string(self, key: str) -> str:
        """Return a non-empty string setting."""
        value = self._value(key)
        if not isinstance(value, str) or not value:
            raise self._invalid(key, "a non-empty string")
        return value

    def read_path(self, key: str) -> Path:
        """Return a path setting, resolved against the configuration file's directory."""
        return self._source.parent / self.read_string(key)

    def read_string_list(self, key: str) -> tuple[str, ...]:
        """Return a non-empty list of non-empty strings."""
        value = self._value(key)
        if not isinstance(value, list) or not value:
            raise self._invalid(key, "a non-empty list of strings")
        items = cast("list[object]", value)
        if not all(isinstance(item, str) and item for item in items):
            raise self._invalid(key, "a non-empty list of strings")
        return tuple(cast("list[str]", items))

    def read_positive_int(self, key: str) -> int:
        """Return a whole number greater than zero."""
        value = self._value(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise self._invalid(key, "a whole number greater than zero")
        return value

    def read_positive_int_list(self, key: str) -> tuple[int, ...]:
        """Return a non-empty list of whole numbers greater than zero."""
        value = self._value(key)
        expected = "a non-empty list of whole numbers greater than zero"
        if not isinstance(value, list) or not value:
            raise self._invalid(key, expected)
        items = cast("list[object]", value)
        if not all(
            isinstance(item, int) and not isinstance(item, bool) and item > 0 for item in items
        ):
            raise self._invalid(key, expected)
        return tuple(cast("list[int]", items))

    def read_non_negative_int(self, key: str) -> int:
        """Return a whole number of zero or more."""
        value = self._value(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise self._invalid(key, "a whole number of zero or more")
        return value

    def read_positive_number(self, key: str) -> float:
        """Return a number (whole or fractional) greater than zero."""
        value = self._value(key)
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            raise self._invalid(key, "a number greater than zero")
        return float(value)

    def read_choice(self, key: str, choices: tuple[str, ...]) -> str:
        """Return a string setting that must be one of ``choices``."""
        value = self.read_string(key)
        if value not in choices:
            raise self._invalid(key, "one of " + ", ".join(choices))
        return value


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
        document = _read_toml(source)
        return cls(
            source=source,
            paths=_read_paths(_SectionReader(document, "paths", source)),
            cleaning=_read_cleaning(_SectionReader(document, "cleaning", source)),
            analytics=_read_analytics(_SectionReader(document, "analytics", source)),
            ui=_read_ui(_SectionReader(document, "ui", source)),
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


def _read_toml(source: Path) -> dict[str, object]:
    try:
        with source.open("rb") as handle:
            return tomllib.load(handle)
    except OSError as error:
        raise ConfigError(f"Cannot read configuration file {source}: {error.strerror}") from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"Configuration file {source} is not valid TOML: {error}") from error


def _read_paths(reader: _SectionReader) -> PathSettings:
    return PathSettings(
        raw_csv=reader.read_path("raw_csv"),
        database=reader.read_path("database"),
        cleaned_csv=reader.read_path("cleaned_csv"),
        rejects_csv=reader.read_path("rejects_csv"),
        export_dir=reader.read_path("export_dir"),
        evidence_dir=reader.read_path("evidence_dir"),
        log_file=reader.read_path("log_file"),
    )


def _read_cleaning(reader: _SectionReader) -> CleaningSettings:
    return CleaningSettings(
        required_columns=reader.read_string_list("required_columns"),
        date_format=reader.read_string("date_format"),
    )


def _read_analytics(reader: _SectionReader) -> AnalyticsSettings:
    return AnalyticsSettings(
        default_top_n=reader.read_positive_int("default_top_n"),
        default_metric=reader.read_choice("default_metric", RANKING_METRICS),
        min_pair_count=reader.read_positive_int("min_pair_count"),
        network_min_weight=reader.read_positive_int("network_min_weight"),
        bfs_min_weight=reader.read_positive_int("bfs_min_weight"),
    )


def _read_ui(reader: _SectionReader) -> UiSettings:
    return UiSettings(
        page_size=reader.read_positive_int("page_size"),
        sql_row_limit=reader.read_positive_int("sql_row_limit"),
        sql_timeout_secs=reader.read_positive_number("sql_timeout_secs"),
    )


def _read_validation(document: Mapping[str, object], source: Path) -> ValidationSettings:
    if VALIDATION_SECTION not in document:
        return ValidationSettings()
    reader = _SectionReader(document, VALIDATION_SECTION, source)
    return ValidationSettings(
        shuffles=reader.read_positive_int("shuffles"),
        seed=reader.read_non_negative_int("seed"),
        pair_threshold=reader.read_positive_int("pair_threshold"),
    )


def _read_benchmark(document: Mapping[str, object], source: Path) -> BenchmarkSettings:
    if BENCHMARK_SECTION not in document:
        return BenchmarkSettings()
    reader = _SectionReader(document, BENCHMARK_SECTION, source)
    return BenchmarkSettings(
        scales=reader.read_positive_int_list("scales"),
        candidate_counts=reader.read_positive_int_list("candidate_counts"),
        top_k=reader.read_positive_int("top_k"),
        repeats=reader.read_positive_int("repeats"),
        seed=reader.read_non_negative_int("seed"),
    )
