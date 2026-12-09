"""Real data against shuffled data, drawn from a validation result (docs/01 CH-7, docs/04 §7).

Four panels share one figure, stacked so that each has the full print width:

- three for the global indicators of docs/04 §7.2: the histogram of the indicator over the
  shuffles, the real value marked, and the real value's percentile with the verdict "within"
  or "outside the chance range" (the 2.5 to 97.5 percentile band);
- one for the family-wise check of docs/04 §7.2a on the pairs sharing at least the threshold
  number of baskets: the histogram of the largest pair z-score in each shuffle, the
  family-wise critical value (dashed) and the largest z-score in the real data, with that
  pair's significance state.

A z-score or a critical value can be infinite (docs/04 §7.2a) and cannot be placed on an axis;
such values are left out of the histogram and named in the panel's note instead.
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

import math
from collections.abc import Mapping, Sequence

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

from basket_analytics.algorithms.validation_results import IndicatorComparison, ValidationResult
from basket_analytics.visualisation.style import (
    LINE_WIDTH,
    NOTE_SIZE,
    OBSERVED_COLOUR,
    REFERENCE_COLOUR,
    TEXT_COLOUR,
    THRESHOLD_COLOUR,
    TICK_SIZE,
    TITLE_SIZE,
    new_figure,
    show_message,
    style_axes,
)

OBSERVED_LABEL = "Real data"
SHUFFLED_LABEL = "Shuffles"
THRESHOLD_LABEL = "Critical value"
SHUFFLES_AXIS = "Shuffles"
NULL_MODEL_HEIGHT_CM = 15.0
"""Printed height of CH-7: four panels stacked at the 8 cm print width, so that each panel's
note has room beside the marked values."""

NOTE_HEADROOM = 2.5
"""The count axis reaches this multiple of the tallest bar, leaving room for the note."""

X_TICKS = 6
"""Largest number of ticks on a panel's value axis, so that tick labels never collide."""

Y_TICKS = 3
"""Largest number of ticks on a panel's count axis."""

THRESHOLD_WIDTH = 1.0
HISTOGRAM_EDGE_WIDTH = 0.5

NOTE_SPACING = 0.2
"""Space between the lines of a panel's note, in font sizes."""

_INDICATOR_TEXT: Mapping[str, tuple[str, str]] = {
    "pairs": ("Frequent pairs", "Number of pairs"),
    "lift_above_one": ("Lift above 1", "Number of pairs"),
    "max_lift": ("Largest lift", "Lift"),
}
"""Panel title and value-axis label of each global indicator (docs/04 §7.2)."""


def draw_observed_vs_shuffled(result: ValidationResult) -> Figure:
    """Return the comparison of the real data with the shuffles in ``result``.

    One panel per global indicator, then the family-wise panel, stacked in one column.
    """
    figure = new_figure(NULL_MODEL_HEIGHT_CM)
    figure.suptitle(
        f"Real data against {result.repetitions:,} shuffles (seed {result.seed})\n"
        f"Frequent pairs: bought together in ≥ {result.min_pair_count} baskets",
        fontsize=TITLE_SIZE,
        color=TEXT_COLOUR,
    )
    count = len(result.comparisons) + 1
    panels = [figure.add_subplot(count, 1, index + 1) for index in range(count)]
    for axes, comparison in zip(panels, result.comparisons, strict=False):
        _indicator_panel(axes, comparison)
    _family_panel(panels[-1], result)
    _add_legend(figure)
    return figure


def format_value(value: float) -> str:
    """A short label for a value: whole numbers without decimals, infinity as a symbol."""
    if math.isnan(value):
        return "undefined"
    if math.isinf(value):
        return "+∞" if value > 0 else "\N{MINUS SIGN}∞"
    if value.is_integer():
        return f"{value:,.0f}"
    return f"{value:.3f}"


def _indicator_panel(axes: Axes, comparison: IndicatorComparison) -> None:
    """Histogram of one global indicator over the shuffles, with the real value marked."""
    title, x_label = _INDICATOR_TEXT.get(comparison.name, (comparison.name, comparison.name))
    _style_panel(axes, title, x_label)
    _histogram(axes, comparison.shuffled)
    _mark_real(axes, comparison.observed)
    verdict = "Within" if comparison.within_chance else "Outside"
    _note(
        axes,
        f"Real {format_value(comparison.observed)}, percentile {comparison.percentile:g}\n"
        f"{verdict} chance range",
    )


def _family_panel(axes: Axes, result: ValidationResult) -> None:
    """Largest z-score per shuffle in the frequent-pair family, against the real data."""
    family = result.frequent_pairs
    _style_panel(axes, "Strongest pair", "Largest z-score")
    real = [d.z_score for d in result.pair_deviations if d.frequent_state is not None]
    largest = max(real) if real else None
    critical = f"critical value {format_value(family.upper)}"
    if largest is None:
        lines = [f"No real pair, {critical}"]
    else:
        state = str(family.state(largest)).capitalize()
        lines = [f"Real {format_value(largest)}, {critical}", state]
    hidden = sum(not math.isfinite(value) for value in family.maxima)
    if hidden:
        lines.append(f"{hidden} shuffle{'' if hidden == 1 else 's'} at ±∞")
    if not _histogram(axes, family.maxima):
        show_message(axes, "\n".join(lines))
        return
    if largest is not None:
        _mark_real(axes, largest)
    _mark_threshold(axes, family.upper)
    _note(axes, "\n".join(lines))


def _style_panel(axes: Axes, title: str, x_label: str) -> None:
    style_axes(axes, title, x_label, SHUFFLES_AXIS)
    axes.xaxis.set_major_locator(MaxNLocator(nbins=X_TICKS))
    axes.yaxis.set_major_locator(MaxNLocator(nbins=Y_TICKS, integer=True))


def _histogram(axes: Axes, values: Sequence[float]) -> bool:
    """Draw the finite ``values`` as a histogram; return whether there were any."""
    finite = [value for value in values if math.isfinite(value)]
    if not finite:
        return False
    counts, _, _ = axes.hist(
        finite,
        bins="auto",
        color=REFERENCE_COLOUR,
        edgecolor="white",
        linewidth=HISTOGRAM_EDGE_WIDTH,
        label=SHUFFLED_LABEL,
    )
    tallest = float(max(counts))
    axes.set_ylim(0, tallest * NOTE_HEADROOM)
    return True


def _mark_real(axes: Axes, value: float) -> None:
    """Draw a solid vertical line at the real data's value, if it is finite."""
    if math.isfinite(value):
        axes.axvline(value, color=OBSERVED_COLOUR, linewidth=LINE_WIDTH, label=OBSERVED_LABEL)


def _mark_threshold(axes: Axes, value: float) -> None:
    """Draw a dashed vertical line at a critical value, if it is finite."""
    if math.isfinite(value):
        axes.axvline(
            value,
            color=THRESHOLD_COLOUR,
            linewidth=THRESHOLD_WIDTH,
            linestyle="--",
            label=THRESHOLD_LABEL,
        )


def _note(axes: Axes, text: str) -> None:
    """Write ``text`` where it covers the fewest bars and lines.

    A legend without symbols is used for this because matplotlib places a legend with
    ``loc="best"`` where it overlaps the least of what is drawn.
    """
    lines = text.split("\n")
    blanks = [Line2D([], [], linestyle="none") for _ in lines]
    note = axes.legend(
        blanks,
        lines,
        loc="best",
        handlelength=0,
        handletextpad=0,
        labelspacing=NOTE_SPACING,
        frameon=False,
        fontsize=NOTE_SIZE,
        labelcolor=TEXT_COLOUR,
    )
    note.set_in_layout(False)


def _add_legend(figure: Figure) -> None:
    handles = [
        Patch(color=REFERENCE_COLOUR, label=SHUFFLED_LABEL),
        Line2D([], [], color=OBSERVED_COLOUR, linewidth=LINE_WIDTH, label=OBSERVED_LABEL),
        Line2D(
            [],
            [],
            color=THRESHOLD_COLOUR,
            linewidth=THRESHOLD_WIDTH,
            linestyle="--",
            label=THRESHOLD_LABEL,
        ),
    ]
    figure.legend(
        handles=handles,
        loc="outside lower center",
        ncols=len(handles),
        frameon=False,
        fontsize=TICK_SIZE,
    )
