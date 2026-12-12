"""Charts CH-1 to CH-7 for the dashboard and the report (FR-6.9, FR-6.10).

:class:`VisualisationService` turns the statistics of
:class:`~basket_analytics.analytics.basket_analytics.BasketAnalytics` and the graph of
:class:`~basket_analytics.analytics.algorithm_service.AlgorithmService` into matplotlib
figures. The dashboard shows the returned ``Figure`` objects and the ``charts`` command saves
the same objects as PNG files, so one code path serves both.

Every chart has a title and two axis labels, describes what customers bought (never sales or
revenue, which the data do not contain), and shows a "no data" message instead of raising when
there is nothing to draw. The style is defined once in
:mod:`basket_analytics.visualisation.style`.
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

import math
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from types import MappingProxyType

import pandas as pd
from matplotlib.axes import Axes
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from basket_analytics.algorithms.graph import require_min_weight
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.config import AnalyticsSettings
from basket_analytics.visualisation.network import (
    NETWORK_HEIGHT_CM,
    NETWORK_WIDTH_CM,
    draw_network,
)
from basket_analytics.visualisation.null_model import (
    NULL_MODEL_HEIGHT_CM,
    SHUFFLES_AXIS,
    draw_observed_vs_shuffled,
)
from basket_analytics.visualisation.style import (
    BAR_WIDTH,
    DATA_COLOUR,
    FIGURE_WIDTH_CM,
    LABEL_PADDING,
    LINE_WIDTH,
    MARKER_SIZE,
    NOTE_SIZE,
    TEXT_COLOUR,
    VALUE_HEADROOM,
    message_chart,
    new_chart,
    save_figure,
    short_label,
    show_message,
    thousands,
)

CHART_FILES: Mapping[str, str] = MappingProxyType(
    {
        "CH-1": "ch1_top_items.png",
        "CH-2": "ch2_monthly_baskets.png",
        "CH-3": "ch3_basket_sizes.png",
        "CH-4": "ch4_top_members.png",
        "CH-5": "ch5_cooccurrence_network.png",
        "CH-6": "ch6_weekday_baskets.png",
        "CH-7": "ch7_observed_vs_shuffled.png",
    }
)
"""File name of each chart, written by :meth:`VisualisationService.save_all`."""

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
"""Day names in ``date.weekday()`` order, fixed in English rather than taken from the locale."""

MONTH_TICKS = (3, 6)
"""Fewest and most date ticks on the monthly chart, so that the labels never collide."""

BASKETS_AXIS = "Baskets"
NO_VALIDATION_MESSAGE = (
    "No data to show: no association validation\nfor the current data. Run `validate` first."
)


class VisualisationService:
    """Draws every chart, CH-1 to CH-7, as a matplotlib ``Figure`` and saves them as PNG files."""

    def __init__(
        self, analytics: BasketAnalytics, algorithms: AlgorithmService, settings: AnalyticsSettings
    ) -> None:
        """Create the service.

        Args:
            analytics: Source of the statistics tables (CH-1 to CH-4, CH-6).
            algorithms: Source of the co-occurrence graph (CH-5).
            settings: Defaults: ``default_top_n`` for CH-1 and CH-4, ``network_min_weight``
                for CH-5.
        """
        self._analytics = analytics
        self._algorithms = algorithms
        self._settings = settings

    def top_items(self, n: int | None = None) -> Figure:
        """CH-1: the ``n`` items bought in the most units, as horizontal bars, best at the top.

        Raises:
            InvalidInputError: If ``n`` is less than 1.
        """
        count = self._settings.default_top_n if n is None else n
        frame = self._analytics.top_items(count)
        figure, axes = new_chart(f"Top {count} items by units bought", "Units bought", "Item", "x")
        if frame.empty:
            show_message(axes)
            return figure
        names = [short_label(str(item)) for item in frame["item"]]
        _horizontal_bars(axes, names, _whole(frame["units"]))
        return figure

    def monthly_baskets(self) -> Figure:
        """CH-2: the number of baskets in each month, as a line from zero.

        A month without baskets between the first and the last counts as 0, so that the line
        does not run straight across it.
        """
        frame = self._analytics.monthly_baskets()
        figure, axes = new_chart("Baskets per month", "Month", BASKETS_AXIS)
        if frame.empty:
            show_message(axes)
            return figure
        counts = dict(zip(frame["month"].astype(str), _whole(frame["baskets"]), strict=True))
        months = _every_month(min(counts), max(counts))
        baskets = [counts.get(f"{month:%Y-%m}", 0) for month in months]
        axes.plot(
            # As an array of datetime64: matplotlib draws it on the same date axis as the
            # dates, and its type stubs accept arrays as data but not lists of dates.
            pd.DatetimeIndex(months).to_numpy(),
            baskets,
            color=DATA_COLOUR,
            linewidth=LINE_WIDTH,
            marker="o",
            markersize=MARKER_SIZE,
        )
        locator = AutoDateLocator(minticks=MONTH_TICKS[0], maxticks=MONTH_TICKS[1])
        axes.xaxis.set_major_locator(locator)
        axes.xaxis.set_major_formatter(ConciseDateFormatter(locator))
        axes.set_ylim(0, max(baskets) * VALUE_HEADROOM)
        thousands(axes.yaxis)
        _label_extremes(axes, months, baskets)
        return figure

    def basket_sizes(self) -> Figure:
        """CH-3: how many baskets hold each number of distinct items, as vertical bars."""
        frame = self._analytics.basket_sizes()
        figure, axes = new_chart(
            "Basket size distribution", "Distinct items in the basket", BASKETS_AXIS
        )
        if frame.empty:
            show_message(axes)
            return figure
        sizes = _whole(frame["basket_size"])
        _vertical_bars(axes, sizes, _whole(frame["baskets"]))
        axes.set_xticks(range(min(sizes), max(sizes) + 1))
        return figure

    def top_members(self, n: int | None = None) -> Figure:
        """CH-4: the ``n`` members with the most baskets, as horizontal bars, most at the top.

        Raises:
            InvalidInputError: If ``n`` is less than 1.
        """
        count = self._settings.default_top_n if n is None else n
        frame = self._analytics.top_members(count)
        figure, axes = new_chart(
            f"Top {count} members by baskets", "Baskets (shopping trips)", "Member", "x"
        )
        if frame.empty:
            show_message(axes)
            return figure
        labels = [f"Member {member}" for member in frame["member_id"]]
        _horizontal_bars(axes, labels, _whole(frame["baskets"]))
        axes.xaxis.set_major_locator(MaxNLocator(integer=True))
        return figure

    def cooccurrence_network(self, min_weight: int | None = None) -> Figure:
        """CH-5: items bought together in at least ``min_weight`` baskets, on a circle.

        Args:
            min_weight: Smallest number of shared baskets an edge needs to be drawn, at least
                1; ``None`` for ``network_min_weight`` from the configuration.

        Raises:
            InvalidInputError: If ``min_weight`` is below 1, before the data are read.
        """
        threshold = self._settings.network_min_weight if min_weight is None else min_weight
        require_min_weight(threshold, "min_weight")
        # top_pairs keeps at most k edges; a graph of V items has at most C(V, 2) edges.
        every_edge = math.comb(self._analytics.summary().items, 2)
        edges = self._algorithms.top_pairs(every_edge, threshold)
        figure, axes = new_chart(
            f"Items bought together in ≥ {threshold} baskets",
            "Line width ∝ baskets containing both items",
            "Items A to Z, clockwise from the top",
            grid="",
            size_cm=(NETWORK_WIDTH_CM, NETWORK_HEIGHT_CM),
        )
        if not edges:
            show_message(
                axes,
                f"No data to show: no pair of items is\nbought together in ≥ {threshold} baskets",
            )
            return figure
        draw_network(figure, axes, edges)
        return figure

    def weekday_baskets(self) -> Figure:
        """CH-6: the number of baskets on each day of the week, Monday first."""
        frame = self._analytics.daily_baskets()
        figure, axes = new_chart("Baskets by day of the week", "Day of the week", BASKETS_AXIS)
        if frame.empty:
            show_message(axes)
            return figure
        totals = [0] * len(WEEKDAYS)
        for day, baskets in zip(frame["day"], _whole(frame["baskets"]), strict=True):
            totals[date.fromisoformat(str(day)).weekday()] += baskets
        positions = list(range(len(WEEKDAYS)))
        _vertical_bars(axes, positions, totals)
        axes.set_xticks(positions, WEEKDAYS)
        return figure

    def observed_vs_shuffled(
        self, validation: ValidationResult | None, scope: Scope = Scope.BASKET
    ) -> Figure:
        """CH-7: each global indicator over the shuffles, with the real value marked.

        Args:
            validation: A result of the permutation null model, computed now or loaded from
                the validation store; ``None`` gives a figure asking for one.
            scope: The scope the result was computed at.
        """
        if validation is None:
            return message_chart(
                "Real data against shuffled data",
                "Indicator value",
                SHUFFLES_AXIS,
                NO_VALIDATION_MESSAGE,
                (FIGURE_WIDTH_CM, NULL_MODEL_HEIGHT_CM),
            )
        return draw_observed_vs_shuffled(validation, scope)

    @staticmethod
    def save(figure: Figure, path: Path) -> Path:
        """Save ``figure`` as a PNG file at the chart resolution, creating parent directories.

        Returns:
            ``path``.

        Raises:
            ExportError: If the file cannot be written.
        """
        return save_figure(figure, path)

    def save_all(
        self, directory: Path, validation: ValidationResult | None = None
    ) -> dict[str, Path]:
        """Save every chart into ``directory`` under the names in :data:`CHART_FILES`.

        Args:
            directory: Target directory; created if missing.
            validation: The basket-level null-model result for CH-7. Without one CH-7 is not
                drawn, and a CH-7 file already in ``directory`` is left as it is rather than
                replaced by a chart that only says a result is missing.

        Returns:
            Each chart identifier (``"CH-1"`` to ``"CH-7"``) mapped to the file written.

        Raises:
            ExportError: If a file cannot be written.
        """
        builders: dict[str, Callable[[], Figure]] = {
            "CH-1": self.top_items,
            "CH-2": self.monthly_baskets,
            "CH-3": self.basket_sizes,
            "CH-4": self.top_members,
            "CH-5": self.cooccurrence_network,
            "CH-6": self.weekday_baskets,
        }
        if validation is not None:
            builders["CH-7"] = lambda: draw_observed_vs_shuffled(validation, Scope.BASKET)
        return {
            chart: save_figure(build(), directory / CHART_FILES[chart])
            for chart, build in builders.items()
        }


def _every_month(first: str, last: str) -> list[date]:
    """The first day of each month from ``first`` to ``last`` (``YYYY-MM``), both included."""
    return [period.start_time.date() for period in pd.period_range(first, last, freq="M")]


def _whole(column: pd.Series) -> list[int]:
    """Convert a column of whole numbers to Python integers."""
    return [int(value) for value in column]


def _horizontal_bars(axes: Axes, labels: Sequence[str], values: Sequence[int]) -> None:
    """Bars from the left, the first at the top, each labelled with its value."""
    positions = list(range(len(labels)))
    bars = axes.barh(positions, values, height=BAR_WIDTH, color=DATA_COLOUR)
    axes.set_yticks(positions, labels)
    axes.invert_yaxis()
    axes.set_xlim(0, max(values) * VALUE_HEADROOM)
    thousands(axes.xaxis)
    axes.bar_label(
        bars, fmt="{:,.0f}", padding=LABEL_PADDING, fontsize=NOTE_SIZE, color=TEXT_COLOUR
    )


def _vertical_bars(axes: Axes, positions: Sequence[int], values: Sequence[int]) -> None:
    """Bars from zero at the given positions, each labelled with its value."""
    bars = axes.bar(positions, values, width=BAR_WIDTH, color=DATA_COLOUR)
    axes.set_ylim(0, max(*values, 1) * VALUE_HEADROOM)
    thousands(axes.yaxis)
    axes.bar_label(
        bars, fmt="{:,.0f}", padding=LABEL_PADDING, fontsize=NOTE_SIZE, color=TEXT_COLOUR
    )


def _label_extremes(axes: Axes, months: Sequence[date], baskets: Sequence[int]) -> None:
    """Write the value above the busiest month and below the quietest (first of any ties)."""
    highest = baskets.index(max(baskets))
    lowest = baskets.index(min(baskets))
    marks = [(highest, LABEL_PADDING, "bottom")]
    if lowest != highest:
        marks.append((lowest, -LABEL_PADDING, "top"))
    for index, offset, vertical in marks:
        axes.annotate(
            f"{baskets[index]:,}",
            (months[index], baskets[index]),
            xytext=(0, offset),
            textcoords="offset points",
            ha="center",
            va=vertical,
            fontsize=NOTE_SIZE,
            color=TEXT_COLOUR,
        )
