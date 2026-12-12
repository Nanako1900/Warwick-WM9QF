"""The two charts of the ``benchmark`` subcommand (FR-5.6, FR-3.14).

They draw a :class:`~basket_analytics.analytics.benchmark_service.BenchmarkReport` and are saved
under ``<evidence_dir>/algorithms/`` for the report's appendix; they are not among the charts
CH-1 to CH-7 that the ``charts`` subcommand and the dashboard show.

- :func:`graph_vs_sql_chart`: seconds against the number of baskets for building the graph,
  for building it from baskets already in memory and ranking the top k pairs, for the same
  after reading the baskets from the database, and for the SQL self-join Q08 that answers the
  same question from the tables. Linear axes from zero, so linear growth is a straight line
  through the origin.
- :func:`heap_vs_sort_chart`: the bounded heap against a full sort, time above and peak memory
  below, against the number of candidates, once for each order of the candidates (random, and
  ascending, the heap's worst case). Both axes are logarithmic because the candidates span four
  orders of magnitude.

The in-memory methods are drawn in the data colour and the method they are compared with in
the comparison colour, and every series also has its own line style and marker, so no series
is told apart by colour alone (visualisation/style.py).
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

from collections.abc import Sequence
from dataclasses import dataclass

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from basket_analytics.algorithms.benchmark import ASCENDING_ORDER, RANDOM_ORDER, TopKTiming
from basket_analytics.analytics.benchmark_service import BenchmarkReport
from basket_analytics.visualisation.style import (
    COMPARISON_COLOUR,
    DATA_COLOUR,
    LINE_WIDTH,
    MARKER_SIZE,
    NOTE_SIZE,
    TEXT_COLOUR,
    TITLE_SIZE,
    new_chart,
    new_figure,
    show_message,
    style_axes,
    thousands,
)

HEAP_VS_SORT_HEIGHT_CM = 11.0
"""Printed height of the heap-versus-sort chart: two panels stacked at the 8 cm print width,
with the legend of its four series below them."""

LEGEND_BELOW = "outside lower center"
"""Where the heap-versus-sort legend goes: under both panels, where it covers no line."""

LEGEND_COLUMNS = 2

BASKET_TICK_INTERVALS = 4
"""Most intervals between ticks on the baskets axis, so six-digit tick labels never collide."""

CANDIDATES_AXIS = "Candidates n (log scale)"
LEGEND_LOCATION = "upper left"


@dataclass(frozen=True)
class LineLook:
    """How one series is drawn: colour, line style and marker."""

    colour: str
    linestyle: str
    marker: str


GRAPH_BUILD_LOOK = LineLook(DATA_COLOUR, "-", "o")
GRAPH_RANKING_LOOK = LineLook(DATA_COLOUR, "--", "s")
GRAPH_WITH_READ_LOOK = LineLook(DATA_COLOUR, "-.", "D")
SQL_LOOK = LineLook(COMPARISON_COLOUR, ":", "^")
HEAP_LOOK = LineLook(DATA_COLOUR, "-", "o")
SORT_LOOK = LineLook(COMPARISON_COLOUR, "--", "s")
HEAP_ASCENDING_LOOK = LineLook(DATA_COLOUR, "-.", "D")
SORT_ASCENDING_LOOK = LineLook(COMPARISON_COLOUR, ":", "^")
ORDER_LOOKS = {
    RANDOM_ORDER: (HEAP_LOOK, SORT_LOOK),
    ASCENDING_ORDER: (HEAP_ASCENDING_LOOK, SORT_ASCENDING_LOOK),
}
"""The heap's and the sort's look for each order of the candidates."""


def graph_vs_sql_chart(report: BenchmarkReport) -> Figure:
    """Seconds against baskets: the graph build, the graph with its top k, and Q08.

    The graph with its top k is drawn twice: from baskets already in memory, and with the time
    to read them from the database added, which is what Q08, starting from the tables, saves.
    """
    k, repeats = report.settings.top_k, report.settings.repeats
    figure, axes = new_chart(
        f"Top {k} item pairs: graph vs SQL", "Baskets", f"Seconds (best of {repeats} runs)"
    )
    if not report.graph_build and not report.scales:
        show_message(axes)
        return figure
    builds, scales = report.graph_build, report.scales
    _plot(
        axes,
        [row.baskets for row in builds],
        [row.seconds for row in builds],
        "Graph: build",
        GRAPH_BUILD_LOOK,
    )
    sizes = [row.baskets for row in scales]
    _plot(
        axes,
        sizes,
        [row.graph.seconds for row in scales],
        f"Graph: build, top {k} (in memory)",
        GRAPH_RANKING_LOOK,
    )
    _plot(
        axes,
        sizes,
        [row.read_seconds + row.graph.seconds for row in scales],
        f"Graph: read from database, build, top {k}",
        GRAPH_WITH_READ_LOOK,
    )
    _plot(axes, sizes, [row.sql.seconds for row in scales], f"SQL: Q08 top {k}", SQL_LOOK)
    axes.set_xlim(left=0)
    axes.set_ylim(bottom=0)
    axes.xaxis.set_major_locator(MaxNLocator(BASKET_TICK_INTERVALS))
    thousands(axes.xaxis)
    _legend(axes)
    return figure


def heap_vs_sort_chart(report: BenchmarkReport) -> Figure:
    """Time and peak memory of the bounded heap and of a full sort, against candidates."""
    k, repeats = report.settings.top_k, report.settings.repeats
    figure = new_figure(HEAP_VS_SORT_HEIGHT_CM)
    figure.suptitle(
        f"Top {k} of n: bounded heap vs full sort",
        fontsize=TITLE_SIZE,
        color=TEXT_COLOUR,
    )
    time_axes = figure.add_subplot(2, 1, 1)
    memory_axes = figure.add_subplot(2, 1, 2)
    style_axes(time_axes, f"Time (best of {repeats} runs)", CANDIDATES_AXIS, "Seconds (log)")
    style_axes(memory_axes, "Peak memory allocated", CANDIDATES_AXIS, "Bytes (log)")
    rows = report.top_k
    if not rows:
        show_message(time_axes)
        show_message(memory_axes)
        return figure
    for order in dict.fromkeys(row.order for row in rows):
        _plot_order(time_axes, memory_axes, order, [row for row in rows if row.order == order])
    for axes in (time_axes, memory_axes):
        axes.set_xscale("log")
        axes.set_yscale("log")
    handles, labels = time_axes.get_legend_handles_labels()
    figure.legend(
        handles,
        labels,
        loc=LEGEND_BELOW,
        ncols=LEGEND_COLUMNS,
        fontsize=NOTE_SIZE,
        frameon=False,
        labelcolor=TEXT_COLOUR,
    )
    return figure


def _plot_order(time_axes: Axes, memory_axes: Axes, order: str, rows: Sequence[TopKTiming]) -> None:
    """The heap and the sort with the candidates in one order, in both panels."""
    heap_look, sort_look = ORDER_LOOKS.get(order, (HEAP_LOOK, SORT_LOOK))
    counts = [row.candidates for row in rows]
    heap, sort = f"Heap, {order} order", f"Sort, {order} order"
    _plot(time_axes, counts, [row.heap_seconds for row in rows], heap, heap_look)
    _plot(time_axes, counts, [row.sort_seconds for row in rows], sort, sort_look)
    _plot(memory_axes, counts, [row.heap_peak_bytes for row in rows], heap, heap_look)
    _plot(memory_axes, counts, [row.sort_peak_bytes for row in rows], sort, sort_look)


def _plot(axes: Axes, x: Sequence[float], y: Sequence[float], label: str, look: LineLook) -> None:
    axes.plot(
        x,
        y,
        label=label,
        color=look.colour,
        linestyle=look.linestyle,
        marker=look.marker,
        linewidth=LINE_WIDTH,
        markersize=MARKER_SIZE,
    )


def _legend(axes: Axes) -> None:
    axes.legend(loc=LEGEND_LOCATION, fontsize=NOTE_SIZE, frameon=False, labelcolor=TEXT_COLOUR)
