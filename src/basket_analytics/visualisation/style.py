"""The one chart style shared by every figure (CH-1 to CH-7).

Figures are drawn at the size they are printed in the report, 8 cm wide on an A4 page, so the
font sizes below are the printed sizes and stay legible on paper. The dashboard scales the
same figure up to the page width.

Colours come from the Okabe-Ito palette, which stays distinguishable under the common forms of
colour-vision deficiency: one blue carries the data, vermillion marks the real data against the
shuffled data (CH-7) or, in the benchmark charts, the method the project's own is compared
with, and grey is kept for reference material. Wherever two marks differ in
colour they also differ in line style or position, so no meaning depends on colour alone.

Every style setting is passed to the artist that needs it. Matplotlib's ``rcParams`` and
``pyplot`` are global state shared by all threads, and the dashboard draws charts from several
threads at once, so neither is used here.
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

from pathlib import Path

from matplotlib.axes import Axes
from matplotlib.axis import Axis
from matplotlib.figure import Figure
from matplotlib.ticker import StrMethodFormatter

from basket_analytics.exceptions import ExportError

CM_PER_INCH = 2.54
FIGURE_WIDTH_CM = 8.0
"""Printed width of every chart: about half the text width of an A4 report page."""

FIGURE_HEIGHT_CM = 6.0
"""Printed height of the single-panel charts."""

CHART_DPI = 300
"""Resolution of saved PNG files: print quality at the printed size."""

TITLE_SIZE = 9.0
LABEL_SIZE = 8.0
TICK_SIZE = 7.0
NOTE_SIZE = 6.5
"""Font sizes in printed points; 6.5 pt is the smallest text on any chart."""

DATA_COLOUR = "#0072B2"
"""Okabe-Ito blue: the data series of every chart."""

OBSERVED_COLOUR = "#D55E00"
"""Okabe-Ito vermillion: the real data where they are compared with shuffled data."""

COMPARISON_COLOUR = "#D55E00"
"""Okabe-Ito vermillion: the second method where two methods are compared (benchmark charts).

The same colour as :data:`OBSERVED_COLOUR`, under its own name: the two never share a chart,
and each keeps one meaning wherever it is used.
"""

REFERENCE_COLOUR = "#999999"
"""Okabe-Ito grey: shuffled data and other reference material."""

THRESHOLD_COLOUR = "#000000"
"""Black: critical values, drawn dashed."""

TEXT_COLOUR = "#333333"
GRID_COLOUR = "#DDDDDD"
LINE_WIDTH = 1.5
MARKER_SIZE = 3.0
GRID_WIDTH = 0.5
BAR_WIDTH = 0.7
"""Bar thickness as a share of the space per category, leaving a visible gap between bars."""

VALUE_HEADROOM = 1.15
"""The value axis reaches this multiple of the largest value, leaving room for value labels."""

LABEL_PADDING = 2.0
"""Distance in points between a bar and its value label."""

MAX_LABEL_LENGTH = 25
"""Longest item name a chart writes in full: the longest name in the real data, "packaged
fruit/vegetables". A name may have up to 100 characters (``MAX_ITEM_NAME_LENGTH`` in
validation.py), which would push the bars of CH-1 out of the figure and collapse the circle of
CH-5; a longer name is cut to this length. Tables keep the full names."""

ELLIPSIS = "\u2026"
"""Ends a name that :func:`short_label` cut."""

NO_DATA_MESSAGE = "No data to show"


def new_figure(height_cm: float = FIGURE_HEIGHT_CM, width_cm: float = FIGURE_WIDTH_CM) -> Figure:
    """Return an empty figure of the given printed size (by default the print width).

    The figure is created directly, not through ``pyplot``, so it is not registered in any
    global figure manager and needs no display.
    """
    return Figure(figsize=(width_cm / CM_PER_INCH, height_cm / CM_PER_INCH), layout="constrained")


def style_axes(axes: Axes, title: str, x_label: str, y_label: str, grid: str = "y") -> None:
    """Apply the shared style to one set of axes.

    Args:
        axes: The axes to style.
        title: Title above the axes.
        x_label: Label of the horizontal axis.
        y_label: Label of the vertical axis.
        grid: ``"x"`` or ``"y"`` for light grid lines across the value axis, ``""`` for none.
    """
    axes.set_title(title, fontsize=TITLE_SIZE, color=TEXT_COLOUR)
    axes.set_xlabel(x_label, fontsize=LABEL_SIZE, color=TEXT_COLOUR)
    axes.set_ylabel(y_label, fontsize=LABEL_SIZE, color=TEXT_COLOUR)
    axes.tick_params(labelsize=TICK_SIZE, colors=TEXT_COLOUR, length=2)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(TEXT_COLOUR)
    if grid in ("x", "y"):
        axes.grid(axis=grid, color=GRID_COLOUR, linewidth=GRID_WIDTH)
        axes.set_axisbelow(True)


def new_chart(
    title: str,
    x_label: str,
    y_label: str,
    grid: str = "y",
    size_cm: tuple[float, float] = (FIGURE_WIDTH_CM, FIGURE_HEIGHT_CM),
) -> tuple[Figure, Axes]:
    """Return a new figure of ``size_cm`` (width, height) with one styled set of axes.

    See :func:`style_axes` for ``grid``.
    """
    width_cm, height_cm = size_cm
    figure = new_figure(height_cm, width_cm)
    axes = figure.add_subplot()
    style_axes(axes, title, x_label, y_label, grid)
    return figure, axes


def show_message(axes: Axes, message: str = NO_DATA_MESSAGE) -> None:
    """Replace the plot area's content with a centred message, keeping title and labels."""
    axes.set_xticks([])
    axes.set_yticks([])
    axes.grid(visible=False)
    axes.text(
        0.5,
        0.5,
        message,
        transform=axes.transAxes,
        ha="center",
        va="center",
        wrap=True,
        fontsize=LABEL_SIZE,
        color=TEXT_COLOUR,
    )


def message_chart(
    title: str,
    x_label: str,
    y_label: str,
    message: str = NO_DATA_MESSAGE,
    size_cm: tuple[float, float] = (FIGURE_WIDTH_CM, FIGURE_HEIGHT_CM),
) -> Figure:
    """Return a chart that shows ``message`` instead of data, with its title and labels."""
    figure, axes = new_chart(title, x_label, y_label, grid="", size_cm=size_cm)
    show_message(axes, message)
    return figure


def short_label(name: str) -> str:
    """Return ``name`` as a chart writes it, at most :data:`MAX_LABEL_LENGTH` characters long.

    A longer name is cut to that length, with :data:`ELLIPSIS` as its last character.
    """
    if len(name) <= MAX_LABEL_LENGTH:
        return name
    return name[: MAX_LABEL_LENGTH - len(ELLIPSIS)] + ELLIPSIS


def thousands(axis: Axis) -> None:
    """Write the axis's tick labels with thousands separators, like the value labels."""
    axis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))


def save_figure(figure: Figure, path: Path) -> Path:
    """Write ``figure`` to ``path`` as a PNG at :data:`CHART_DPI`, creating parent directories.

    Returns:
        ``path``.

    Raises:
        ExportError: If the directory cannot be created or the file cannot be written.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(path, format="png", dpi=CHART_DPI)
    except OSError as error:
        raise ExportError(f"Cannot save the chart to {path}: {error.strerror}") from error
    return path
