"""The Relationships page: items bought together, checked against chance (FR-6.7, FR-6.9).

The recommendation table (ALG-1) for a chosen item, k, ranking metric, minimum co-occurrence
and scope, each row with its z-score, adjusted p-value and verdict from the saved validation
result; the validation can be run from here and is saved for later sessions
(FR-4.13). Below it the hub items (ALG-3), the most common pairs (ALG-2) and triples (ALG-5),
the items within a few steps of the chosen item (ALG-4, FR-5.8), and the charts CH-5 and
CH-7. Everything comes from the cached :class:`AlgorithmService`.
"""

from dataclasses import dataclass
from functools import partial

import streamlit as st

from basket_analytics.algorithms.metrics import metric_names
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import Scope
from basket_analytics.analytics.validation_store import SavedState, StoredValidation
from basket_analytics.config import MAX_TOP_N, AppConfig
from basket_analytics.export.exporters import prepare_directory
from basket_analytics.ui import frames, wording
from basket_analytics.ui.cli_queries import EXAMPLE_ITEM
from basket_analytics.ui.web_feedback import flash, guarded, perform, show_flash
from basket_analytics.ui.web_services import (
    DATA_PAGE,
    algorithms,
    analytics,
    current_config,
    repository,
    require_data,
    show_figure,
    show_table,
    validation_store,
    visualisation,
)
from basket_analytics.validation import InputValidator

VALIDATE = "validate"
RECOMMEND = "recommend"
LOWEST_MIN_COUNT = 1
MAX_STEPS = 3  # on the full dataset a third step adds at most a handful of items (ALG-4)
DEFAULT_STEPS = 2
SCOPE_LABELS = {
    Scope.BASKET: "Basket: one member's shopping on one day",
    Scope.MEMBER: "Member: everything one member ever bought",
}

_MIN_COUNT_KEY = "relationships_min_count"
_MIN_WEIGHT_KEY = "relationships_min_weight"

# The state of the saved validation result for a scope, and the result if there is one.
Saved = tuple[SavedState, StoredValidation | None]


@dataclass(frozen=True)
class Choice:
    """What the user asked about."""

    item: str
    k: int
    metric: str
    min_count: int
    scope: Scope


def render() -> None:
    """Draw the Relationships page."""
    config = current_config()
    st.title("Relationships")
    st.info(wording.VERDICT_EXPLANATION)
    if not require_data(config):
        return
    choice = _choose(config)
    if choice is None:
        return
    saved = _saved_validation(config, choice.scope)
    _recommendations(config, choice)
    _validation_section(config, choice.scope, saved)
    _graph_rankings(config, choice)
    _reach(config, choice)
    _charts(config, choice.scope, saved)


def _choose(config: AppConfig) -> Choice | None:
    """The item, k, metric, minimum co-occurrence and scope, checked (EXT-4)."""
    items = guarded(config, RECOMMEND, {}, lambda: _item_names(config), on_render=True)
    if items is None:
        return None
    if not items:
        st.info(wording.NO_ITEMS_MESSAGE)
        st.page_link(DATA_PAGE, label="Go to the Data page", icon=":material/arrow_forward:")
        return None
    item_column, k_column, metric_column, count_column = st.columns(4)
    default_item = items.index(EXAMPLE_ITEM) if EXAMPLE_ITEM in items else 0
    item = item_column.selectbox("Item", items, index=default_item, key="relationships_item")
    k = k_column.number_input(
        "Number of related items (k)",
        min_value=1,
        max_value=MAX_TOP_N,
        value=config.analytics.default_top_n,
        key="relationships_k",
    )
    metrics = metric_names()
    metric = metric_column.selectbox(
        "Rank by",
        metrics,
        index=metrics.index(config.analytics.default_metric),
        key="relationships_metric",
    )
    min_count = count_column.number_input(
        "Minimum co-occurrence",
        min_value=LOWEST_MIN_COUNT,
        value=config.analytics.min_pair_count,
        key=_MIN_COUNT_KEY,
    )
    scope = st.radio(
        "What counts as together",
        list(SCOPE_LABELS),
        format_func=SCOPE_LABELS.__getitem__,
        horizontal=True,
        key="relationships_scope",
    )
    validator = InputValidator()
    params = {"item": item, "k": k, "metric": metric, "min_count": min_count}
    checked_k = guarded(
        config, RECOMMEND, params, lambda: validator.validate_top_k(int(k)), on_render=True
    )
    if checked_k is None:
        return None
    return Choice(str(item), checked_k, str(metric), int(min_count), Scope(scope))


def _item_names(config: AppConfig) -> list[str]:
    """Every item that appears in a basket, A to Z."""
    return sorted(str(name) for name in analytics(config).top_items()["item"])


def _saved_validation(config: AppConfig, scope: Scope) -> Saved:
    """The state of the saved result; a current one annotates the recommendations."""
    store = validation_store(config)

    def read() -> Saved:
        version = repository(config).data_version()
        state = store.state(version, scope)
        stored = None if state is SavedState.MISSING else store.load(scope)
        if state is SavedState.CURRENT and stored is not None:
            algorithms(config).adopt_validation(stored.result, stored.data_version, scope)
        return state, stored

    saved = guarded(config, VALIDATE, {"scope": scope.value}, read, on_render=True)
    return (SavedState.MISSING, None) if saved is None else saved


def _recommendations(config: AppConfig, choice: Choice) -> None:
    """The recommendation table, or why there is none.

    The rows carry the verdicts of the saved validation if :func:`_saved_validation` found a
    current one; the finding for the whole dataset is shown with the validation, not here.
    """
    st.subheader(f"Bought together with {choice.item}")
    params = {"item": choice.item, "k": choice.k, "metric": choice.metric}
    rows = guarded(
        config,
        RECOMMEND,
        {**params, "min_count": choice.min_count, "scope": choice.scope.value},
        lambda: algorithms(config).recommend(
            choice.item, choice.k, choice.metric, choice.min_count, choice.scope
        ),
        on_render=True,
    )
    if rows is None:
        return
    if not rows:
        st.warning(wording.empty_recommendations(choice.item, choice.min_count, choice.scope))
        if choice.min_count > LOWEST_MIN_COUNT:
            st.button(
                f"Lower the minimum co-occurrence to {LOWEST_MIN_COUNT}",
                key="relationships_lower",
                on_click=_lower_min_count,
            )
        return
    show_table(
        frames.recommendation_frame(rows, choice.scope), formats=frames.RECOMMENDATION_FORMATS
    )
    validated = rows[0].pair_threshold  # the same for every row
    threshold = config.validation.pair_threshold if validated is None else validated
    st.caption(
        f"Ranked by {choice.metric}; ties by name. Every row shows the co-occurrence count, "
        "confidence and lift whatever the ranking. "
        + wording.adjusted_p_note(threshold, choice.scope)
    )


def _lower_min_count() -> None:
    """Set the minimum co-occurrence box to its lowest value."""
    st.session_state[_MIN_COUNT_KEY] = LOWEST_MIN_COUNT


def _validation_section(config: AppConfig, scope: Scope, saved: Saved) -> None:
    """The state of the saved result and the button that runs the validation again."""
    st.subheader("Validation against shuffled data")
    show_flash(VALIDATE)
    state, stored = saved
    st.markdown(f"**State: {state.value}.** {wording.validation_state_text(state)}")
    if state is SavedState.CURRENT and stored is not None:
        finding = wording.validation_finding(stored.result, stored.scope)
        st.markdown(f"**For the whole dataset:** {finding}")
    if stored is not None:
        st.caption(wording.stored_validation_details(stored))
    settings = config.validation
    label = f"Run the validation ({settings.shuffles:,} shuffles, {scope.value} scope)"
    if not st.button(label, key="run_validation", icon=":material/shuffle:"):
        return
    spinner = (
        f"Shuffling the data {settings.shuffles:,} times. On the full dataset 1,000 shuffles "
        "take some tens of seconds, longer at the member scope; the page waits until they are "
        "done."
    )
    params = {"scope": scope.value, "shuffles": settings.shuffles, "seed": settings.seed}
    with st.spinner(spinner, show_time=True):
        outcome = perform(config, VALIDATE, params, partial(_validate, config, scope))
    flash(VALIDATE, outcome)
    st.rerun()


def _validate(config: AppConfig, scope: Scope) -> str:
    """Run the null model with the configured settings and save the result.

    The evidence directory is checked first, so that a destination that cannot be written
    fails before the shuffles rather than after them.
    """
    settings = config.validation
    store = validation_store(config)
    version = repository(config).data_version()
    prepare_directory(store.path(scope).parent)
    result = algorithms(config).validate_associations(
        settings.shuffles, settings.seed, scope, settings.pair_threshold
    )
    path = store.save(StoredValidation(result, scope, version))
    return f"Validation saved to {path.name}. {wording.validation_finding(result, scope)}"


def _graph_rankings(config: AppConfig, choice: Choice) -> None:
    """Hub items, the most common pairs and triples, at the chosen scope and k."""
    service = algorithms(config)
    scope, k, min_count = choice.scope, choice.k, choice.min_count
    hubs_column, pairs_column = st.columns(2)
    with hubs_column:
        st.subheader("Hub items")
        st.caption(
            f"Items with the largest weighted degree: shared {scope.unit} summed over pairs."
        )
        hubs = guarded(
            config, "hub_items", {"k": k}, lambda: service.hub_items(k, scope), on_render=True
        )
        if hubs is not None:
            show_table(frames.hubs_frame(hubs))
    with pairs_column:
        st.subheader("Most common pairs")
        st.caption(f"Pairs bought together at least {min_count:,} times.")
        pairs = guarded(
            config,
            "top_pairs",
            {"k": k},
            lambda: service.top_pairs(k, min_count, scope),
            on_render=True,
        )
        if pairs is not None:
            show_table(frames.pairs_frame(pairs, scope), "No pair reaches the minimum.")
    st.subheader("Most common triples")
    triples = guarded(
        config,
        "triples",
        {"k": k},
        lambda: service.frequent_triples(k, min_count, scope),
        on_render=True,
    )
    if triples is not None:
        show_table(frames.triples_frame(triples, scope), "No three items reach the minimum.")


def _reach(config: AppConfig, choice: Choice) -> None:
    """The items within a few steps of the chosen one over strong links (ALG-4, FR-5.8)."""
    st.subheader(f"Within a few steps of {choice.item}")
    st.caption(wording.REACH_GUIDANCE)
    steps_column, weight_column = st.columns(2)
    steps = steps_column.number_input(
        "Steps", min_value=1, max_value=MAX_STEPS, value=DEFAULT_STEPS, key="relationships_steps"
    )
    min_weight = weight_column.number_input(
        "Minimum co-occurrence of each link",
        min_value=LOWEST_MIN_COUNT,
        value=config.analytics.bfs_min_weight,
        key=_MIN_WEIGHT_KEY,
    )
    params = {
        "item": choice.item,
        "steps": steps,
        "min_weight": min_weight,
        "scope": choice.scope.value,
    }
    hops = guarded(
        config,
        "related_within",
        params,
        lambda: algorithms(config).related_within(choice.item, steps, min_weight, choice.scope),
        on_render=True,
    )
    if hops is None:
        return
    table = frames.reach_frame(hops)
    if table.empty:
        st.warning(wording.empty_reach(choice.item, min_weight, choice.scope))
        if min_weight > LOWEST_MIN_COUNT:
            st.button(
                f"Lower the minimum to {LOWEST_MIN_COUNT}",
                key="relationships_reach_lower",
                on_click=_lower_min_weight,
            )
        return
    linked = guarded(
        config,
        "linked_items",
        params,
        lambda: algorithms(config).linked_items(min_weight, choice.scope),
        on_render=True,
    )
    if linked is not None:
        st.caption(wording.reach_counts(hops, steps, linked - 1))  # all but the chosen item
    show_table(table)


def _lower_min_weight() -> None:
    """Set the reach section's minimum to its lowest value, as for the recommendations."""
    st.session_state[_MIN_WEIGHT_KEY] = LOWEST_MIN_COUNT


def _charts(config: AppConfig, scope: Scope, saved: Saved) -> None:
    """CH-5, the co-occurrence network (always by basket), and CH-7 for the chosen scope."""
    charts = visualisation(config)
    state, stored = saved
    current: ValidationResult | None = (
        stored.result if state is SavedState.CURRENT and stored is not None else None
    )
    network_column, null_column = st.columns(2)
    with network_column:
        network = guarded(
            config, "chart", {"chart": "CH-5"}, charts.cooccurrence_network, on_render=True
        )
        if network is not None:
            show_figure(network, "Network of items bought together in many baskets.")
    with null_column:
        null = guarded(
            config,
            "chart",
            {"chart": "CH-7", "scope": scope.value},
            lambda: charts.observed_vs_shuffled(current, scope),
            on_render=True,
        )
        if null is not None:
            show_figure(null, "Histograms of each indicator over the shuffles, real value marked.")


render()
