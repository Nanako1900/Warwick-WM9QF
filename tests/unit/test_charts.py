"""Tests for VisualisationService and the chart helpers (FR-6.10, CH-1 to CH-7, T-VIS-01).

Data: ``tiny_clean.csv`` (tests/fixtures/README.md), and an empty database for the "no data"
case. Every chart must return a matplotlib ``Figure`` with a title and axis labels, save as a
non-empty PNG, and never raise on empty data.
"""

import ast
import math
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.text import Text

from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.config import AnalyticsSettings
from basket_analytics.exceptions import ExportError, InvalidInputError
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.visualisation.charts import CHART_FILES, VisualisationService
from basket_analytics.visualisation.network import MAX_EDGE_WIDTH, circular_layout, edge_widths
from basket_analytics.visualisation.null_model import OBSERVED_LABEL, THRESHOLD_LABEL
from basket_analytics.visualisation.style import (
    CHART_DPI,
    CM_PER_INCH,
    FIGURE_WIDTH_CM,
    NO_DATA_MESSAGE,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
VISUALISATION_DIR = (
    Path(__file__).resolve().parents[2] / "src" / "basket_analytics" / "visualisation"
)
FORBIDDEN_WORDS = ("sales", "revenue", "profit", "turnover")

SETTINGS = AnalyticsSettings(
    default_top_n=3,
    default_metric="lift",
    min_pair_count=1,
    network_min_weight=2,
    bfs_min_weight=1,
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
    assert path.is_file()
    content = path.read_bytes()
    assert content.startswith(PNG_SIGNATURE)
    assert len(content) > len(PNG_SIGNATURE)


def shows_no_data(figure: Figure) -> bool:
    return any(NO_DATA_MESSAGE in text for text in texts_of(figure))


# ------------------------------------------------------------------------------- T-VIS-01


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
def test_wording_describes_purchasing_not_sales(
    chart: str, service: VisualisationService, validation: ValidationResult
):
    words = " ".join(texts_of(CHARTS[chart](service, validation))).lower()

    assert not any(word in words for word in FORBIDDEN_WORDS)


@pytest.mark.parametrize("chart", list(CHARTS))
def test_every_chart_has_the_print_width(
    chart: str, service: VisualisationService, validation: ValidationResult
):
    width, _ = CHARTS[chart](service, validation).get_size_inches()

    assert width == pytest.approx(FIGURE_WIDTH_CM / CM_PER_INCH)


def test_saved_png_uses_the_chart_resolution(service: VisualisationService, tmp_path: Path):
    figure = service.top_items()
    path = VisualisationService.save(figure, tmp_path / "ch1.png")

    width_inches, _ = figure.get_size_inches()
    # PNG header: width is the big-endian integer at bytes 16 to 19 of the IHDR chunk.
    width_pixels = int.from_bytes(path.read_bytes()[16:20], "big")
    assert width_pixels == pytest.approx(width_inches * CHART_DPI, abs=1)


def test_no_module_uses_pyplot_global_state():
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

    assert [patch.get_width() for patch in axes.patches] == [4, 3, 2]  # default_top_n = 3
    assert [label.get_text() for label in axes.get_yticklabels()] == ["milk", "bread", "butter"]
    assert axes.yaxis_inverted()  # the first item is drawn at the top


def test_ch1_and_ch4_accept_another_n(service: VisualisationService):
    assert len(service.top_items(5).axes[0].patches) == 5
    assert len(service.top_members(1).axes[0].patches) == 1
    with pytest.raises(InvalidInputError):
        service.top_items(0)


def test_ch2_monthly_baskets_is_a_line(service: VisualisationService):
    axes = service.monthly_baskets().axes[0]
    line = axes.get_lines()[0]

    assert list(line.get_ydata()) == [3, 1]  # 2015-01: 3 baskets, 2015-07: 1
    assert axes.get_ylim()[0] == 0


def test_ch3_basket_sizes_are_bars_per_size(service: VisualisationService):
    axes = service.basket_sizes().axes[0]
    heights = {
        round(patch.get_x() + patch.get_width() / 2): patch.get_height() for patch in axes.patches
    }

    assert heights == {1: 1, 3: 2, 4: 1}


def test_ch4_top_members_are_labelled_by_member(service: VisualisationService):
    axes = service.top_members().axes[0]

    assert [patch.get_width() for patch in axes.patches] == [2, 1, 1]
    labels = [label.get_text() for label in axes.get_yticklabels()]
    assert labels == ["Member 1", "Member 2", "Member 3"]


def test_ch5_network_draws_only_edges_at_or_above_the_threshold(service: VisualisationService):
    axes = service.cooccurrence_network().axes[0]  # network_min_weight = 2
    edges = next(c for c in axes.collections if isinstance(c, LineCollection))

    # (bread, butter) 2, (butter, milk) 2, (bread, milk) 3; drawn lightest first.
    assert len(edges.get_segments()) == 3
    assert list(edges.get_linewidths()) == pytest.approx(
        [MAX_EDGE_WIDTH * 2 / 3, MAX_EDGE_WIDTH * 2 / 3, MAX_EDGE_WIDTH]
    )
    assert {text.get_text() for text in axes.texts} >= {"bread", "butter", "milk"}
    assert "eggs" not in {text.get_text() for text in axes.texts}


def test_ch5_threshold_can_be_overridden(service: VisualisationService):
    axes = service.cooccurrence_network(min_weight=1).axes[0]
    edges = next(c for c in axes.collections if isinstance(c, LineCollection))

    assert len(edges.get_segments()) == 8  # every pair in tests/fixtures/README.md (Q08)


def test_ch5_without_heavy_enough_edges_says_so(service: VisualisationService):
    figure = service.cooccurrence_network(min_weight=4)

    assert shows_no_data(figure)
    assert_labelled(figure)


def test_ch6_weekday_baskets(service: VisualisationService):
    axes = service.weekday_baskets().axes[0]

    # 2015-01-05 and 2015-01-12 are Mondays (2 + 1 baskets), 2015-07-21 is a Tuesday.
    assert date(2015, 1, 5).weekday() == date(2015, 1, 12).weekday() == 0
    assert [patch.get_height() for patch in axes.patches] == [3, 1, 0, 0, 0, 0, 0]
    assert [label.get_text() for label in axes.get_xticklabels()][:2] == ["Mon", "Tue"]


def observed_lines(axes_lines: list[Line2D], label: str) -> list[float]:
    return [float(line.get_xdata()[0]) for line in axes_lines if line.get_label() == label]


def test_ch7_marks_the_real_value_of_each_global_indicator(
    service: VisualisationService, validation: ValidationResult
):
    figure = service.observed_vs_shuffled(validation)
    panels = figure.axes

    assert len(panels) == len(validation.comparisons) + 1
    for axes, comparison in zip(panels, validation.comparisons, strict=False):
        assert observed_lines(axes.get_lines(), OBSERVED_LABEL) == [comparison.observed]
        assert sum(patch.get_height() for patch in axes.patches) == validation.repetitions
    assert str(validation.repetitions) in figure.get_suptitle()


def test_ch7_family_panel_marks_the_largest_frequent_z_and_the_threshold(
    service: VisualisationService, validation: ValidationResult
):
    axes = service.observed_vs_shuffled(validation).axes[-1]
    frequent = [d.z_score for d in validation.pair_deviations if d.frequent_state is not None]
    finite_maxima = [z for z in validation.frequent_pairs.maxima if math.isfinite(z)]

    expected_observed = [max(frequent)] if math.isfinite(max(frequent)) else []
    assert observed_lines(axes.get_lines(), OBSERVED_LABEL) == expected_observed
    upper = validation.frequent_pairs.upper
    assert observed_lines(axes.get_lines(), THRESHOLD_LABEL) == (
        [upper] if math.isfinite(upper) else []
    )
    assert sum(patch.get_height() for patch in axes.patches) == len(finite_maxima)


def test_ch7_on_a_result_without_any_pair_does_not_raise(
    service: VisualisationService, empty_validation: ValidationResult, tmp_path: Path
):
    figure = service.observed_vs_shuffled(empty_validation)

    assert_labelled(figure)
    assert any("∞" in text for text in texts_of(figure))  # the infinite extremes are named
    assert_png(VisualisationService.save(figure, tmp_path / "ch7.png"))


def test_ch7_without_a_validation_asks_for_one(service: VisualisationService):
    figure = service.observed_vs_shuffled(None)

    assert shows_no_data(figure)
    assert any("validate" in text for text in texts_of(figure))


# ---------------------------------------------------------------------------- saving


def test_save_creates_missing_directories(service: VisualisationService, tmp_path: Path):
    target = tmp_path / "a" / "b" / "chart.png"

    assert VisualisationService.save(service.basket_sizes(), target) == target
    assert_png(target)


def test_save_reports_io_failure_with_the_path(service: VisualisationService, tmp_path: Path):
    blocker = tmp_path / "not_a_directory"
    blocker.write_text("x", encoding="utf-8")
    target = blocker / "chart.png"

    with pytest.raises(ExportError, match="not_a_directory"):
        VisualisationService.save(service.basket_sizes(), target)


def test_save_all_writes_every_chart_with_stable_names(
    service: VisualisationService, validation: ValidationResult, tmp_path: Path
):
    written = service.save_all(tmp_path / "charts", validation)

    assert list(written) == [f"CH-{number}" for number in range(1, 8)]
    assert written == {chart: tmp_path / "charts" / name for chart, name in CHART_FILES.items()}
    for path in written.values():
        assert_png(path)


def test_save_all_without_validation_still_writes_ch7(
    empty_service: VisualisationService, tmp_path: Path
):
    written = empty_service.save_all(tmp_path)

    assert len(written) == len(CHART_FILES)
    assert_png(written["CH-7"])


def test_chart_file_names_are_stable():
    assert CHART_FILES == {
        "CH-1": "ch1_top_items.png",
        "CH-2": "ch2_monthly_baskets.png",
        "CH-3": "ch3_basket_sizes.png",
        "CH-4": "ch4_top_members.png",
        "CH-5": "ch5_cooccurrence_network.png",
        "CH-6": "ch6_weekday_baskets.png",
        "CH-7": "ch7_observed_vs_shuffled.png",
    }


# ---------------------------------------------------------------------- layout helpers


def test_circular_layout_spaces_nodes_evenly_clockwise_from_the_top():
    positions = circular_layout(["a", "b", "c", "d"])

    assert positions["a"] == pytest.approx((0.0, 1.0))
    assert positions["b"] == pytest.approx((1.0, 0.0))  # clockwise: next is on the right
    assert positions["c"] == pytest.approx((0.0, -1.0))
    assert positions["d"] == pytest.approx((-1.0, 0.0))
    for x, y in positions.values():
        assert math.hypot(x, y) == pytest.approx(1.0)


def test_circular_layout_edge_cases():
    assert circular_layout([]) == {}
    assert circular_layout(["only"]) == {"only": pytest.approx((0.0, 1.0))}


def test_edge_widths_are_proportional_to_weight():
    assert edge_widths([50, 100, 200]) == pytest.approx(
        [MAX_EDGE_WIDTH / 4, MAX_EDGE_WIDTH / 2, MAX_EDGE_WIDTH]
    )
    assert edge_widths([]) == []
