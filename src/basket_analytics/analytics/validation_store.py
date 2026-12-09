"""Saved results of the permutation null model (docs/04 §7.4, FR-4.13).

The null model takes seconds on the real data, so the ``validate`` command runs it once and
saves the result here; the dashboard loads it to label recommendations without recomputing
it. Each file records the data version the result was computed for, so a result for data that
have changed since is recognised as stale (docs/04 §2.5), as are the seed, the number of
shuffles, the scope and when it was computed.

Format: one UTF-8 JSON file per scope, ``<evidence_dir>/algorithms/validation_<scope>.json``.
JSON has no infinity, but a z-score or a family-wise critical value can be infinite
(docs/04 §7.2a), so non-finite numbers are written as the strings ``"inf"``, ``"-inf"`` and
``"nan"``; the file stays strict JSON that any reader accepts. A file is written to a
temporary name first and then renamed, so a reader never sees half a file.
"""

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from basket_analytics.algorithms.familywise import FamilyThresholds, SignificanceState
from basket_analytics.algorithms.significance import HypergeometricComparison, PairTest
from basket_analytics.algorithms.validation_results import (
    GlobalIndicators,
    IndicatorComparison,
    PairDeviation,
    SignificantCounts,
    ValidationResult,
)
from basket_analytics.analytics.algorithm_service import Scope
from basket_analytics.exceptions import DataLoadError, ExportError
from basket_analytics.models import DataVersion

FORMAT_VERSION = 1
"""Version of the file layout; a file with another version is refused, not misread."""

SUBDIRECTORY = "algorithms"
"""Where in the evidence directory the files go (docs/02 §5.3, ``validate``)."""

FILE_NAME = "validation_{scope}.json"
TEMPORARY_SUFFIX = ".tmp"
TEXT_ENCODING = "utf-8"

_NON_FINITE = {"inf": math.inf, "-inf": -math.inf, "nan": math.nan}
"""How non-finite numbers are spelled in the file."""


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class StoredValidation:
    """A null-model result together with what it was computed on.

    Attributes:
        result: The result of the permutation null model.
        scope: Whether a basket was one shopping trip or one member's purchases.
        data_version: The data version read before the data the result describes.
        computed_at: When the result was computed (timezone-aware); defaults to now.
    """

    result: ValidationResult
    scope: Scope
    data_version: DataVersion
    computed_at: datetime = field(default_factory=_now)

    @property
    def seed(self) -> int:
        """Seed of the shuffles."""
        return self.result.seed

    @property
    def shuffles(self) -> int:
        """Number of shuffles."""
        return self.result.repetitions

    def is_current(self, version: DataVersion) -> bool:
        """Whether the result describes the data at ``version`` (same database, no change)."""
        return self.data_version == version


class ValidationStore:
    """Saves and loads null-model results as JSON files in the evidence directory."""

    def __init__(self, evidence_dir: Path) -> None:
        """Create a store; nothing is read or written until asked.

        Args:
            evidence_dir: The evidence directory from the configuration.
        """
        self._directory = evidence_dir / SUBDIRECTORY

    def path(self, scope: Scope = Scope.BASKET) -> Path:
        """The file that holds the result for ``scope``."""
        return self._directory / FILE_NAME.format(scope=scope.value)

    def save(self, validation: StoredValidation) -> Path:
        """Write ``validation``, replacing any earlier result for its scope.

        Returns:
            The file written.

        Raises:
            ExportError: If the directory or the file cannot be written.
        """
        path = self.path(validation.scope)
        text = json.dumps(_document(validation), allow_nan=False, separators=(",", ":"))
        temporary = path.with_name(path.name + TEMPORARY_SUFFIX)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(text, encoding=TEXT_ENCODING)
            temporary.replace(path)
        except OSError as error:
            reason = error.strerror or str(error)
            raise ExportError(f"Cannot save the validation result to {path}: {reason}") from error
        return path

    def load(self, scope: Scope = Scope.BASKET) -> StoredValidation | None:
        """Read the saved result for ``scope``, current or not.

        Returns:
            The saved result, or ``None`` if none has been saved.

        Raises:
            DataLoadError: If the file cannot be read or is not a saved result of this format.
        """
        path = self.path(scope)
        if not path.exists():
            return None
        try:
            document = json.loads(path.read_text(encoding=TEXT_ENCODING))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DataLoadError(f"Cannot read the validation result {path}: {error}") from error
        return _stored(_Record(document, path, "file"), scope)

    def load_current(
        self, version: DataVersion, scope: Scope = Scope.BASKET
    ) -> ValidationResult | None:
        """The saved result for ``scope`` if it describes the data at ``version``, else ``None``.

        Raises:
            DataLoadError: If the file cannot be read or is not a saved result of this format.
        """
        stored = self.load(scope)
        if stored is None or not stored.is_current(version):
            return None
        return stored.result


def _document(validation: StoredValidation) -> dict[str, object]:
    return {
        "format": FORMAT_VERSION,
        "scope": validation.scope.value,
        "computed_at": validation.computed_at.isoformat(),
        "data_version": asdict(validation.data_version),
        "seed": validation.seed,
        "shuffles": validation.shuffles,
        "result": _json_safe(asdict(validation.result)),
    }


def _json_safe(value: object) -> object:
    """Copy ``value`` with tuples as lists and non-finite floats as strings."""
    if isinstance(value, float) and not math.isfinite(value):
        return "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")
    if isinstance(value, dict):
        items = cast("dict[str, object]", value).items()
        return {key: _json_safe(item) for key, item in items}
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in cast("list[object]", value)]
    return value


class _Record:
    """Reads typed fields of one JSON object, naming the file and the field in every error."""

    def __init__(self, value: object, source: Path, where: str) -> None:
        self._source = source
        self._where = where
        if not isinstance(value, dict):
            raise self._error(f"{where} is not an object")
        self._fields = cast("dict[str, object]", value)

    def _error(self, problem: str) -> DataLoadError:
        return DataLoadError(f"The validation result {self._source} is not valid: {problem}.")

    def _get(self, key: str) -> object:
        if key not in self._fields:
            raise self._error(f"{self._where} has no field {key!r}")
        return self._fields[key]

    def _wrong(self, key: str, expected: str) -> DataLoadError:
        return self._error(f"field {key!r} of {self._where} must be {expected}")

    def integer(self, key: str) -> int:
        """A whole number (not a boolean)."""
        value = self._get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._wrong(key, "a whole number")
        return value

    def number(self, key: str) -> float:
        """A number, or one of the spellings of a non-finite number."""
        return self._number(key, self._get(key))

    def _number(self, key: str, value: object) -> float:
        if isinstance(value, str) and value in _NON_FINITE:
            return _NON_FINITE[value]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self._wrong(key, "a number")
        return float(value)

    def numbers(self, key: str) -> tuple[float, ...]:
        """A list of numbers."""
        value = self._get(key)
        if not isinstance(value, list):
            raise self._wrong(key, "a list of numbers")
        return tuple(self._number(key, item) for item in cast("list[object]", value))

    def text(self, key: str) -> str:
        """A string."""
        value = self._get(key)
        if not isinstance(value, str):
            raise self._wrong(key, "a string")
        return value

    def flag(self, key: str) -> bool:
        """A boolean."""
        value = self._get(key)
        if not isinstance(value, bool):
            raise self._wrong(key, "true or false")
        return value

    def moment(self, key: str) -> datetime:
        """An ISO 8601 date and time with a time zone."""
        try:
            value = datetime.fromisoformat(self.text(key))
        except ValueError as error:
            raise self._wrong(key, "an ISO 8601 date and time") from error
        if value.tzinfo is None:
            raise self._wrong(key, "a date and time with a time zone")
        return value

    def state(self, key: str) -> SignificanceState:
        """A significance state, by its value."""
        try:
            return SignificanceState(self.text(key))
        except ValueError as error:
            raise self._wrong(key, "a significance state") from error

    def optional_state(self, key: str) -> SignificanceState | None:
        """A significance state or ``null``."""
        return None if self._get(key) is None else self.state(key)

    def record(self, key: str) -> "_Record":
        """A nested object."""
        return _Record(self._get(key), self._source, f"{self._where}.{key}")

    def records(self, key: str) -> list["_Record"]:
        """A list of nested objects."""
        value = self._get(key)
        if not isinstance(value, list):
            raise self._wrong(key, "a list")
        items = cast("list[object]", value)
        return [
            _Record(item, self._source, f"{self._where}.{key}[{index}]")
            for index, item in enumerate(items)
        ]

    def check(self, condition: bool, problem: str) -> None:
        """Raise if ``condition`` does not hold."""
        if not condition:
            raise self._error(problem)


def _stored(file: _Record, scope: Scope) -> StoredValidation:
    file.check(file.integer("format") == FORMAT_VERSION, f"format is not {FORMAT_VERSION}")
    file.check(file.text("scope") == scope.value, f"scope is not {scope.value!r}")
    computed_at = file.moment("computed_at")
    version = file.record("data_version")
    result = _result(file.record("result"))
    file.check(file.integer("seed") == result.seed, "seed differs from the result's seed")
    file.check(file.integer("shuffles") == result.repetitions, "shuffles differ from the result")
    return StoredValidation(
        result=result,
        scope=scope,
        data_version=DataVersion(version.text("instance_id"), version.integer("data_version")),
        computed_at=computed_at,
    )


def _result(record: _Record) -> ValidationResult:
    return ValidationResult(
        repetitions=record.integer("repetitions"),
        seed=record.integer("seed"),
        min_pair_count=record.integer("min_pair_count"),
        observed=_indicators(record.record("observed")),
        shuffled=tuple(_indicators(item) for item in record.records("shuffled")),
        comparisons=tuple(_comparison(item) for item in record.records("comparisons")),
        composition=tuple(_comparison(item) for item in record.records("composition")),
        all_pairs=_thresholds(record.record("all_pairs")),
        frequent_pairs=_thresholds(record.record("frequent_pairs")),
        pair_deviations=tuple(_deviation(item) for item in record.records("pair_deviations")),
        comparator=_comparator(record.record("comparator")),
        shuffled_significant=tuple(
            SignificantCounts(item.integer("positive"), item.integer("negative"))
            for item in record.records("shuffled_significant")
        ),
    )


def _indicators(record: _Record) -> GlobalIndicators:
    return GlobalIndicators(
        record.integer("pairs"), record.integer("lift_above_one"), record.number("max_lift")
    )


def _comparison(record: _Record) -> IndicatorComparison:
    return IndicatorComparison(
        record.text("name"),
        record.number("observed"),
        record.numbers("shuffled"),
        record.number("percentile"),
    )


def _thresholds(record: _Record) -> FamilyThresholds:
    return FamilyThresholds(
        record.integer("min_count"),
        record.number("upper"),
        record.number("lower"),
        record.numbers("maxima"),
        record.numbers("minima"),
    )


def _deviation(record: _Record) -> PairDeviation:
    return PairDeviation(
        record.text("first"),
        record.text("second"),
        record.integer("observed"),
        record.number("shuffled_mean"),
        record.number("shuffled_sd"),
        record.number("z_score"),
        record.state("state"),
        record.optional_state("frequent_state"),
    )


def _comparator(record: _Record) -> HypergeometricComparison:
    tests = tuple(
        PairTest(
            item.text("first"),
            item.text("second"),
            item.integer("together"),
            item.number("expected"),
            item.number("upper_p"),
            item.number("lower_p"),
            item.flag("positive"),
            item.flag("negative"),
        )
        for item in record.records("tests")
    )
    return HypergeometricComparison(record.number("alpha"), tests)
