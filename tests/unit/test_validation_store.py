"""Tests for saving and loading null-model results (FR-4.13).

The dashboard shows significance states from a saved result instead of rerunning the shuffles,
so a saved result must come back exactly, infinities included, and a result
saved for data that have since changed must be recognisable as stale.
"""

import json
import math
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from basket_analytics.algorithms.familywise import AdjustedPValues, FamilyThresholds
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.validation_store import (
    FORMAT_VERSION,
    SavedState,
    StoredValidation,
    ValidationStore,
)
from basket_analytics.exceptions import DataLoadError, ExportError
from basket_analytics.models import DataVersion
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

COMPUTED_AT = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)


@pytest.fixture
def repository(loaded_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(loaded_db)


@pytest.fixture
def stored(repository: BasketRepository) -> StoredValidation:
    version = repository.data_version()
    result = AlgorithmService(repository).validate_associations(shuffles=5, seed=3)
    return StoredValidation(result, Scope.BASKET, version, COMPUTED_AT)


@pytest.fixture
def store(tmp_path: Path) -> ValidationStore:
    return ValidationStore(tmp_path / "evidence")


def reject_constant(token: str) -> float:
    raise AssertionError(f"non-standard JSON constant {token}")


def strict_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def test_round_trip_gives_the_same_result(store: ValidationStore, stored: StoredValidation):
    path = store.save(stored)

    loaded = store.load(Scope.BASKET)

    assert path == store.path(Scope.BASKET)
    assert loaded == stored
    assert loaded is not None
    assert loaded.result.deviation("bread", "milk") == stored.result.deviation("milk", "bread")


def test_infinities_are_saved_as_strict_json(store: ValidationStore, stored: StoredValidation):
    # min_pair_count 30 on four baskets: the frequent family is empty in every shuffle, so its
    # extremes are infinite.
    assert stored.result.frequent_pairs.upper == -math.inf
    assert stored.result.frequent_pairs.lower == math.inf

    document = strict_json(store.save(stored))
    loaded = store.load(Scope.BASKET)

    assert '"-inf"' in json.dumps(document)
    assert loaded is not None
    assert loaded.result.frequent_pairs == stored.result.frequent_pairs


def test_nan_is_saved_as_a_string_and_read_back(store: ValidationStore, stored: StoredValidation):
    thresholds = FamilyThresholds(1, math.inf, -math.inf, (math.nan, 1.5), (-math.inf, 0.0))
    odd = replace(stored, result=replace(stored.result, all_pairs=thresholds))

    strict_json(store.save(odd))
    loaded = store.load(Scope.BASKET)

    assert loaded is not None
    maxima = loaded.result.all_pairs.maxima
    assert math.isnan(maxima[0])
    assert maxima[1] == 1.5
    assert loaded.result.all_pairs.upper == math.inf


def test_file_header_records_version_seed_shuffles_scope_and_time(
    store: ValidationStore, stored: StoredValidation
):
    document = strict_json(store.save(stored))

    assert document["format"] == FORMAT_VERSION
    assert document["scope"] == "basket"
    assert document["seed"] == 3
    assert document["shuffles"] == 5
    assert document["computed_at"] == "2026-12-09T14:00:00+00:00"
    assert document["data_version"] == {
        "instance_id": stored.data_version.instance_id,
        "data_version": stored.data_version.data_version,
    }
    assert (stored.seed, stored.shuffles) == (3, 5)


def test_a_result_for_changed_data_is_stale(
    store: ValidationStore, stored: StoredValidation, repository: BasketRepository
):
    store.save(stored)
    assert store.load_current(repository.data_version()) == stored.result

    repository.add_line(3, date(2015, 7, 21), "jam")
    current = repository.data_version()

    loaded = store.load(Scope.BASKET)
    assert loaded is not None
    assert not loaded.is_current(current)
    assert loaded.is_current(stored.data_version)
    assert store.load_current(current) is None
    assert store.state(current) is SavedState.STALE
    assert store.state(stored.data_version) is SavedState.CURRENT


def test_a_rebuilt_database_makes_the_result_stale(stored: StoredValidation):
    rebuilt = DataVersion("another-instance", stored.data_version.data_version)

    assert not stored.is_current(rebuilt)


def test_a_result_for_another_database_is_told_apart_from_changed_data(
    store: ValidationStore, stored: StoredValidation
):
    store.save(stored)
    version = stored.data_version
    other_database = DataVersion("another-instance", version.data_version)
    changed_data = DataVersion(version.instance_id, version.data_version + 1)

    assert store.state(other_database) is SavedState.OTHER_DATABASE
    assert store.state(changed_data) is SavedState.STALE
    assert store.load_current(other_database) is None


def test_nothing_saved_loads_as_none(store: ValidationStore, stored: StoredValidation):
    assert store.load(Scope.BASKET) is None
    assert store.load_current(stored.data_version) is None
    assert store.state(stored.data_version) is SavedState.MISSING


def test_a_file_in_the_older_format_is_stale_not_an_error(
    store: ValidationStore, stored: StoredValidation
):
    # Format 1 had no adjusted p-values: it must ask for a rerun of validate, not crash.
    path = store.save(stored)
    document: Any = strict_json(path)
    document["format"] = 1
    for deviation in document["result"]["pair_deviations"]:
        del deviation["adjusted_p"], deviation["frequent_adjusted_p"]
    path.write_text(json.dumps(document), encoding="utf-8")

    assert store.load(Scope.BASKET) is None
    assert store.load_current(stored.data_version) is None
    assert store.state(stored.data_version) is SavedState.STALE
    assert FORMAT_VERSION == 2


def test_adjusted_p_values_round_trip(store: ValidationStore, stored: StoredValidation):
    store.save(stored)
    loaded = store.load(Scope.BASKET)

    assert loaded is not None
    before = stored.result.deviation("bread", "milk")
    after = loaded.result.deviation("bread", "milk")
    assert after.adjusted_p == before.adjusted_p
    assert after.frequent_adjusted_p is None  # 3 baskets < the threshold of 30
    assert loaded.result.smallest_adjusted_p(False) == stored.result.smallest_adjusted_p(False)


def test_each_scope_has_its_own_file(
    store: ValidationStore, stored: StoredValidation, repository: BasketRepository
):
    member_result = AlgorithmService(repository).validate_associations(
        shuffles=3, seed=1, scope=Scope.MEMBER
    )
    member = StoredValidation(member_result, Scope.MEMBER, stored.data_version, COMPUTED_AT)

    store.save(stored)
    store.save(member)

    assert store.path(Scope.BASKET) != store.path(Scope.MEMBER)
    assert store.path(Scope.MEMBER).parent == store.path(Scope.BASKET).parent
    assert store.load(Scope.MEMBER) == member
    assert store.load(Scope.BASKET) == stored
    assert store.load_current(stored.data_version, Scope.MEMBER) == member_result


def test_files_live_under_the_evidence_algorithms_directory(tmp_path: Path):
    store = ValidationStore(tmp_path / "evidence")

    assert (
        store.path(Scope.BASKET) == tmp_path / "evidence" / "algorithms" / "validation_basket.json"
    )


def test_computed_at_defaults_to_now(stored: StoredValidation):
    before = datetime.now(UTC)
    fresh = StoredValidation(stored.result, Scope.BASKET, stored.data_version)

    assert before <= fresh.computed_at <= datetime.now(UTC)
    assert fresh.computed_at.tzinfo is not None


def test_save_failure_raises_export_error_with_the_path(stored: StoredValidation, tmp_path: Path):
    blocker = tmp_path / "evidence_file"
    blocker.write_text("x", encoding="utf-8")

    with pytest.raises(ExportError, match="evidence_file"):
        ValidationStore(blocker).save(stored)


def test_saving_again_replaces_the_file(store: ValidationStore, stored: StoredValidation):
    store.save(stored)
    newer = replace(stored, computed_at=datetime(2026, 12, 10, tzinfo=UTC))

    store.save(newer)

    assert store.load(Scope.BASKET) == newer
    assert [path.name for path in store.path(Scope.BASKET).parent.iterdir()] == [
        "validation_basket.json"
    ]


# ------------------------------------------------------------------------ malformed files


DELETE = object()
"""Marks a field to remove instead of a value to write."""


def rewrite(
    store: ValidationStore, stored: StoredValidation, location: tuple[str | int, ...], value: Any
) -> None:
    """Save ``stored``, then change one field of the file, found by following ``location``."""
    path = store.save(stored)
    document: Any = strict_json(path)
    target = document
    for key in location[:-1]:
        target = target[key]
    if value is DELETE:
        del target[location[-1]]
    else:
        target[location[-1]] = value
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    ("location", "value", "message"),
    [
        (("format",), 99, "format"),
        (("scope",), "aisle", "scope"),
        (("scope",), "member", "scope"),
        (("seed",), 4, "seed"),
        (("shuffles",), 6, "shuffles"),
        (("computed_at",), "yesterday", "computed_at"),
        (("computed_at",), "2026-12-09T14:00:00", "computed_at"),
        (("data_version",), DELETE, "data_version"),
        (("result", "seed"), "three", "seed"),
        (("result", "seed"), True, "seed"),
        (("result", "observed", "max_lift"), "big", "max_lift"),
        (("result", "all_pairs", "maxima"), 5, "maxima"),
        (("result", "pair_deviations"), {}, "pair_deviations"),
        (("result", "pair_deviations", 0, "z_score"), "high", "z_score"),
        (("result", "pair_deviations", 0, "first"), 7, "first"),
        (("result", "comparator", "tests", 0, "positive"), 1, "positive"),
        (("result", "pair_deviations", 0, "adjusted_p", "negative"), "low", "negative"),
        (("result", "pair_deviations", 0, "adjusted_p"), 0.5, "adjusted_p"),
        (("result",), [], "result"),
        # A damaged file must not read as a verdict: nan would read as "within chance".
        (("result", "pair_deviations", 0, "adjusted_p", "positive"), "nan", "positive"),
        (("result", "pair_deviations", 0, "adjusted_p", "positive"), "inf", "positive"),
        (("result", "pair_deviations", 0, "adjusted_p", "positive"), 5.0, "positive"),
        (("result", "pair_deviations", 0, "adjusted_p", "negative"), -1, "negative"),
        (("result", "pair_deviations", 0, "adjusted_p", "negative"), 0.1, "negative"),  # < 1/6
        (
            ("result", "pair_deviations", 0, "frequent_adjusted_p"),
            {"positive": 0.5, "negative": 0.0},
            "negative",
        ),
        (("result", "pair_deviations", 0, "z_score"), "nan", "z_score"),
        (("result", "pair_deviations", 0, "shuffled_mean"), "inf", "shuffled_mean"),
        (("result", "pair_deviations", 0, "shuffled_sd"), -1.0, "shuffled_sd"),
        (("result", "pair_deviations", 0, "observed"), 0, "observed"),
        (("result", "repetitions"), 2, "repetitions"),
        (("result", "min_pair_count"), 0, "min_pair_count"),
        (("result", "observed", "pairs"), -1, "pairs"),
        (("result", "observed", "lift_above_one"), -1, "lift_above_one"),
        (("result", "all_pairs", "min_count"), 0, "min_count"),
        (("result", "shuffled_significant", 0, "negative"), -1, "negative"),
        (("result", "comparator", "tests", 0, "together"), -1, "together"),
    ],
)
def test_malformed_file_raises_data_load_error(
    store: ValidationStore,
    stored: StoredValidation,
    location: tuple[str | int, ...],
    value: Any,
    message: str,
):
    rewrite(store, stored, location, value)

    with pytest.raises(DataLoadError, match=message) as raised:
        store.load(Scope.BASKET)
    assert "validation_basket.json" in str(raised.value)


def test_the_extreme_values_a_result_can_hold_still_load(
    store: ValidationStore, stored: StoredValidation
):
    # With R = 5 shuffles an adjusted p-value is (count + 1) / 6: from 1/6 to 1. A z-score is
    # infinite when the pair's count never varies over the shuffles.
    pair = ("result", "pair_deviations", 0)
    rewrite(store, stored, (*pair, "adjusted_p"), {"positive": 1 / 6, "negative": 1.0})
    loaded = store.load(Scope.BASKET)
    assert loaded is not None
    assert loaded.result.pair_deviations[0].adjusted_p == AdjustedPValues(1 / 6, 1.0)

    rewrite(store, stored, (*pair, "z_score"), "-inf")
    loaded = store.load(Scope.BASKET)
    assert loaded is not None
    assert loaded.result.pair_deviations[0].z_score == -math.inf


def test_a_file_that_is_not_json_raises_data_load_error(store: ValidationStore):
    path = store.path(Scope.BASKET)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(DataLoadError, match=r"validation_basket\.json"):
        store.load(Scope.BASKET)


def test_an_unreadable_file_raises_data_load_error(store: ValidationStore):
    path = store.path(Scope.BASKET)
    path.mkdir(parents=True)  # a directory where the file should be

    with pytest.raises(DataLoadError, match=r"validation_basket\.json"):
        store.load(Scope.BASKET)


def test_a_file_with_the_earlier_pass_fail_states_still_loads(
    store: ValidationStore, stored: StoredValidation
):
    # Files saved before the verdicts came from adjusted p-values alone hold two more fields
    # for every pair; they are ignored.
    path = store.save(stored)
    document: Any = strict_json(path)
    for deviation in document["result"]["pair_deviations"]:
        deviation.update(state="nominally unusual", frequent_state=None)
    path.write_text(json.dumps(document), encoding="utf-8")

    loaded = store.load(Scope.BASKET)

    assert loaded is not None
    assert loaded.result == stored.result


def test_loaded_result_is_usable_for_annotation(store: ValidationStore, stored: StoredValidation):
    store.save(stored)
    loaded = store.load_current(stored.data_version)

    assert isinstance(loaded, ValidationResult)
    deviation = loaded.deviation("butter", "milk")
    assert deviation == stored.result.deviation("butter", "milk")
