"""Real data against shuffled data, drawn from a validation result (CH-7).

Four panels share one figure, stacked so that each has the full print width:

- three for the global indicators (frequent pairs, how many of them have a lift above 1, the
  largest lift): the histogram of the indicator over the shuffles, the real value marked, and
  the real value's percentile with the verdict "within" or "outside the chance range" (the 2.5
  to 97.5 percentile band);
- one for the family-wise check on the pairs sharing at least the threshold
  number of baskets: the histogram of the largest pair z-score in each shuffle, the
  family-wise critical value (dashed) and the largest z-score in the real data. Its note names
  that pair and gives its family-wise adjusted p-value with the wording of
  :class:`~basket_analytics.algorithms.familywise.AdjustedPVerdict`, because a pass/fail
  against the critical value flips with the number of shuffles for a pair close to it.

Each panel's note sits in a column to the right of the panel, so it never covers the data.

A z-score or a critical value can be infinite (a count that never varies over the shuffles) and
cannot be placed on an axis; such values are left out of the histogram and named in the panel's
note instead.
"""

# matplotlib's bundled type stubs leave ``**kwargs`` unannotated, so pyright's strict mode
# reports every drawing method as "partially unknown". Only that one rule is relaxed, and only
# in the modules that draw; every other strict check still applies.
# pyright: reportUnknownMemberType=false

import math
import textwrap
from collections.abc import Mapping, Sequence

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.validation_results import (
    IndicatorComparison,
    PairDeviation,
    ValidationResult,
)
from basket_analytics.analytics.algorithm_service import Scope
from basket_analytics.visualisation.style import (
    LINE_WIDTH,
    NOTE_SIZE,
    OBSERVED_COLOUR,
    REFERENCE_COLOUR,
    TEXT_COLOUR,
    THRESHOLD_COLOUR,
    TICK_SIZE,
    TITLE_SIZE,
    VALUE_HEADROOM,
    new_figure,
    short_label,
    show_message,
    style_axes,
)

OBSERVED_LABEL = "Real data"
SHUFFLED_LABEL = "Shuffles"
THRESHOLD_LABEL = "Critical value"
SHUFFLES_AXIS = "Shuffles"
NULL_MODEL_HEIGHT_CM = 15.0
"""Printed height of CH-7: four panels stacked at the 8 cm print width, each with its note."""

X_TICKS = 5
"""Largest number of ticks on a panel's value axis, so that tick labels never collide."""

Y_TICKS = 3
"""Largest number of ticks on a panel's count axis."""

THRESHOLD_WIDTH = 1.0
HISTOGRAM_EDGE_WIDTH = 0.5

NOTE_SPACING = 0.2
"""Space between the lines of a panel's note, in font sizes."""

NOTE_WIDTH = 25
"""Longest line of a note, in characters; longer lines are wrapped."""

NOTE_ANCHOR = (1.03, 1.0)
"""Top-left corner of a note, in panel coordinates: just right of the panel's top edge."""

P_VALUE_DIGITS = 3
"""Significant digits of an adjusted p-value; with R shuffles it is a multiple of 1 / (R + 1)."""

_INDICATOR_TEXT: Mapping[str, tuple[str, str]] = {
    "pairs": ("Frequent pairs", "Number of pairs"),
    "lift_above_one": ("Lift above 1", "Number of pairs"),
    "max_lift": ("Largest lift", "Lift"),
}
"""Panel title and value-axis label of each global indicator."""


def draw_observed_vs_shuffled(result: ValidationResult, scope: Scope) -> Figure:
    """Return the comparison of the real data with the shuffles in ``result``.

    One panel per global indicator, then the family-wise panel, stacked in one column.

    Args:
        result: A result of the permutation null model.
        scope: The scope it was computed at, which the subtitle names (baskets or members).
    """
    figure = new_figure(NULL_MODEL_HEIGHT_CM)
    figure.suptitle(
        f"Real data vs {result.repetitions:,} shuffles, seed {result.seed}\n"
        f"Frequent pairs: in ≥ {result.min_pair_count} {scope.unit} together",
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
        [
            f"Real {format_value(comparison.observed)}",
            f"Percentile {comparison.percentile:g}",
            f"{verdict} chance range",
        ],
    )


def _family_panel(axes: Axes, result: ValidationResult) -> None:
    """Largest z-score per shuffle in the frequent-pair family, against the real data."""
    family = result.frequent_pairs
    _style_panel(axes, "Strongest pair", "Largest z-score")
    strongest = result.strongest_pair()
    lines = _family_note(result, strongest)
    if not _histogram(axes, family.maxima):
        show_message(axes, "\n".join(lines))
        return
    if strongest is not None:
        _mark_real(axes, strongest.z_score)
    _mark_threshold(axes, family.upper)
    _note(axes, lines)


def _family_note(result: ValidationResult, strongest: PairDeviation | None) -> list[str]:
    """The strongest pair, its z-score, the critical value, its adjusted p-value and verdict."""
    family = result.frequent_pairs
    critical = f"Critical value {format_value(family.upper)}"
    p_values = None if strongest is None else strongest.frequent_adjusted_p
    if strongest is None or p_values is None:
        lines = ["No real pair in this family", critical]
    else:
        p_value = p_values.positive
        lines = [
            f"{short_label(strongest.first)} and {short_label(strongest.second)}",
            f"z = {format_value(strongest.z_score)}",
            critical,
            f"Family-wise p = {p_value:.{P_VALUE_DIGITS}g}",
            AdjustedPVerdict.of(p_value).value.capitalize(),
        ]
    hidden = sum(not math.isfinite(value) for value in family.maxima)
    if hidden:
        lines.append(f"{hidden} shuffle{'' if hidden == 1 else 's'} at ±∞")
    return lines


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
    axes.set_ylim(0, tallest * VALUE_HEADROOM)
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


def _note(axes: Axes, lines: Sequence[str]) -> None:
    """Write ``lines`` in a column to the right of the panel, wrapped to :data:`NOTE_WIDTH`.

    A legend without symbols is used because the layout engine makes room for a legend outside
    the panel, but not for free text.
    """
    wrapped = [part for line in lines for part in textwrap.wrap(line, NOTE_WIDTH)]
    blanks = [Line2D([], [], linestyle="none") for _ in wrapped]
    axes.legend(
        blanks,
        wrapped,
        loc="upper left",
        bbox_to_anchor=NOTE_ANCHOR,
        borderaxespad=0,
        handlelength=0,
        handletextpad=0,
        labelspacing=NOTE_SPACING,
        frameon=False,
        fontsize=NOTE_SIZE,
        labelcolor=TEXT_COLOUR,
    )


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
