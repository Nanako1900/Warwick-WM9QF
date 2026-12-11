"""Saved results of the permutation null model (FR-4.13).

The null model takes seconds on the real data, so the ``validate`` command runs it once and
saves the result here; the dashboard loads it to label recommendations without recomputing
it. Each file records the data version the result was computed for, with the seed, the
number of shuffles, the scope and when it was computed. The data version names the database
file (its instance identifier) and the state of its data, so a result copied from another
database, such as the one committed with the evidence, is told apart from a result for this
database whose data have changed since.

Format: one UTF-8 JSON file per scope, ``<evidence_dir>/algorithms/validation_<scope>.json``:
a header (format version, scope, time, data version, seed, shuffles) and the result in the
form of :mod:`basket_analytics.analytics.validation_codec`, which is strict JSON even though
z-scores can be infinite. A file is written to a temporary name first and then renamed, so a
reader never sees half a file. A file in an older format (before family-wise adjusted p-values
were stored) is reported as stale, to be rerun.
"""

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import Scope
from basket_analytics.analytics.validation_codec import (
    JsonRecord,
    result_from_json,
    result_to_json,
)
from basket_analytics.exceptions import DataLoadError, ExportError
from basket_analytics.models import DataVersion

FORMAT_VERSION = 2
"""Version of the file layout. An older file is stale; a newer one is refused, not misread."""

SUBDIRECTORY = "algorithms"
"""Where in the evidence directory the files go (written by ``validate``)."""

FILE_NAME = "validation_{scope}.json"
TEMPORARY_SUFFIX = ".tmp"
TEXT_ENCODING = "utf-8"


class SavedState(StrEnum):
    """Whether a saved result can be shown for the current data."""

    MISSING = "missing"
    """Nothing has been saved: run ``validate``."""

    OTHER_DATABASE = "other database"
    """Saved for a different database file, such as the one a copied result came from, or
    this one before it was deleted and rebuilt: there is no result for this one yet."""

    STALE = "stale"
    """Saved for this database before its data changed, or in an older file format."""

    CURRENT = "current"
    """Saved for the data as they are now."""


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
            The saved result, or ``None`` if none has been saved or it is in an older format.

        Raises:
            DataLoadError: If the file cannot be read, is newer than this program, or is not a
                saved result.
        """
        path = self.path(scope)
        if not path.exists():
            return None
        try:
            document = json.loads(path.read_text(encoding=TEXT_ENCODING))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DataLoadError(f"Cannot read the validation result {path}: {error}") from error
        file = JsonRecord(document, path, "file")
        found = file.integer("format")
        file.check(found <= FORMAT_VERSION, f"format {found} is newer than {FORMAT_VERSION}")
        return None if found < FORMAT_VERSION else _stored(file, scope)

    def state(self, version: DataVersion, scope: Scope = Scope.BASKET) -> SavedState:
        """Whether the saved result for ``scope`` describes the data at ``version``.

        Raises:
            DataLoadError: As :meth:`load`.
        """
        if not self.path(scope).exists():
            return SavedState.MISSING
        stored = self.load(scope)
        if stored is not None and stored.data_version.instance_id != version.instance_id:
            return SavedState.OTHER_DATABASE
        if stored is None or not stored.is_current(version):
            return SavedState.STALE
        return SavedState.CURRENT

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
        "result": result_to_json(validation.result),
    }


def _stored(file: JsonRecord, scope: Scope) -> StoredValidation:
    file.check(file.text("scope") == scope.value, f"scope is not {scope.value!r}")
    computed_at = file.moment("computed_at")
    version = file.record("data_version")
    result = result_from_json(file.record("result"))
    file.check(file.integer("seed") == result.seed, "seed differs from the result's seed")
    file.check(file.integer("shuffles") == result.repetitions, "shuffles differ from the result")
    return StoredValidation(
        result=result,
        scope=scope,
        data_version=DataVersion(version.text("instance_id"), version.integer("data_version")),
        computed_at=computed_at,
    )
