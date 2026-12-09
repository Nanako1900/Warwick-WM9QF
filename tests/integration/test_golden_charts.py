"""Golden test: every chart and both AI-ready files from the real dataset (FR-6.10, FR-4.12).

The figures drawn must match docs/05 §3: the top item, the 24 months with their extremes, the
basket-size distribution, and the 90 co-occurrence edges of at least 50 baskets that CH-5
draws (docs/01 CH-5). The AI-ready files must have 3,898 and 14,963 rows with each basket's
items in alphabetical order (docs/03 §8, T-AN-10). The null model runs with few shuffles: here
it only has to produce a real result for CH-7 and the validation store, not the §7.2 figures.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection
from matplotlib.patches import Rectangle

from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.analytics.validation_store import StoredValidation, ValidationStore
from basket_analytics.config import AppConfig
from basket_analytics.export.exporters import export_ai_ready
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.visualisation.charts import CHART_FILES, VisualisationService
from basket_analytics.visualisation.network import MAX_EDGE_WIDTH

pytestmark = pytest.mark.golden

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_SHUFFLES = 10
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def bars(axes: Axes) -> list[Rectangle]:
    return [patch for patch in axes.patches if isinstance(patch, Rectangle)]


def values(data: object) -> list[float]:
    return [float(value) for value in np.asarray(data)]


@pytest.fixture(scope="module")
def repository(real_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(real_db)


@pytest.fixture(scope="module")
def analytics(repository: BasketRepository) -> BasketAnalytics:
    return BasketAnalytics(repository)


@pytest.fixture(scope="module")
def algorithms(repository: BasketRepository) -> AlgorithmService:
    return AlgorithmService(repository)


@pytest.fixture(scope="module")
def service(analytics: BasketAnalytics, algorithms: AlgorithmService) -> VisualisationService:
    settings = AppConfig.from_file(PROJECT_ROOT / "config.toml").analytics
    return VisualisationService(analytics, algorithms, settings)


@pytest.fixture(scope="module")
def validation(algorithms: AlgorithmService) -> ValidationResult:
    return algorithms.validate_associations(shuffles=GOLDEN_SHUFFLES)


def test_every_chart_is_saved(
    service: VisualisationService, validation: ValidationResult, tmp_path: Path
):
    written = service.save_all(tmp_path / "charts", validation)

    assert list(written) == list(CHART_FILES)
    for path in written.values():
        assert path.read_bytes().startswith(PNG_SIGNATURE)


def test_ch1_top_item(service: VisualisationService):
    axes = service.top_items().axes[0]

    assert len(bars(axes)) == 10  # default_top_n in config.toml
    assert axes.get_yticklabels()[0].get_text() == "whole milk"
    assert bars(axes)[0].get_width() == 2_502


def test_ch2_months(service: VisualisationService):
    baskets = values(service.monthly_baskets().axes[0].get_lines()[0].get_ydata())

    assert len(baskets) == 24
    assert (min(baskets), max(baskets)) == (539, 711)
    assert sum(baskets) == 14_963


def test_ch3_basket_sizes(service: VisualisationService):
    axes = service.basket_sizes().axes[0]

    assert [patch.get_height() for patch in bars(axes)] == [
        205,
        10_012,
        2_727,
        1_273,
        338,
        179,
        113,
        96,
        19,
        1,
    ]


def test_ch4_top_members(service: VisualisationService):
    axes = service.top_members().axes[0]

    assert [patch.get_width() for patch in bars(axes)][:5] == [11] * 5
    assert {label.get_text() for label in axes.get_yticklabels()[:5]} == {
        f"Member {member}" for member in (1379, 2193, 2271, 3737, 4338)
    }


def test_ch5_draws_the_90_edges_of_at_least_50_baskets(service: VisualisationService):
    figure = service.cooccurrence_network()
    figure.draw_without_rendering()
    axes = figure.axes[0]
    edges = next(c for c in axes.collections if isinstance(c, LineCollection))
    widths = values(edges.get_linewidth())

    assert len(edges.get_segments()) == 90
    assert max(widths) == pytest.approx(MAX_EDGE_WIDTH)  # (other vegetables, whole milk) 222
    assert min(widths) == pytest.approx(MAX_EDGE_WIDTH * 50 / 222)
    names = [text.get_text() for text in axes.texts]
    assert len(names) == 29
    assert names == sorted(names)
    plot = axes.get_window_extent()
    for label in axes.texts:  # every name, the longest is 21 characters, fits in the plot
        box = label.get_window_extent()
        assert plot.x0 - 1 <= box.x0 <= box.x1 <= plot.x1 + 1, label.get_text()
        assert plot.y0 - 1 <= box.y0 <= box.y1 <= plot.y1 + 1, label.get_text()


def test_ch6_weekdays_add_up_to_every_basket(service: VisualisationService):
    axes = service.weekday_baskets().axes[0]

    assert len(bars(axes)) == 7
    assert sum(patch.get_height() for patch in bars(axes)) == 14_963


def test_ch7_and_the_validation_store_on_the_real_result(
    service: VisualisationService,
    validation: ValidationResult,
    repository: BasketRepository,
    tmp_path: Path,
):
    store = ValidationStore(tmp_path / "evidence")
    version = repository.data_version()
    store.save(StoredValidation(validation, Scope.BASKET, version))

    loaded = store.load_current(version)

    assert loaded == validation
    assert len(service.observed_vs_shuffled(loaded).axes) == 4


def test_ai_ready_files(analytics: BasketAnalytics, tmp_path: Path):
    features_path, transactions_path = export_ai_ready(analytics, tmp_path / "ai_ready")

    features = pd.read_csv(features_path)
    assert len(features) == 3_898
    assert features["member_id"].is_unique
    assert features["baskets"].sum() == 14_963
    assert features["units"].sum() == 38_765

    transactions = pd.read_csv(transactions_path)
    assert len(transactions) == 14_963
    assert transactions["basket_key"].is_unique
    item_lists = [items.split(";") for items in transactions["items"]]
    assert all(names == sorted(names) for names in item_lists)
    assert all(len(names) == len(set(names)) for names in item_lists)
    assert sum(len(names) for names in item_lists) == 38_006
