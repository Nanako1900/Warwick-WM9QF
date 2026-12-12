"""Circular layout and drawing of the co-occurrence network (CH-5).

The layout is computed here rather than with NetworkX, which the project uses only as a test
oracle. Items are placed in alphabetical order, evenly spaced on the unit circle,
starting at the top and going clockwise, so a reader can find an item by name. Only edges at
or above a weight threshold are drawn, with line width proportional to weight; the heaviest
edges are drawn last so that they stay visible where lines cross.

Item names are written along the radius, pointing outwards, so neighbouring names never
overlap however many items there are; a name longer than the real data's longest is cut
(:func:`~basket_analytics.visualisation.style.short_label`). Matplotlib's layout engine does
not make room for text drawn inside the plot area, so the plot limits are widened from the
measured length of the longest name until every name fits.
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

import math
from collections.abc import Sequence

from matplotlib.axes import Axes
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.textpath import TextPath

from basket_analytics.algorithms.graph import Edge
from basket_analytics.visualisation.style import (
    DATA_COLOUR,
    NOTE_SIZE,
    TEXT_COLOUR,
    TICK_SIZE,
    short_label,
)

Point = tuple[float, float]

NETWORK_WIDTH_CM = 12.0
"""Printed width of CH-5. At the 8 cm of the other charts, names of up to 21 characters
leave a circle only about 2 cm across, too small to follow 90 edges; at 12 cm it is 5.5 cm."""

NETWORK_HEIGHT_CM = 13.0
"""Printed height of CH-5: the square plot plus title, caption and legend."""

MAX_EDGE_WIDTH = 4.0
"""Line width in points of the heaviest edge drawn; every other width is proportional."""

EDGE_ALPHA = 0.6
"""Opacity of edges, so that crossing lines remain distinguishable."""

NODE_SIZE = 12.0
"""Marker area of an item, in points squared."""

LABEL_RADIUS = 1.06
"""Distance of the start of an item's name from the centre, in units of the circle's radius."""

MIN_CIRCLE_SHARE = 0.2
"""The circle keeps at least this share of the plot's half-width, however long the names."""

POINTS_PER_INCH = 72.0
FULL_TURN = 2 * math.pi
TOP_ANGLE = math.pi / 2
HALF_TURN_DEGREES = 180.0


def circular_layout(nodes: Sequence[str]) -> dict[str, Point]:
    """Place ``nodes`` evenly on the unit circle in the given order, clockwise from the top.

    Returns:
        Each node mapped to its ``(x, y)`` position; an empty mapping for no nodes.
    """
    count = len(nodes)
    positions: dict[str, Point] = {}
    for index, node in enumerate(nodes):
        angle = TOP_ANGLE - FULL_TURN * index / count
        positions[node] = (math.cos(angle), math.sin(angle))
    return positions


def edge_widths(weights: Sequence[int]) -> list[float]:
    """Line widths proportional to ``weights``; the heaviest is :data:`MAX_EDGE_WIDTH`."""
    heaviest = max(weights, default=0)
    return [MAX_EDGE_WIDTH * weight / heaviest for weight in weights]


def label_length(label: str) -> float:
    """Length in points of ``label`` written at the size of item names."""
    return float(TextPath((0, 0), label, size=NOTE_SIZE).get_extents().width)


def draw_network(figure: Figure, axes: Axes, edges: Sequence[Edge]) -> None:
    """Draw ``edges`` (at least one) and the items they connect on a circle.

    Args:
        figure: The figure holding ``axes``; it receives the line-width legend.
        axes: Styled axes; their ticks and frame are removed, the labels kept.
        edges: The edges to draw.
    """
    nodes = sorted({edge.first for edge in edges} | {edge.second for edge in edges})
    positions = circular_layout(nodes)
    ordered = sorted(edges, key=lambda edge: (edge.weight, edge.first, edge.second))
    segments = [[positions[edge.first], positions[edge.second]] for edge in ordered]
    axes.add_collection(
        LineCollection(
            segments,
            linewidths=edge_widths([edge.weight for edge in ordered]),
            colors=DATA_COLOUR,
            alpha=EDGE_ALPHA,
        )
    )
    xs, ys = zip(*positions.values(), strict=True)
    axes.scatter(xs, ys, s=NODE_SIZE, color=TEXT_COLOUR, zorder=2)
    for node, point in positions.items():
        _label_node(axes, short_label(node), point)
    axes.set_aspect("equal")
    axes.set_xticks([])
    axes.set_yticks([])
    for spine in axes.spines.values():
        spine.set_visible(False)
    _add_width_legend(figure, [edge.weight for edge in ordered])
    _fit_labels(figure, axes, max(label_length(short_label(node)) for node in nodes))


def _label_node(axes: Axes, node: str, point: Point) -> None:
    """Write an item's name along the radius, outwards, and upright on either side."""
    x, y = point
    degrees = math.degrees(math.atan2(y, x))
    right = x >= 0 or math.isclose(x, 0, abs_tol=1e-9)
    label = axes.text(
        x * LABEL_RADIUS,
        y * LABEL_RADIUS,
        node,
        rotation=degrees if right else degrees + HALF_TURN_DEGREES,
        rotation_mode="anchor",
        ha="left" if right else "right",
        va="center",
        fontsize=NOTE_SIZE,
        color=TEXT_COLOUR,
    )
    label.set_in_layout(False)


def _fit_labels(figure: Figure, axes: Axes, longest: float) -> None:
    """Widen the plot limits until a name ``longest`` points long fits inside the plot.

    The layout is computed once to learn the plot's size. With a half-width of ``h`` points
    and limits of +/-``e``, one unit is ``h / e`` points, so a name starting at
    :data:`LABEL_RADIUS` fits if ``LABEL_RADIUS + longest * e / h <= e``.
    """
    figure.draw_without_rendering()
    box = axes.get_window_extent()
    half_width = min(box.width, box.height) / 2 * POINTS_PER_INCH / figure.dpi
    extent = LABEL_RADIUS / max(1 - longest / half_width, MIN_CIRCLE_SHARE)
    axes.set_xlim(-extent, extent)
    axes.set_ylim(-extent, extent)


def _add_width_legend(figure: Figure, weights: Sequence[int]) -> None:
    """Show the line width of the lightest, a middle and the heaviest distinct weight."""
    distinct = sorted(set(weights))
    samples = sorted({distinct[0], distinct[len(distinct) // 2], distinct[-1]})
    handles = [
        Line2D([], [], color=DATA_COLOUR, alpha=EDGE_ALPHA, linewidth=width)
        for width in edge_widths(samples)
    ]
    figure.legend(
        handles,
        [f"{weight:,}" for weight in samples],
        loc="outside lower center",
        ncols=len(samples),
        frameon=False,
        fontsize=TICK_SIZE,
        title="Baskets containing both items",
        title_fontsize=TICK_SIZE,
    )
