"""Tests for VisualisationService and the chart helpers (FR-6.10, CH-1 to CH-7).

Data: ``tiny_clean.csv`` (tests/fixtures/README.md), and an empty database for the "no data"
case. Every chart must return a matplotlib ``Figure`` with a title and axis labels, save as a
non-empty PNG, and never raise on empty data.
"""

import ast
import math
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.text import Text

from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.config import AnalyticsSettings
from basket_analytics.exceptions import ExportError, InvalidInputError
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.validation import MAX_ITEM_NAME_LENGTH
from basket_analytics.visualisation import network, null_model, style
from basket_analytics.visualisation.charts import CHART_FILES, VisualisationService

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
VISUALISATION_DIR = Path(style.__file__).resolve().parent
FORBIDDEN_WORDS = ("sales", "revenue", "profit", "turnover")

SETTINGS = AnalyticsSettings(
    default_top_n=3, default_metric="lift", min_pair_count=1, network_min_weight=2, bfs_min_weight=1
)

ChartBuilder = Callable[[VisualisationService, ValidationResult | None], Figure]

CHARTS: dict[str, ChartBuilder] = {
    "CH-1": lambda service, _: service.top_items(),
    "CH-2": lambda service, _: service.monthly_baskets(),
    "CH-3": lambda service, _: service.basket_sizes(),
    "CH-4": lambda service, _: service.top_members(),
    "CH-5": lambda service, _: service.cooccurrence_network(),
    "CH-6": lambda service, _: service.weekday_baskets(),
    "CH-7": lambda service, validation: service.observed_vs_shuffled(validation),
}


def make_service(database: DatabaseManager) -> VisualisationService:
    repository = BasketRepository(database)
    return VisualisationService(BasketAnalytics(repository), AlgorithmService(repository), SETTINGS)


@pytest.fixture
def service(loaded_db: DatabaseManager) -> VisualisationService:
    return make_service(loaded_db)


@pytest.fixture
def empty_service(tmp_db: DatabaseManager) -> VisualisationService:
    return make_service(tmp_db)


@pytest.fixture
def validation(loaded_db: DatabaseManager) -> ValidationResult:
    algorithms = AlgorithmService(BasketRepository(loaded_db))
    return algorithms.validate_associations(shuffles=5, seed=3, min_pair_count=2)


@pytest.fixture
def empty_validation(tmp_db: DatabaseManager) -> ValidationResult:
    """A result on no data: every indicator is 0 and every family-wise extreme infinite."""
    return AlgorithmService(BasketRepository(tmp_db)).validate_associations(shuffles=3, seed=1)


def title_of(figure: Figure) -> str:
    suptitle = figure.get_suptitle()
    return suptitle or figure.axes[0].get_title()


def texts_of(figure: Figure) -> list[str]:
    return [artist.get_text() for artist in figure.findobj(Text) if artist.get_text()]


def assert_labelled(figure: Figure) -> None:
    assert isinstance(figure, Figure)
    assert figure.axes
    assert title_of(figure).strip()
    for axes in figure.axes:
        assert axes.get_xlabel().strip()
        assert axes.get_ylabel().strip()


def assert_png(path: Path) -> None:
    content = path.read_bytes()
    assert content.startswith(PNG_SIGNATURE)
    assert len(content) > len(PNG_SIGNATURE)


def shows_no_data(figure: Figure) -> bool:
    return any(style.NO_DATA_MESSAGE in text for text in texts_of(figure))


def bars(axes: Axes) -> list[Rectangle]:
    return [patch for patch in axes.patches if isinstance(patch, Rectangle)]


def values(data: object) -> list[float]:
    return [float(value) for value in np.asarray(data)]


# ------------------------------------------------------------------------------- every chart


@pytest.mark.parametrize("chart", list(CHARTS))
def test_vis_01_every_chart_is_labelled_and_saves_as_png(
    chart: str, service: VisualisationService, validation: ValidationResult, tmp_path: Path
):
    figure = CHARTS[chart](service, validation)

    assert_labelled(figure)
    assert not shows_no_data(figure)
    assert_png(VisualisationService.save(figure, tmp_path / f"{chart}.png"))


@pytest.mark.parametrize("chart", list(CHARTS))
def test_vis_01_every_chart_works_on_empty_data(
    chart: str, empty_service: VisualisationService, tmp_path: Path
):
    figure = CHARTS[chart](empty_service, None)

    assert_labelled(figure)
    assert shows_no_data(figure)
    assert_png(VisualisationService.save(figure, tmp_path / f"{chart}.png"))


@pytest.mark.parametrize("chart", list(CHARTS))
def test_every_chart_speaks_of_purchases_and_has_its_print_width(
    chart: str, service: VisualisationService, validation: ValidationResult
):
    figure = CHARTS[chart](service, validation)
    words = " ".join(texts_of(figure)).lower()

    assert not any(word in words for word in FORBIDDEN_WORDS)
    # CH-5 is printed wider so that 29 item names leave room for the circle (network.py).
    expected = network.NETWORK_WIDTH_CM if chart == "CH-5" else style.FIGURE_WIDTH_CM
    assert figure.get_size_inches()[0] == pytest.approx(expected / style.CM_PER_INCH)


def test_ch5_names_fit_inside_the_plot(service: VisualisationService):
    figure = service.cooccurrence_network(min_weight=1)
    figure.draw_without_rendering()  # lays the figure out at its own resolution
    axes = figure.axes[0]
    plot = axes.get_window_extent()

    for label in axes.texts:
        box = label.get_window_extent()
        assert plot.x0 - 1 <= box.x0 <= box.x1 <= plot.x1 + 1, label.get_text()
        assert plot.y0 - 1 <= box.y0 <= box.y1 <= plot.y1 + 1, label.get_text()


LONG_NAME = ("extra large family pack of assorted seasonal vegetables " * 2)[:MAX_ITEM_NAME_LENGTH]


@pytest.fixture
def long_named(loaded_db: DatabaseManager) -> VisualisationService:
    """The tiny data with a 100-character item, the longest name an item may have, bought
    most often and together with milk."""
    repository = BasketRepository(loaded_db)
    for member in (1, 2):
        repository.add_line(member, date(2015, 1, 5), LONG_NAME, quantity=5)
    return make_service(loaded_db)


def test_short_labels_keep_names_up_to_the_limit_and_cut_longer_ones():
    assert len("packaged fruit/vegetables") == style.MAX_LABEL_LENGTH  # the longest real name
    assert style.short_label("packaged fruit/vegetables") == "packaged fruit/vegetables"
    shortened = style.short_label(LONG_NAME)
    assert len(shortened) == style.MAX_LABEL_LENGTH
    assert shortened == LONG_NAME[: style.MAX_LABEL_LENGTH - 1] + style.ELLIPSIS


def test_ch1_shortens_a_long_item_name_and_still_fits(long_named: VisualisationService):
    figure = long_named.top_items()
    figure.draw_without_rendering()

    labels = [label.get_text() for label in figure.axes[0].get_yticklabels()]
    assert labels[0] == style.short_label(LONG_NAME)
    drawn = figure.get_tightbbox()
    assert drawn is not None
    assert drawn.x0 >= figure.bbox_inches.x0 - 0.01


def test_ch5_shortens_a_long_item_name_and_lays_out_without_collapsing(
    long_named: VisualisationService,
):
    # With the full name, constrained layout warned that the axes collapsed to zero size; the
    # suite turns that warning into a failure.
    figure = long_named.cooccurrence_network(min_weight=1)
    figure.draw_without_rendering()

    names = [label.get_text() for label in figure.axes[0].texts]
    assert style.short_label(LONG_NAME) in names
    assert all(len(name) <= style.MAX_LABEL_LENGTH for name in names)
    plot = figure.axes[0].get_window_extent()
    assert plot.width > 0
    assert plot.height > 0


def test_ch7_shortens_long_names_in_its_note(
    long_named: VisualisationService, loaded_db: DatabaseManager
):
    result = AlgorithmService(BasketRepository(loaded_db)).validate_associations(
        shuffles=5, seed=3, min_pair_count=2
    )
    strongest = result.strongest_pair()
    assert strongest is not None
    long_pair = replace(strongest, first=LONG_NAME)

    figure = long_named.observed_vs_shuffled(replace(result, pair_deviations=(long_pair,)))

    note = " ".join(texts_of(figure))
    assert style.short_label(LONG_NAME) in note
    assert LONG_NAME not in note


def test_no_module_uses_pyplot_global_state():
    assert {path.name for path in VISUALISATION_DIR.glob("*.py")} >= {"charts.py", "style.py"}
    for path in VISUALISATION_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all("pyplot" not in alias.name for alias in node.names), path.name
            elif isinstance(node, ast.ImportFrom):
                assert "pyplot" not in (node.module or ""), path.name
                assert all(alias.name != "pyplot" for alias in node.names), path.name


# ------------------------------------------------------------------------- chart contents


def test_ch1_top_items_are_horizontal_bars_best_first(service: VisualisationService):
    axes = service.top_items().axes[0]

    assert [patch.get_width() for patch in bars(axes)] == [4, 3, 2]  # default_top_n = 3
    assert [label.get_text() for label in axes.get_yticklabels()] == ["milk", "bread", "butter"]
    assert axes.yaxis_inverted()  # the first item is drawn at the top


def test_ch1_and_ch4_accept_another_n(service: VisualisationService):
    assert len(service.top_items(5).axes[0].patches) == 5
    assert len(service.top_members(1).axes[0].patches) == 1
    with pytest.raises(InvalidInputError):
        service.top_items(0)


def test_ch2_monthly_baskets_is_a_line(service: VisualisationService):
    axes = service.monthly_baskets().axes[0]

    assert values(axes.get_lines()[0].get_ydata())[::6] == [3, 1]  # 2015-01: 3, 2015-07: 1
    assert axes.get_ylim()[0] == 0


def test_ch2_with_one_month_labels_it_once(loaded_db: DatabaseManager):
    BasketRepository(loaded_db).delete_basket(4)  # the only July basket

    axes = make_service(loaded_db).monthly_baskets().axes[0]

    assert values(axes.get_lines()[0].get_ydata()) == [3]
    assert [text.get_text() for text in axes.texts] == ["3"]


def test_ch2_counts_a_month_without_baskets_as_zero(loaded_db: DatabaseManager):
    # The baskets are in January and July 2015; the months between have none.
    axes = make_service(loaded_db).monthly_baskets().axes[0]

    assert values(axes.get_lines()[0].get_ydata()) == [3, 0, 0, 0, 0, 0, 1]


def test_values_have_short_readable_labels():
    cases = (math.nan, math.inf, -math.inf, 204.0, 1.4466153)
    expected = ["undefined", "+∞", "\N{MINUS SIGN}∞", "204", "1.447"]
    assert [null_model.format_value(value) for value in cases] == expected


def test_ch3_basket_sizes_are_bars_per_size(service: VisualisationService):
    axes = service.basket_sizes().axes[0]
    heights = {round(bar.get_x() + bar.get_width() / 2): bar.get_height() for bar in bars(axes)}

    assert heights == {1: 1, 3: 2, 4: 1}


def test_ch4_top_members_are_labelled_by_member(service: VisualisationService):
    axes = service.top_members().axes[0]

    assert [patch.get_width() for patch in bars(axes)] == [2, 1, 1]
    labels = [label.get_text() for label in axes.get_yticklabels()]
    assert labels == ["Member 1", "Member 2", "Member 3"]


def test_ch5_network_draws_only_edges_at_or_above_the_threshold(service: VisualisationService):
    axes = service.cooccurrence_network().axes[0]  # network_min_weight = 2
    edges = next(c for c in axes.collections if isinstance(c, LineCollection))

    # (bread, butter) 2, (butter, milk) 2, (bread, milk) 3; drawn lightest first.
    assert len(edges.get_segments()) == 3
    assert values(edges.get_linewidth()) == pytest.approx(
        [network.MAX_EDGE_WIDTH * 2 / 3, network.MAX_EDGE_WIDTH * 2 / 3, network.MAX_EDGE_WIDTH]
    )
    assert {text.get_text() for text in axes.texts} == {"bread", "butter", "milk"}  # not eggs


@pytest.mark.parametrize(("min_weight", "drawn"), [(1, 8), (4, 0)])  # 8 pairs, the heaviest 3
def test_ch5_threshold_can_be_overridden(
    service: VisualisationService, min_weight: int, drawn: int
):
    figure = service.cooccurrence_network(min_weight=min_weight)
    lines = [c for c in figure.axes[0].collections if isinstance(c, LineCollection)]

    assert sum(len(c.get_segments()) for c in lines) == drawn
    assert shows_no_data(figure) == (drawn == 0)


def test_ch5_refuses_a_minimum_below_one_before_reading_the_data(
    service: VisualisationService, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(BasketAnalytics, "summary", lambda _self: pytest.fail("read the data"))

    with pytest.raises(InvalidInputError, match="min_weight must be at least 1, got 0"):
        service.cooccurrence_network(min_weight=0)


def test_ch6_weekday_baskets(service: VisualisationService):
    axes = service.weekday_baskets().axes[0]

    # 2015-01-05 and 2015-01-12 are Mondays (2 + 1 baskets), 2015-07-21 is a Tuesday.
    assert date(2015, 1, 5).weekday() == date(2015, 1, 12).weekday() == 0
    assert [patch.get_height() for patch in bars(axes)] == [3, 1, 0, 0, 0, 0, 0]
    assert [label.get_text() for label in axes.get_xticklabels()][:2] == ["Mon", "Tue"]


def observed_lines(axes_lines: list[Line2D], label: str) -> list[float]:
    return [values(line.get_xdata())[0] for line in axes_lines if line.get_label() == label]


def test_ch7_marks_the_real_value_of_each_global_indicator(
    service: VisualisationService, validation: ValidationResult
):
    figure = service.observed_vs_shuffled(validation)
    panels = figure.axes

    assert len(panels) == len(validation.comparisons) + 1
    for axes, comparison in zip(panels, validation.comparisons, strict=False):
        assert observed_lines(axes.get_lines(), null_model.OBSERVED_LABEL) == [comparison.observed]
        assert sum(patch.get_height() for patch in bars(axes)) == validation.repetitions
    assert str(validation.repetitions) in figure.get_suptitle()


@pytest.mark.parametrize(("scope", "unit"), [(Scope.BASKET, "baskets"), (Scope.MEMBER, "members")])
def test_ch7_names_what_frequent_pairs_share_at_the_scope_of_the_result(
    service: VisualisationService, validation: ValidationResult, scope: Scope, unit: str
):
    figure = service.observed_vs_shuffled(validation, scope)

    assert f"Frequent pairs: in ≥ {validation.min_pair_count} {unit} together" in (
        figure.get_suptitle()
    )


@pytest.mark.parametrize("variant", ["as computed", "no real frequent pair", "infinite values"])
def test_ch7_family_panel_marks_the_largest_frequent_z_and_the_threshold(
    service: VisualisationService, validation: ValidationResult, variant: str
):
    deviations = validation.pair_deviations  # three frequent pairs (min_pair_count 2)
    if variant == "no real frequent pair":
        deviations = tuple(replace(d, frequent_adjusted_p=None) for d in deviations)
    elif variant == "infinite values":  # neither the z-score nor the critical value is drawn
        deviations = tuple(replace(d, z_score=math.inf) for d in deviations)
        family = replace(validation.frequent_pairs, upper=math.inf)
        validation = replace(validation, frequent_pairs=family)
    validation = replace(validation, pair_deviations=deviations)
    figure = service.observed_vs_shuffled(validation)
    axes = figure.axes[-1]
    frequent = [d.z_score for d in deviations if d.frequent_adjusted_p is not None]

    expected = [max(frequent)] if frequent and math.isfinite(max(frequent)) else []
    assert observed_lines(axes.get_lines(), null_model.OBSERVED_LABEL) == expected
    upper = validation.frequent_pairs.upper
    assert observed_lines(axes.get_lines(), null_model.THRESHOLD_LABEL) == (
        [upper] if math.isfinite(upper) else []
    )
    finite_maxima = [z for z in validation.frequent_pairs.maxima if math.isfinite(z)]
    assert sum(patch.get_height() for patch in bars(axes)) == len(finite_maxima)
    strongest = validation.strongest_pair()
    if variant == "as computed" and strongest and strongest.frequent_adjusted_p:
        p_value, note = strongest.frequent_adjusted_p.positive, " ".join(texts_of(figure))
        assert f"{strongest.first} and {strongest.second}" in note
        assert f"Family-wise p = {p_value:.3g}" in note
        assert AdjustedPVerdict.of(p_value).value.capitalize() in note


def test_ch7_without_any_pair_or_without_a_validation_does_not_raise(
    service: VisualisationService, empty_validation: ValidationResult
):
    no_pairs = service.observed_vs_shuffled(empty_validation)
    no_validation = service.observed_vs_shuffled(None)

    assert_labelled(no_pairs)
    assert any("∞" in text for text in texts_of(no_pairs))  # the infinite extremes are named
    assert shows_no_data(no_validation)
    assert any("validate" in text for text in texts_of(no_validation))


# ---------------------------------------------------------------------------- saving


def test_save_creates_directories_and_uses_the_chart_resolution(
    service: VisualisationService, tmp_path: Path
):
    figure = service.basket_sizes()
    target = tmp_path / "a" / "b" / "chart.png"

    assert VisualisationService.save(figure, target) == target
    assert_png(target)
    # PNG header: the width is the big-endian integer at bytes 16 to 19 (IHDR chunk).
    width_pixels = int.from_bytes(target.read_bytes()[16:20], "big")
    assert width_pixels == pytest.approx(figure.get_size_inches()[0] * style.CHART_DPI, abs=1)


def test_save_reports_io_failure_with_the_path(service: VisualisationService, tmp_path: Path):
    blocker = tmp_path / "not_a_directory"
    blocker.write_text("x", encoding="utf-8")
    target = blocker / "chart.png"

    with pytest.raises(ExportError, match="not_a_directory"):
        VisualisationService.save(service.basket_sizes(), target)


def test_save_all_writes_every_chart_with_stable_names(
    service: VisualisationService, validation: ValidationResult, tmp_path: Path
):
    written = service.save_all(tmp_path, validation)

    assert written == {
        "CH-1": tmp_path / "ch1_top_items.png",
        "CH-2": tmp_path / "ch2_monthly_baskets.png",
        "CH-3": tmp_path / "ch3_basket_sizes.png",
        "CH-4": tmp_path / "ch4_top_members.png",
        "CH-5": tmp_path / "ch5_cooccurrence_network.png",
        "CH-6": tmp_path / "ch6_weekday_baskets.png",
        "CH-7": tmp_path / "ch7_observed_vs_shuffled.png",
    }
    assert list(written) == list(CHART_FILES)
    for path in written.values():
        assert_png(path)


def test_save_all_without_validation_leaves_ch7_alone(
    empty_service: VisualisationService, tmp_path: Path
):
    (earlier := tmp_path / CHART_FILES["CH-7"]).write_bytes(b"an earlier CH-7")
    written = empty_service.save_all(tmp_path)
    assert list(written) == [chart for chart in CHART_FILES if chart != "CH-7"]
    assert earlier.read_bytes() == b"an earlier CH-7"


# ---------------------------------------------------------------------- layout helpers


def test_circular_layout_spaces_nodes_evenly_clockwise_from_the_top():
    positions = network.circular_layout(["a", "b", "c", "d"])

    assert positions["a"] == pytest.approx((0.0, 1.0))
    assert positions["b"] == pytest.approx((1.0, 0.0))  # clockwise: next is on the right
    assert positions["c"] == pytest.approx((0.0, -1.0))
    assert positions["d"] == pytest.approx((-1.0, 0.0))
    assert network.circular_layout([]) == {}
    assert network.circular_layout(["only"]) == {"only": pytest.approx((0.0, 1.0))}


def test_edge_widths_are_proportional_to_weight():
    assert network.edge_widths([50, 100, 200]) == pytest.approx(
        [network.MAX_EDGE_WIDTH / 4, network.MAX_EDGE_WIDTH / 2, network.MAX_EDGE_WIDTH]
    )
    assert network.edge_widths([]) == []
