"""Tests for the two charts of the ``benchmark`` subcommand (FR-5.6, FR-3.14).

The report is built by hand, so each chart is checked against known numbers without running
any experiment. Every series must differ from the others in line style and marker, not only in
colour (visualisation/style.py).
"""

import ast
import itertools
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from matplotlib.axes import Axes
from matplotlib.colors import same_color
from matplotlib.figure import Figure
from matplotlib.text import Text
from matplotlib.transforms import Bbox

from basket_analytics.algorithms.benchmark import (
    ASCENDING_ORDER,
    CANDIDATE_ORDERS,
    RANDOM_ORDER,
    GraphBuildTiming,
    PairRankingTiming,
    TopKTiming,
)
from basket_analytics.algorithms.graph import Edge
from basket_analytics.analytics.benchmark_service import BenchmarkReport, ScaleResult
from basket_analytics.config import BenchmarkSettings
from basket_analytics.storage.sql_benchmark import LookupTiming, PairQueryTiming
from basket_analytics.visualisation import benchmark_charts, style
from basket_analytics.visualisation.benchmark_charts import graph_vs_sql_chart, heap_vs_sort_chart

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FIT_TOLERANCE_INCHES = 0.01
POINTS_PER_INCH = 72
MIN_TICK_LABEL_GAP_POINTS = 3.0
"""Smallest space between two tick labels, about half the tick font size, so none run together."""
SETTINGS = BenchmarkSettings(
    scales=(1, 2), candidate_counts=(100, 1_000), top_k=1, repeats=3, seed=1
)


def scale_result(
    scale: int, sql_seconds: float, graph_seconds: float, read_seconds: float = 0.0
) -> ScaleResult:
    lookup = LookupTiming(
        "member", "1", 6 * scale, 0.001, 0.002, "SEARCH b USING INDEX i", "SCAN b"
    )
    return ScaleResult(
        scale=scale,
        baskets=4 * scale,
        lookups=(lookup,),
        sql=PairQueryTiming(11 * scale, 8, (("bread", "milk", 3 * scale),), sql_seconds),
        read_seconds=read_seconds,
        graph=PairRankingTiming(4 * scale, 8, (Edge("bread", "milk", 3 * scale),), graph_seconds),
        pair_plan="SCAN a; SEARCH b USING PRIMARY KEY (basket_id=?)",
    )


REPORT = BenchmarkReport(
    settings=SETTINGS,
    graph_build=(GraphBuildTiming(1, 4, 9, 0.010), GraphBuildTiming(2, 8, 18, 0.020)),
    top_k=(
        TopKTiming(RANDOM_ORDER, 100, 1, 0.001, 0.002, 500, 4_000),
        TopKTiming(RANDOM_ORDER, 1_000, 1, 0.003, 0.030, 500, 40_000),
        TopKTiming(ASCENDING_ORDER, 100, 1, 0.004, 0.001, 520, 4_000),
        TopKTiming(ASCENDING_ORDER, 1_000, 1, 0.040, 0.010, 520, 40_000),
    ),
    scales=(scale_result(1, 0.050, 0.012, 0.030), scale_result(2, 0.110, 0.025, 0.061)),
)
EMPTY = BenchmarkReport(SETTINGS, graph_build=(), top_k=(), scales=())

REAL_SCALES = (1, 2, 4, 8)
REAL_COUNTS = (100, 1_000, 10_000, 100_000, 1_000_000)
REAL_SIZED = BenchmarkReport(
    settings=BenchmarkSettings(),
    graph_build=tuple(GraphBuildTiming(s, 14_963 * s, 37_686 * s, 0.010 * s) for s in REAL_SCALES),
    top_k=tuple(
        TopKTiming(order, n, 10, n * 1e-7, n * 4e-7, 500, 100 * n)
        for order in CANDIDATE_ORDERS
        for n in REAL_COUNTS
    ),
    scales=tuple(
        replace(scale_result(s, 0.020 * s, 0.012 * s, 0.060 * s), baskets=14_963 * s)
        for s in REAL_SCALES
    ),
)
"""The magnitudes of the real data: 14,963 baskets at scale 1, k = 10, up to 10^6 candidates."""

Chart = Callable[[BenchmarkReport], Figure]
CHARTS: list[Chart] = [graph_vs_sql_chart, heap_vs_sort_chart]


def texts_of(figure: Figure) -> list[str]:
    return [artist.get_text() for artist in figure.findobj(Text) if artist.get_text()]


def assert_labelled(figure: Figure) -> None:
    assert (figure.get_suptitle() or figure.axes[0].get_title()).strip()
    for axes in figure.axes:
        assert axes.get_title().strip() or figure.get_suptitle().strip()
        assert axes.get_xlabel().strip()
        assert axes.get_ylabel().strip()


def shows_no_data(figure: Figure) -> bool:
    return any(style.NO_DATA_MESSAGE in text for text in texts_of(figure))


def series(axes: Axes) -> list[tuple[list[float], list[float]]]:
    """Each line's x and y values as plain numbers."""
    return [
        (
            [float(value) for value in np.asarray(line.get_xdata())],
            [float(value) for value in np.asarray(line.get_ydata())],
        )
        for line in axes.get_lines()
    ]


def legend_labels(axes: Axes) -> list[str]:
    legend = axes.get_legend()
    assert legend is not None
    return [text.get_text() for text in legend.get_texts()]


def test_graph_vs_sql_draws_four_series_against_the_number_of_baskets():
    figure = graph_vs_sql_chart(REPORT)

    [axes] = figure.axes
    assert_labelled(figure)
    assert not shows_no_data(figure)
    assert series(axes) == [
        ([4, 8], [0.010, 0.020]),  # building the graph (graph_build)
        ([4, 8], [0.012, 0.025]),  # building it from baskets in memory and ranking the top k
        ([4, 8], [0.030 + 0.012, 0.061 + 0.025]),  # the same after reading the baskets
        ([4, 8], [0.050, 0.110]),  # the SQL self-join Q08 (scales[].sql)
    ]
    lines = axes.get_lines()
    assert len({line.get_linestyle() for line in lines}) == 4
    assert len({str(line.get_marker()) for line in lines}) == 4
    labels = legend_labels(axes)
    assert labels == [str(line.get_label()) for line in lines]
    assert "in memory" in labels[1]
    assert "read from database" in labels[2]
    assert "Q08" in labels[3]


def test_heap_vs_sort_draws_each_method_in_each_order_in_a_time_and_a_memory_panel():
    figure = heap_vs_sort_chart(REPORT)

    time_axes, memory_axes = figure.axes
    assert_labelled(figure)
    assert not shows_no_data(figure)
    counts = [100, 1_000]
    assert series(time_axes) == [
        (counts, [0.001, 0.003]),
        (counts, [0.002, 0.030]),
        (counts, [0.004, 0.040]),
        (counts, [0.001, 0.010]),
    ]
    assert series(memory_axes) == [
        (counts, [500, 500]),
        (counts, [4_000, 40_000]),
        (counts, [520, 520]),
        (counts, [4_000, 40_000]),
    ]
    for axes in figure.axes:
        assert (axes.get_xscale(), axes.get_yscale()) == ("log", "log")
        assert len({line.get_linestyle() for line in axes.get_lines()}) == 4
        assert len({str(line.get_marker()) for line in axes.get_lines()}) == 4
    [legend] = figure.legends  # one legend below both panels, where it covers no line
    assert [text.get_text() for text in legend.get_texts()] == [
        "Heap, random order",
        "Sort, random order",
        "Heap, ascending order",
        "Sort, ascending order",
    ]


def test_the_compared_method_is_drawn_in_the_comparison_colour():
    sql_line = graph_vs_sql_chart(REPORT).axes[0].get_lines()[3]
    sort_lines = [
        line for axes in heap_vs_sort_chart(REPORT).axes for line in axes.get_lines()[1::2]
    ]

    for line in [sql_line, *sort_lines]:
        assert same_color(line.get_color(), style.COMPARISON_COLOUR)
    # OBSERVED_COLOUR means "the real data against the shuffles" (CH-7) and nothing else.
    tree = ast.parse(Path(benchmark_charts.__file__).read_text(encoding="utf-8"))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    assert "OBSERVED_COLOUR" not in names


@pytest.mark.parametrize("chart", CHARTS)
def test_benchmark_charts_save_as_png_at_the_print_width(chart: Chart, tmp_path: Path):
    figure = chart(REPORT)

    saved = style.save_figure(figure, tmp_path / "chart.png")

    assert saved.read_bytes().startswith(PNG_SIGNATURE)
    assert figure.get_size_inches()[0] == pytest.approx(style.FIGURE_WIDTH_CM / style.CM_PER_INCH)


def drawn_x_tick_labels(axes: Axes) -> list[Bbox]:
    """Extents of the x tick labels inside the axis limits, the only ones matplotlib draws."""
    low, high = sorted(axes.get_xlim())
    return [
        label.get_window_extent()
        for tick, label in zip(axes.get_xticks(), axes.get_xticklabels(), strict=True)
        if low <= tick <= high and label.get_text()
    ]


@pytest.mark.parametrize("chart", CHARTS)
def test_benchmark_charts_fit_their_text_at_real_data_sizes(chart: Chart):
    figure = chart(REAL_SIZED)
    figure.draw_without_rendering()  # lays the figure out at its own resolution

    drawn, page = figure.get_tightbbox(), figure.bbox_inches
    assert drawn is not None
    assert page.x0 - FIT_TOLERANCE_INCHES <= drawn.x0
    assert drawn.x1 <= page.x1 + FIT_TOLERANCE_INCHES
    for axes in figure.axes:
        for left, right in itertools.pairwise(drawn_x_tick_labels(axes)):
            gap_points = (right.x0 - left.x1) * POINTS_PER_INCH / figure.dpi
            assert gap_points >= MIN_TICK_LABEL_GAP_POINTS, "x tick labels run together"


@pytest.mark.parametrize("chart", CHARTS)
def test_benchmark_charts_without_results_show_a_message(chart: Chart, tmp_path: Path):
    figure = chart(EMPTY)

    assert_labelled(figure)
    assert shows_no_data(figure)
    assert all(not axes.get_lines() for axes in figure.axes)
    assert style.save_figure(figure, tmp_path / "empty.png").read_bytes().startswith(PNG_SIGNATURE)
