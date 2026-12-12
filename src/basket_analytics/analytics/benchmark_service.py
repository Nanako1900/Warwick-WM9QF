"""Every timing experiment of the ``benchmark`` subcommand in one run (FR-5.6, FR-3.14, NFR-11).

:class:`BenchmarkService` reads the real baskets once and keeps four things from them: the
basket-size distribution, the item names, each item's frequency (the number of baskets holding
it) and the sorted ``(member, date)`` keys. Then:

1. graph construction and heap-versus-sort, timed by
   :mod:`basket_analytics.algorithms.benchmark`, the graph on data generated from the size
   distribution and the item frequencies;
2. for each scale, synthetic baskets at that multiple of the real size distribution, with
   items drawn by their real frequencies (the same generator and seed as step 1), stored
   in a temporary SQLite database through the normal import, so that the lookups and the
   self-join Q08 (:class:`~basket_analytics.storage.sql_benchmark.SqlBenchmark`) and the
   graph (:func:`~basket_analytics.algorithms.benchmark.time_pair_ranking`) work on exactly
   the same baskets. The graph is timed from baskets already in memory, so reading the
   baskets back from the database, as :class:`AlgorithmService` does before it builds its
   graph, is timed as well (``read_seconds``): Q08 starts from the tables, the graph from
   that read.

The synthetic baskets keep the shape of the real data, not only their sizes. They are
shuffled before they get keys, so that a basket's size does not depend on its member or date
(:func:`~basket_analytics.algorithms.benchmark.synthetic_baskets` returns them grouped by
size). Basket ``i`` then takes the real key ``i mod B`` (``B`` real baskets), its member number
shifted by ``(i div B)`` times one more than the largest real member number: the first copy of
the data keeps the real members, every further copy gets new member numbers, and all copies
keep the real dates. Each copy therefore has the real number of baskets per member and per
day, and the lookups ask for the same member and the same month at every scale. The date-range
and item lookups find about ``scale`` times as many rows; the member lookup finds about the
same number at every scale, because the extra baskets belong to other members, while the
table it scans without its index still grows ``scale`` times.

The generator assumes that items are independent of each other given the basket size (see
:mod:`basket_analytics.algorithms.benchmark`): the synthetic baskets keep the real item
frequencies, so the most frequent item stays the same, but not the real associations
between items, so the pair counts differ from the real ones.

Each temporary database is deleted as soon as it has been measured.
"""

import random
import tempfile
import time
from collections import Counter
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

from basket_analytics.algorithms.benchmark import (
    GraphBuildTiming,
    PairRankingTiming,
    TopKTiming,
    synthetic_baskets,
    time_graph_build,
    time_pair_ranking,
    time_top_k,
)
from basket_analytics.config import BenchmarkSettings
from basket_analytics.exceptions import NoDataError
from basket_analytics.ingestion.cleaner import BASKET_KEY_SEPARATOR, CLEAN_COLUMNS
from basket_analytics.models import ImportRunInfo
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.storage.sql_benchmark import LookupTiming, PairQueryTiming, SqlBenchmark
from basket_analytics.storage.store import BasketStore

SYNTHETIC_QUANTITY = 1
"""Quantity of every synthetic basket line; quantities play no part in any experiment."""

NO_SOURCE_MD5 = "0" * 32
"""``import_runs.source_md5`` of a synthetic import, which has no source file."""

BASKETS_TABLE = "baskets"
NO_DATA = "There is no basket data to benchmark: import the dataset first."


@dataclass(frozen=True)
class ScaleResult:
    """The database experiments and the in-memory graph at one scale.

    Attributes:
        scale: Multiple of the real basket-size distribution.
        baskets: Number of synthetic baskets.
        lookups: Each lookup of :data:`~basket_analytics.storage.sql_benchmark.LOOKUPS` with
            and without its index.
        sql: The self-join Q08.
        read_seconds: Best time of reading every basket's items from the database, as
            :class:`~basket_analytics.analytics.algorithm_service.AlgorithmService` does
            before it builds its graph.
        graph: Building the graph from baskets already in memory and taking its k heaviest
            pairs.
        pair_plan: The query plan of Q08 at this scale, its steps joined by ``"; "``.
    """

    scale: int
    baskets: int
    lookups: tuple[LookupTiming, ...]
    sql: PairQueryTiming
    read_seconds: float
    graph: PairRankingTiming
    pair_plan: str

    @property
    def agrees(self) -> bool:
        """Whether the SQL and the graph found the same number of pairs and the same top k."""
        graph_top = tuple((edge.first, edge.second, edge.weight) for edge in self.graph.top)
        return self.sql.pairs == self.graph.edges and self.sql.top == graph_top


@dataclass(frozen=True)
class BenchmarkReport:
    """Everything one benchmark run measured, with the settings it ran with."""

    settings: BenchmarkSettings
    graph_build: tuple[GraphBuildTiming, ...]
    top_k: tuple[TopKTiming, ...]
    scales: tuple[ScaleResult, ...]


@dataclass(frozen=True)
class _RealData:
    """What the synthetic data copy from the real baskets."""

    sizes: Mapping[int, int]
    items: tuple[str, ...]
    weights: tuple[int, ...]
    """Baskets holding each item, in the order of ``items``."""
    keys: tuple[tuple[int, date], ...]


class BenchmarkService:
    """Runs the timing experiments on data shaped like the stored baskets."""

    def __init__(self, repository: BasketRepository, settings: BenchmarkSettings) -> None:
        """Create the service.

        Args:
            repository: Source of the real baskets.
            settings: Scales, candidate counts, k, repeats and seed.
        """
        self._repository = repository
        self._settings = settings

    def require_data(self) -> None:
        """Fail at once if there is nothing to benchmark, before any slow work starts.

        Raises:
            NoDataError: If no data have been imported, or the database holds no basket.
        """
        if self._repository.table_counts().get(BASKETS_TABLE, 0) == 0:
            raise NoDataError(NO_DATA)

    def run(self, workspace: Path | None = None) -> BenchmarkReport:
        """Run every experiment once.

        Args:
            workspace: Directory for the temporary databases, left as it was found; a new
                temporary directory if omitted.

        Raises:
            NoDataError: If there is no basket data.
            StorageError: If a database cannot be read or written.
            InvalidInputError: If a setting is out of range.
        """
        real = self._read_real_data()
        settings = self._settings
        graph_build = time_graph_build(
            real.sizes,
            real.items,
            settings.scales,
            seed=settings.seed,
            repeats=settings.repeats,
            weights=real.weights,
        )
        top_k = time_top_k(
            settings.candidate_counts, settings.top_k, seed=settings.seed, repeats=settings.repeats
        )
        with _workspace(workspace) as directory:
            scales = tuple(self._time_scale(real, scale, directory) for scale in settings.scales)
        return BenchmarkReport(settings, tuple(graph_build), tuple(top_k), scales)

    def _read_real_data(self) -> _RealData:
        baskets = list(self._repository.iter_baskets())
        if not baskets:
            raise NoDataError(NO_DATA)
        frequencies = Counter(item for basket in baskets for item in basket.items)
        items = tuple(sorted(frequencies))
        return _RealData(
            sizes=dict(Counter(len(basket.items) for basket in baskets)),
            items=items,
            weights=tuple(frequencies[item] for item in items),
            keys=tuple(sorted((basket.member_id, basket.basket_date) for basket in baskets)),
        )

    def _time_scale(self, real: _RealData, scale: int, directory: Path) -> ScaleResult:
        settings = self._settings
        rng = random.Random(settings.seed)  # noqa: S311 - synthetic benchmark data, not cryptography
        baskets = synthetic_baskets(real.sizes, real.items, scale, rng, real.weights)
        rng.shuffle(baskets)
        path = directory / f"benchmark_scale_{scale}.db"
        try:
            database = _import_synthetic(path, _synthetic_frame(baskets, real.keys), scale)
            sql = SqlBenchmark(database, settings.repeats)
            lookups = tuple(sql.time_lookups())
            pairs = sql.time_pair_query(settings.top_k)
            pair_plan = sql.explain_pair_query(settings.top_k)
            read_seconds = _time_basket_read(BasketRepository(database), settings.repeats)
        finally:
            path.unlink(missing_ok=True)
        graph = time_pair_ranking(baskets, settings.top_k, repeats=settings.repeats)
        return ScaleResult(scale, len(baskets), lookups, pairs, read_seconds, graph, pair_plan)


def _time_basket_read(store: BasketStore, repeats: int) -> float:
    """Best time of reading every basket's items from ``store`` into a tuple.

    The same read as :class:`~basket_analytics.analytics.algorithm_service.AlgorithmService`
    makes before it builds the basket-level graph.
    """
    times: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        tuple(basket.items for basket in store.iter_baskets())
        times.append(time.perf_counter() - start)
    return min(times)


@contextmanager
def _workspace(directory: Path | None) -> Generator[Path, None, None]:
    """Yield ``directory``, or a new temporary directory removed afterwards."""
    if directory is not None:
        yield directory
        return
    with tempfile.TemporaryDirectory() as temporary:
        yield Path(temporary)


def _synthetic_frame(
    baskets: Sequence[Sequence[str]], keys: Sequence[tuple[int, date]]
) -> pd.DataFrame:
    """Cleaned basket lines for ``baskets``, keyed as described in the module docstring."""
    offset = max(member for member, _ in keys) + 1
    lines: list[tuple[str, int, str, str, int]] = []
    for index, items in enumerate(baskets):
        real_member, day = keys[index % len(keys)]
        member = real_member + (index // len(keys)) * offset
        text = day.isoformat()
        key = f"{member}{BASKET_KEY_SEPARATOR}{text}"
        lines.extend((key, member, text, item, SYNTHETIC_QUANTITY) for item in items)
    return pd.DataFrame(lines, columns=list(CLEAN_COLUMNS))


def _import_synthetic(path: Path, frame: pd.DataFrame, scale: int) -> DatabaseManager:
    """Create a database at ``path`` holding ``frame``, through the normal import."""
    database = DatabaseManager(path)
    database.create_schema()
    run_info = ImportRunInfo(
        source_file=f"synthetic data with {scale} times as many baskets as the real data",
        source_md5=NO_SOURCE_MD5,
        imported_at=datetime.now(UTC),
        raw_rows=len(frame),
        rejected_rows=0,
        merged_duplicates=0,
        basket_lines=len(frame),
    )
    BasketRepository(database).replace_all(frame, run_info)
    return database
