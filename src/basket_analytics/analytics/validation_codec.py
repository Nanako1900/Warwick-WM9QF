"""JSON form of a null-model result, for the validation store.

:func:`result_to_json` turns a
:class:`~basket_analytics.algorithms.validation_results.ValidationResult` into values that
:func:`json.dumps` writes as strict JSON: JSON has no infinity, but a z-score or a family-wise
critical value can be infinite (a count that never varies over the shuffles has a standard
deviation of zero), so non-finite numbers become the strings ``"inf"``, ``"-inf"`` and
``"nan"``. :func:`result_from_json` reads such values back, checking the type of every field
and the range of the counts, z-scores and adjusted p-values, so that a damaged file is refused
rather than shown as a verdict; :class:`JsonRecord` does the checking and names the file and
the field in every error.

Files written before the verdicts were taken from adjusted p-values alone also hold a pass/fail
``state`` and ``frequent_state`` for every pair; reading ignores them, so such a file still
loads.
"""

import math
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TypeVar, cast

from basket_analytics.algorithms.familywise import AdjustedPValues, FamilyThresholds
from basket_analytics.algorithms.significance import HypergeometricComparison, PairTest
from basket_analytics.algorithms.validation import MIN_REPETITIONS
from basket_analytics.algorithms.validation_results import (
    GlobalIndicators,
    IndicatorComparison,
    PairDeviation,
    SignificantCounts,
    ValidationResult,
)
from basket_analytics.exceptions import DataLoadError

_T = TypeVar("_T")

_NON_FINITE = {"inf": math.inf, "-inf": -math.inf, "nan": math.nan}
"""How non-finite numbers are spelled in the file."""


def result_to_json(result: ValidationResult) -> object:
    """``result`` as nested dictionaries and lists that strict JSON can hold."""
    return _json_safe(asdict(result))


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


class JsonRecord:
    """Reads typed fields of one JSON object, naming the file and the field in every error."""

    def __init__(self, value: object, source: Path, where: str) -> None:
        """Wrap one parsed JSON value.

        Args:
            value: The value; it must be a JSON object.
            source: The file it was read from, for error messages.
            where: Where in the file the value sits, such as ``file.result``.

        Raises:
            DataLoadError: If ``value`` is not an object.
        """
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

    def _typed(self, key: str, kind: type[_T], expected: str) -> _T:
        """The field's value if it is a ``kind`` (a boolean is never taken for a number)."""
        value = self._get(key)
        if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
            raise self._wrong(key, expected)
        return value

    def integer(self, key: str) -> int:
        """A whole number (not a boolean)."""
        return self._typed(key, int, "a whole number")

    def count(self, key: str, minimum: int = 0) -> int:
        """A whole number of at least ``minimum``."""
        value = self.integer(key)
        if value < minimum:
            raise self._wrong(key, f"a whole number of {minimum} or more")
        return value

    def number(self, key: str) -> float:
        """A number, or one of the spellings of a non-finite number."""
        return self._number(key, self._get(key))

    def measure(self, key: str) -> float:
        """A finite number of zero or more, such as a mean of counts."""
        value = self.number(key)
        if not 0 <= value < math.inf:  # False for nan as well
            raise self._wrong(key, "a finite number of zero or more")
        return value

    def z_score(self, key: str) -> float:
        """A number, infinite where a count never varies over the shuffles, but never nan."""
        value = self.number(key)
        if math.isnan(value):
            raise self._wrong(key, "a number or an infinity, not nan")
        return value

    def share(self, key: str, smallest: float) -> float:
        """A number from ``smallest`` to 1, such as an adjusted p-value."""
        value = self.number(key)
        if not smallest <= value <= 1:  # False for nan as well
            raise self._wrong(key, f"a number from {smallest:.6g} to 1")
        return value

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
        return self._typed(key, str, "a string")

    def flag(self, key: str) -> bool:
        """A boolean."""
        return self._typed(key, bool, "true or false")

    def moment(self, key: str) -> datetime:
        """An ISO 8601 date and time with a time zone."""
        try:
            value = datetime.fromisoformat(self.text(key))
        except ValueError as error:
            raise self._wrong(key, "an ISO 8601 date and time") from error
        if value.tzinfo is None:
            raise self._wrong(key, "a date and time with a time zone")
        return value

    def record(self, key: str) -> "JsonRecord":
        """A nested object."""
        return JsonRecord(self._get(key), self._source, f"{self._where}.{key}")

    def optional_record(self, key: str) -> "JsonRecord | None":
        """A nested object or ``null``."""
        return None if self._get(key) is None else self.record(key)

    def records(self, key: str) -> list["JsonRecord"]:
        """A list of nested objects."""
        value = self._get(key)
        if not isinstance(value, list):
            raise self._wrong(key, "a list")
        items = cast("list[object]", value)
        return [
            JsonRecord(item, self._source, f"{self._where}.{key}[{index}]")
            for index, item in enumerate(items)
        ]

    def check(self, condition: bool, problem: str) -> None:
        """Raise if ``condition`` does not hold."""
        if not condition:
            raise self._error(problem)


def result_from_json(record: JsonRecord) -> ValidationResult:
    """Read a result written by :func:`result_to_json`.

    An adjusted p-value is ``(count + 1) / (R + 1)``, so it must lie from ``1 / (R + 1)`` to 1;
    a z-score may be infinite but never nan, and a count is never negative.

    Raises:
        DataLoadError: If a field is missing, has the wrong type or is out of range.
    """
    repetitions = record.count("repetitions", MIN_REPETITIONS)
    smallest_p = 1 / (repetitions + 1)
    deviations = record.records("pair_deviations")
    return ValidationResult(
        repetitions=repetitions,
        seed=record.integer("seed"),
        min_pair_count=record.count("min_pair_count", 1),
        observed=_indicators(record.record("observed")),
        shuffled=tuple(_indicators(item) for item in record.records("shuffled")),
        comparisons=tuple(_comparison(item) for item in record.records("comparisons")),
        composition=tuple(_comparison(item) for item in record.records("composition")),
        all_pairs=_thresholds(record.record("all_pairs")),
        frequent_pairs=_thresholds(record.record("frequent_pairs")),
        pair_deviations=tuple(_deviation(item, smallest_p) for item in deviations),
        comparator=_comparator(record.record("comparator")),
        shuffled_significant=tuple(
            SignificantCounts(item.count("positive"), item.count("negative"))
            for item in record.records("shuffled_significant")
        ),
    )


def _indicators(record: JsonRecord) -> GlobalIndicators:
    return GlobalIndicators(
        record.count("pairs"), record.count("lift_above_one"), record.number("max_lift")
    )


def _comparison(record: JsonRecord) -> IndicatorComparison:
    return IndicatorComparison(
        record.text("name"),
        record.number("observed"),
        record.numbers("shuffled"),
        record.number("percentile"),
    )


def _thresholds(record: JsonRecord) -> FamilyThresholds:
    return FamilyThresholds(
        record.count("min_count", 1),
        record.number("upper"),
        record.number("lower"),
        record.numbers("maxima"),
        record.numbers("minima"),
    )


def _deviation(record: JsonRecord, smallest_p: float) -> PairDeviation:
    frequent_p = record.optional_record("frequent_adjusted_p")
    return PairDeviation(
        record.text("first"),
        record.text("second"),
        record.count("observed", 1),
        record.measure("shuffled_mean"),
        record.measure("shuffled_sd"),
        record.z_score("z_score"),
        _p_values(record.record("adjusted_p"), smallest_p),
        None if frequent_p is None else _p_values(frequent_p, smallest_p),
    )


def _p_values(record: JsonRecord, smallest: float) -> AdjustedPValues:
    return AdjustedPValues(record.share("positive", smallest), record.share("negative", smallest))


def _comparator(record: JsonRecord) -> HypergeometricComparison:
    tests = tuple(
        PairTest(
            item.text("first"),
            item.text("second"),
            item.count("together"),
            item.number("expected"),
            item.number("upper_p"),
            item.number("lower_p"),
            item.flag("positive"),
            item.flag("negative"),
        )
        for item in record.records("tests")
    )
    return HypergeometricComparison(record.number("alpha"), tests)
