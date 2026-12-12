"""Ranking metrics for related-item recommendations (FR-5.9).

Each metric is a subclass of :class:`RankingMetric` with a single method, ``score``. The
recommendation algorithm only calls ``metric.score(...)``, so a new metric (for example
Jaccard) is one new subclass and one entry in :data:`METRICS`, and needs no change to the
algorithm, the services, the configuration check or the dashboard, which all take the names
from :func:`metric_names`. The SQL query Q09 orders by the three metrics its own SQL
implements (``Q09_METRICS`` in ``storage/queries.py``).

Arguments of ``score``, all counts of baskets (``x`` is the item asked about, ``y`` the
candidate):

- ``together``: baskets containing both x and y;
- ``baskets_x`` and ``baskets_y``: baskets containing x, and y;
- ``total``: all baskets (N).

As produced by the co-occurrence graph, ``baskets_x``, ``baskets_y`` and ``total`` are at least
1 and ``together`` is at most ``min(baskets_x, baskets_y)``.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from types import MappingProxyType

from basket_analytics.exceptions import InvalidInputError


class RankingMetric(ABC):
    """Scores a candidate item y for an item x; a higher score ranks first."""

    @abstractmethod
    def score(self, together: int, baskets_x: int, baskets_y: int, total: int) -> float:
        """Return the candidate's score from the four basket counts described above."""


class CountMetric(RankingMetric):
    """Number of baskets that contain both items. Favours popular items."""

    def score(
        self,
        together: int,
        baskets_x: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
        baskets_y: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
        total: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
    ) -> float:
        """Return ``together``."""
        return float(together)


class ConfidenceMetric(RankingMetric):
    """Share of the baskets containing x that also contain y: ``together / baskets_x``."""

    def score(
        self,
        together: int,
        baskets_x: int,
        baskets_y: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
        total: int,  # noqa: ARG002 - the signature is fixed by RankingMetric
    ) -> float:
        """Return ``together / baskets_x``."""
        return together / baskets_x


class LiftMetric(RankingMetric):
    """Observed co-occurrence over what independence predicts.

    ``together * total / (baskets_x * baskets_y)``: 1 means independent, above 1 bought
    together more often than chance. Unstable for rare items.
    """

    def score(self, together: int, baskets_x: int, baskets_y: int, total: int) -> float:
        """Return ``together * total / (baskets_x * baskets_y)``."""
        return together * total / (baskets_x * baskets_y)


METRICS: Mapping[str, type[RankingMetric]] = MappingProxyType(
    {"count": CountMetric, "confidence": ConfidenceMetric, "lift": LiftMetric}
)
"""Every ranking metric by the name the configuration and the dashboard use for it: the one
place a metric is registered."""


def metric_names() -> tuple[str, ...]:
    """The names of the registered metrics, in the order of :data:`METRICS`.

    Read from the registry on every call, so every caller offers what is registered.
    """
    return tuple(METRICS)


def metric_by_name(name: str) -> RankingMetric:
    """Return a new metric object for a configuration name.

    Args:
        name: One of :func:`metric_names`; the match is exact.

    Raises:
        InvalidInputError: If the name is not one of :func:`metric_names`.
    """
    metric_type = METRICS.get(name)
    if metric_type is None:
        raise InvalidInputError(
            f"Ranking metric must be one of {', '.join(metric_names())}, got {name!r}."
        )
    return metric_type()
