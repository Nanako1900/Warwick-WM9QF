"""The co-occurrence graph algorithms, served from a basket store.

:class:`AlgorithmService` builds co-occurrence graphs from a
:class:`~basket_analytics.storage.store.BasketStore` and answers the ALG-1 to ALG-5 questions
on them. Two scopes are offered (FR-4.15): a basket is one member's shopping on one day, or
everything one member ever bought.

Keeping the graphs in step with the database: each scope's graph is held in an immutable
snapshot together with the data version (``instance_id`` and ``data_version``) read just before
the data. Every call reads the store's current version; if it differs, a NEW snapshot with a
NEW graph is built and swapped in. A graph that is in use is never changed, so a cached
service shared by several dashboard sessions never exposes a half-built graph. The version
lives in the database, maintained by triggers, so a write through any repository object is
seen (``test_a_write_through_another_repository_is_seen``).

The permutation null model is too slow to run on every request (seconds), so it
runs only when :meth:`AlgorithmService.validate_associations` is called. Its result is kept
with the data version it was computed for, and recommendations carry its per-pair annotation
only while the data are unchanged.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.graph import CooccurrenceGraph, Edge, require_min_weight
from basket_analytics.algorithms.metrics import RankingMetric, metric_by_name
from basket_analytics.algorithms.recommend import (
    HubItem,
    ItemTriple,
    frequent_triples,
    hub_items,
    recommend,
    top_pairs,
)
from basket_analytics.algorithms.validation import (
    DEFAULT_INDICATOR_MIN_COUNT,
    DEFAULT_REPETITIONS,
    DEFAULT_SEED,
    AssociationValidator,
    RawRow,
    require_shuffle_size,
)
from basket_analytics.algorithms.validation_results import PairDeviation, ValidationResult
from basket_analytics.models import BasketLine, DataVersion, Recommendation
from basket_analytics.storage.store import BasketStore
from basket_analytics.validation import normalise_item_name


class Scope(StrEnum):
    """What counts as one "basket" when items are paired (FR-4.15)."""

    BASKET = "basket"
    """One member's purchases on one day."""

    MEMBER = "member"
    """Everything one member bought on any day."""

    @property
    def unit(self) -> str:
        """What is counted when two items are "together" at this scope: baskets or members."""
        return f"{self.value}s"


@dataclass(frozen=True)
class AnnotatedRecommendation:
    """A recommendation together with the null-model result for its pair.

    Verdicts are given only within the family of frequent pairs: those together at least
    :attr:`pair_threshold` times. A rarer pair is "not tested": its count varies too little
    over the shuffles for a z-score to mean much, and an adjusted p-value from the family of
    all pairs would not be comparable with those of the frequent pairs next to it.

    Attributes:
        recommendation: Item, baskets together, confidence and lift.
        deviation: The pair's z-score and adjusted p-values, or ``None`` if no association
            validation has been run on the current data for this scope.
        pair_threshold: The validation's threshold of the frequent-pair family, or ``None``
            without a current validation.
    """

    recommendation: Recommendation
    deviation: PairDeviation | None
    pair_threshold: int | None = None

    @property
    def adjusted_p(self) -> float | None:
        """Family-wise adjusted p-value for "bought together more often than by chance".

        From the frequent-pair family, in the positive direction, because a recommendation is
        a claim that two items go together; ``None`` without a current validation or for a
        pair below the threshold.
        """
        if self.deviation is None or self.deviation.frequent_adjusted_p is None:
            return None
        return self.deviation.frequent_adjusted_p.positive

    @property
    def verdict(self) -> AdjustedPVerdict | None:
        """:attr:`adjusted_p` in words, or ``None`` when there is no adjusted p-value."""
        p_value = self.adjusted_p
        return None if p_value is None else AdjustedPVerdict.of(p_value)


@dataclass(frozen=True)
class _Snapshot:
    """One scope's graph and baskets, labelled with the data version they were read at."""

    version: DataVersion
    graph: CooccurrenceGraph
    baskets: tuple[frozenset[str], ...]


def _basket_sets(store: BasketStore) -> Iterator[frozenset[str]]:
    return (basket.items for basket in store.iter_baskets())


def _member_sets(store: BasketStore) -> Iterator[frozenset[str]]:
    return (member.items for member in store.iter_member_items())


def _basket_key(line: BasketLine) -> str:
    return line.basket_key


def _member_key(line: BasketLine) -> str:
    return str(line.member_id)


_GROUPS: Mapping[Scope, Callable[[BasketStore], Iterator[frozenset[str]]]] = MappingProxyType(
    {Scope.BASKET: _basket_sets, Scope.MEMBER: _member_sets}
)
"""How each scope reads its item sets from the store."""

_ROW_KEYS: Mapping[Scope, Callable[[BasketLine], str]] = MappingProxyType(
    {Scope.BASKET: _basket_key, Scope.MEMBER: _member_key}
)
"""How each scope keys a raw row for the null model."""


class AlgorithmService:
    """Recommendations, rankings, traversal and validation on graphs built from a store."""

    def __init__(self, store: BasketStore) -> None:
        """Create the service; graphs are built on first use.

        Args:
            store: Where the data come from: the SQLite repository or any other store.
        """
        self._store = store
        self._snapshots: dict[Scope, _Snapshot] = {}
        self._validations: dict[Scope, tuple[DataVersion, ValidationResult]] = {}

    def recommend(
        self,
        item: str,
        k: int,
        metric: RankingMetric | str,
        min_pair_count: int = 1,
        scope: Scope = Scope.BASKET,
    ) -> list[AnnotatedRecommendation]:
        """Related items for ``item``, best first (ALG-1).

        Args:
            item: The item asked about; normalised (trimmed, single spaces, lower case) first.
            k: Largest number of recommendations; 0 gives an empty list.
            metric: A ranking metric, or its configuration name (``count``, ``confidence``
                or ``lift``).
            min_pair_count: Smallest number of shared baskets a candidate needs.
            scope: What counts as one basket.

        Returns:
            Up to ``k`` recommendations, annotated if a validation of the current data exists.

        Raises:
            RecordNotFoundError: If the item is not in the data.
            InvalidInputError: If ``k`` is negative or the metric name is unknown.
        """
        ranking = metric if isinstance(metric, RankingMetric) else metric_by_name(metric)
        snapshot = self._snapshot(scope)
        name = normalise_item_name(item)
        rows = recommend(snapshot.graph, name, k, ranking, min_pair_count)
        validation = self._current_validation(scope, snapshot.version)
        if validation is None:
            return [AnnotatedRecommendation(row, None) for row in rows]
        return [
            AnnotatedRecommendation(
                row, validation.deviation(name, row.item), validation.min_pair_count
            )
            for row in rows
        ]

    def top_pairs(self, k: int, min_weight: int = 1, scope: Scope = Scope.BASKET) -> list[Edge]:
        """The ``k`` pairs sharing the most baskets, at least ``min_weight`` (ALG-2)."""
        return top_pairs(self._snapshot(scope).graph, k, min_weight)

    def hub_items(self, k: int, scope: Scope = Scope.BASKET) -> list[HubItem]:
        """The ``k`` items with the largest weighted degree (ALG-3)."""
        return hub_items(self._snapshot(scope).graph, k)

    def related_within(
        self, item: str, max_hops: int, min_weight: int = 1, scope: Scope = Scope.BASKET
    ) -> dict[str, int]:
        """Items within ``max_hops`` steps of ``item`` over edges of ``min_weight`` (ALG-4).

        Returns:
            Each reachable item mapped to its distance in hops, the item itself at 0.

        Raises:
            RecordNotFoundError: If the item is not in the data.
            InvalidInputError: If ``max_hops`` is negative.
        """
        graph = self._snapshot(scope).graph
        return graph.breadth_first(normalise_item_name(item), max_hops, min_weight)

    def linked_items(self, min_weight: int = 1, scope: Scope = Scope.BASKET) -> int:
        """How many items have at least one link of ``min_weight`` (ALG-4).

        Only these items can be reached by :meth:`related_within` at that minimum, so the
        number tells how much of the graph a traversal has covered.

        Raises:
            InvalidInputError: If ``min_weight`` is below 1, before the data are read.
        """
        require_min_weight(min_weight, "min_weight")
        edges = self._snapshot(scope).graph.edges(min_weight)
        return len({item for edge in edges for item in (edge.first, edge.second)})

    def frequent_triples(
        self, k: int, min_count: int, scope: Scope = Scope.BASKET
    ) -> list[ItemTriple]:
        """The ``k`` most common three-item combinations, each in ``min_count`` baskets (ALG-5)."""
        snapshot = self._snapshot(scope)
        return frequent_triples(snapshot.graph, snapshot.baskets, k, min_count)

    def validate_associations(
        self,
        shuffles: int = DEFAULT_REPETITIONS,
        seed: int = DEFAULT_SEED,
        scope: Scope = Scope.BASKET,
        min_pair_count: int = DEFAULT_INDICATOR_MIN_COUNT,
    ) -> ValidationResult:
        """Run the permutation null model on the stored data.

        Every stored line is expanded back into ``quantity`` raw rows, keyed by basket or by
        member, so the shuffle preserves the raw row counts of the source data. The quantities
        are added up first, and the expansion is refused if it would give more rows than the
        null model shuffles, alone or ``shuffles`` times over. The result is kept and used to
        annotate later recommendations until the data change.

        Raises:
            InvalidInputError: If a setting is out of range, or the data have more raw rows
                than :func:`~basket_analytics.algorithms.validation.require_shuffle_size`
                allows for ``shuffles``.
        """
        version = self._store.data_version()
        lines = list(self._store.iter_basket_lines())
        require_shuffle_size(sum(line.quantity for line in lines), shuffles)
        key_of = _ROW_KEYS[scope]
        rows: list[RawRow] = [
            (key_of(line), line.item_name) for line in lines for _ in range(line.quantity)
        ]
        validator = AssociationValidator(shuffles, seed, min_pair_count)
        result = validator.validate(rows)
        self._validations[scope] = (version, result)
        return result

    def adopt_validation(
        self, result: ValidationResult, version: DataVersion, scope: Scope = Scope.BASKET
    ) -> None:
        """Annotate recommendations with a result computed earlier, e.g. a saved one.

        The ``validate`` command saves its result in the validation store; the dashboard
        loads it and hands it over here instead of recomputing it. It is then
        treated exactly like a result of :meth:`validate_associations`: used only while the
        data are at ``version``, and replaced by the next result for the same scope.

        Args:
            result: A result of the permutation null model.
            version: The data version the result was computed for.
            scope: The scope it was computed for.
        """
        self._validations[scope] = (version, result)

    def _snapshot(self, scope: Scope) -> _Snapshot:
        """Return the scope's snapshot, replacing it with a new one if the data changed."""
        version = self._store.data_version()
        snapshot = self._snapshots.get(scope)
        if snapshot is None or snapshot.version != version:
            baskets = tuple(_GROUPS[scope](self._store))
            snapshot = _Snapshot(version, CooccurrenceGraph.from_baskets(baskets), baskets)
            self._snapshots[scope] = snapshot
        return snapshot

    def _current_validation(self, scope: Scope, version: DataVersion) -> ValidationResult | None:
        """The scope's validation result if it was computed on data at ``version``."""
        stored = self._validations.get(scope)
        if stored is None or stored[0] != version:
            return None
        return stored[1]
