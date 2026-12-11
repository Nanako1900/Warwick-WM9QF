"""JSON form of a null-model result, for the validation store.

:func:`result_to_json` turns a
:class:`~basket_analytics.algorithms.validation_results.ValidationResult` into values that
:func:`json.dumps` writes as strict JSON: JSON has no infinity, but a z-score or a family-wise
critical value can be infinite (a count that never varies over the shuffles has a standard
deviation of zero), so non-finite numbers become the strings ``"inf"``, ``"-inf"`` and
``"nan"``. :func:`result_from_json` reads such values back, checking the type of every field;
:class:`JsonRecord` does the checking and names the file and the field in every error.
"""

import math
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TypeVar, cast

from basket_analytics.algorithms.familywise import (
    AdjustedPValues,
    FamilyThresholds,
    SignificanceState,
)
from basket_analytics.algorithms.significance import HypergeometricComparison, PairTest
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

    def state(self, key: str) -> SignificanceState:
        """A significance state, by its value."""
        try:
            return SignificanceState(self.text(key))
        except ValueError as error:
            raise self._wrong(key, "a significance state") from error

    def optional_state(self, key: str) -> SignificanceState | None:
        """A significance state or ``null``."""
        return None if self._get(key) is None else self.state(key)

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

    Raises:
        DataLoadError: If a field is missing or has the wrong type.
    """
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


def _indicators(record: JsonRecord) -> GlobalIndicators:
    return GlobalIndicators(
        record.integer("pairs"), record.integer("lift_above_one"), record.number("max_lift")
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
        record.integer("min_count"),
        record.number("upper"),
        record.number("lower"),
        record.numbers("maxima"),
        record.numbers("minima"),
    )


def _deviation(record: JsonRecord) -> PairDeviation:
    frequent_p = record.optional_record("frequent_adjusted_p")
    return PairDeviation(
        record.text("first"),
        record.text("second"),
        record.integer("observed"),
        record.number("shuffled_mean"),
        record.number("shuffled_sd"),
        record.number("z_score"),
        record.state("state"),
        record.optional_state("frequent_state"),
        _p_values(record.record("adjusted_p")),
        None if frequent_p is None else _p_values(frequent_p),
    )


def _p_values(record: JsonRecord) -> AdjustedPValues:
    return AdjustedPValues(record.number("positive"), record.number("negative"))


def _comparator(record: JsonRecord) -> HypergeometricComparison:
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
