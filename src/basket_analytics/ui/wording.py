"""Sentences the dashboard shows, built from service results (docs/02 §5.1, docs/04 §4 and §7.4).

Kept apart from the pages so that each wording can be tested without Streamlit. The texts
describe what customers bought, never sales or revenue, which the data do not contain.
"""

from collections.abc import Mapping

from basket_analytics.algorithms.familywise import (
    BORDERLINE_P_VALUE,
    CLEAR_P_VALUE,
    AdjustedPVerdict,
)
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import Scope
from basket_analytics.analytics.validation_store import SavedState, StoredValidation
from basket_analytics.models import Basket, BasketFilter, ConsoleResult

P_VALUE_DIGITS = 3
"""Significant digits of an adjusted p-value, as on CH-7."""

Z_DECIMALS = 2

_UNIT = {Scope.BASKET: "baskets", Scope.MEMBER: "members"}
"""What is counted when two items are "together" in each scope (FR-4.15)."""

_STATE_TEXT: Mapping[SavedState, str] = {
    SavedState.MISSING: (
        "No validation result has been saved for this scope yet, so the verdict column is "
        "empty. Run the validation below, or `basket-analytics validate` in a terminal."
    ),
    SavedState.STALE: (
        "The saved validation result describes data that have changed since (or was written "
        "by an older version of the program), so it is not used. Run the validation again."
    ),
    SavedState.CURRENT: "The saved validation result describes the data as they are now.",
}

VERDICT_EXPLANATION = (
    "Each verdict compares the pair with shuffled copies of the data that keep every basket's "
    "size and every item's total, so 'within chance' means the two items are bought together "
    "no more often than chance alone would give, and the row then mainly reflects how popular "
    "they are."
)
"""The one-sentence explanation at the top of the Relationships page (docs/02 §5.1)."""

ADJUSTED_P_NOTE = (
    "Adjusted p: the share of shuffles in which some pair of the same family is at least as "
    "far above its chance level as this pair, which allows for the thousands of pairs "
    f"compared. Below {CLEAR_P_VALUE:g} the verdict is beyond chance, below "
    f"{BORDERLINE_P_VALUE:g} borderline, otherwise within chance. A lift at or below 1 means "
    "the items are bought together no more often than if they were independent."
)
"""How to read the annotation columns, under the recommendation table (docs/04 §7.2a)."""


def count_of(count: int, noun: str) -> str:
    """``count`` and ``noun``, the noun in the plural (with ``s``) unless the count is 1."""
    return f"{count:,} {noun}" if count == 1 else f"{count:,} {noun}s"


def filter_description(basket_filter: BasketFilter) -> str:
    """The active criteria of a filter in words, or a note that nothing is filtered."""
    criteria = [
        _criterion("member", basket_filter.member_id),
        _criterion("item name contains", _quoted(basket_filter.item_contains)),
        _criterion("from", basket_filter.date_from),
        _criterion("to", basket_filter.date_to),
        _criterion("year", basket_filter.year),
        _criterion("month", basket_filter.month),
        _criterion("basket size at least", basket_filter.min_size),
        _criterion("basket size at most", basket_filter.max_size),
        _criterion("item in at least this many baskets", basket_filter.min_item_baskets),
    ]
    active = [text for text in criteria if text]
    return "Filters: " + "; ".join(active) if active else "No filters: every basket line."


def page_caption(page: int, pages: int, page_size: int, total: int) -> str:
    """Which lines of how many the current page shows."""
    if total == 0:
        return "No basket line matches these filters."
    first = (page - 1) * page_size + 1
    last = min(page * page_size, total)
    return f"Lines {first:,} to {last:,} of {total:,} matching lines (page {page:,} of {pages:,})."


def empty_recommendations(item: str, min_count: int, scope: Scope) -> str:
    """Why an item has no recommendations, and what to try instead (docs/04 §4)."""
    unit = _UNIT[scope]
    return (
        f"'{item}' does not have enough co-occurrence records at the current threshold: no "
        f"other item shares at least {min_count:,} {unit} with it. Lower the minimum "
        "co-occurrence to see weaker pairs, keeping in mind that pairs seen only a few times "
        "are not reliable."
    )


def validation_finding(result: ValidationResult) -> str:
    """What the strongest frequent pair of a result supports, in one sentence (docs/04 §7.4)."""
    strongest = result.strongest_pair()
    threshold = result.min_pair_count
    if strongest is None or strongest.frequent_adjusted_p is None:
        return (
            f"No pair of items is bought together in at least {threshold:,} baskets, so this "
            "result cannot say whether any pair goes together more often than chance."
        )
    p_value = strongest.frequent_adjusted_p.positive
    verdict = AdjustedPVerdict.of(p_value)
    pair = f"{strongest.first} and {strongest.second}"
    figures = (
        f"z = {strongest.z_score:.{Z_DECIMALS}f}, "
        f"family-wise adjusted p = {p_value:.{P_VALUE_DIGITS}g}"
    )
    if verdict is AdjustedPVerdict.BEYOND_CHANCE:
        return (
            f"Among pairs bought together in at least {threshold:,} baskets, {pair} "
            f"({figures}) is bought together more often than chance would give."
        )
    return (
        f"Among pairs bought together in at least {threshold:,} baskets, no pair is reliably "
        f"bought together more often than chance would give. The strongest, {pair} "
        f"({figures}), is {verdict.value}, which is not enough to claim an association."
    )


def validation_state_text(state: SavedState) -> str:
    """What the state of the saved validation result means for the verdict column."""
    return _STATE_TEXT[state]


def stored_validation_details(stored: StoredValidation) -> str:
    """When and how a saved result was computed."""
    computed = stored.computed_at.strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"Computed {computed} with {stored.shuffles:,} shuffles (seed {stored.seed}); "
        f"frequent pairs share at least {stored.result.min_pair_count:,} {_UNIT[stored.scope]}."
    )


def truncation_notice(result: ConsoleResult) -> str:
    """Tells the user that only the first rows of a longer result are shown (docs/01 §3)."""
    return (
        f"Only the first {result.row_limit:,} rows are shown: the query returned more. "
        "Add a WHERE clause or a LIMIT to narrow it down."
    )


def refresh_question(source: str, counts: Mapping[str, int]) -> str:
    """The warning shown before the database is rebuilt from the CSV file (docs/02 §5.1)."""
    lines = counts.get("basket_items", 0)
    baskets = counts.get("baskets", 0)
    return (
        f"Refreshing rebuilds the whole database from {source}. Every change made on the "
        f"Manage page since the last import will be lost. The database now holds {lines:,} "
        f"basket lines in {baskets:,} baskets. Refresh anyway?"
    )


def new_item_question(name: str) -> str:
    """The warning shown before a line creates an item that does not exist yet (docs/02 §5.1)."""
    return (
        f"There is no item called '{name}' yet. Confirming creates it as a new item, which "
        "stays in the item list for good: the system cannot delete items, so a typing mistake "
        "would remain. Create the new item?"
    )


def rename_question(old_name: str, new_name: str, baskets: int) -> str:
    """The warning shown before an item is renamed everywhere (FR-3.11)."""
    return (
        f"Renaming '{old_name}' to '{new_name}' changes every basket that contains it: "
        f"{count_of(baskets, 'basket')}. Rename it?"
    )


def delete_line_question(basket: Basket, item_name: str) -> str:
    """The warning shown before one line is deleted, saying whether the basket goes too."""
    last = len(basket.lines) == 1
    consequence = (
        " It is the basket's only line, so the basket is deleted as well."
        if last
        else f" The basket keeps its other {count_of(len(basket.lines) - 1, 'line')}."
    )
    return (
        f"Delete '{item_name}' from basket {basket.basket_id} (member {basket.member_id}, "
        f"{basket.basket_date.isoformat()})?{consequence}"
    )


def delete_basket_question(basket: Basket) -> str:
    """The warning shown before a whole basket is deleted, with the number of lines it holds."""
    lines = len(basket.lines)
    return (
        f"Delete basket {basket.basket_id} (member {basket.member_id}, "
        f"{basket.basket_date.isoformat()}) with {count_of(lines, 'line')}? The member and "
        "the items stay."
    )


def _criterion(label: str, value: object) -> str:
    return "" if value is None else f"{label} {value}"


def _quoted(text: str | None) -> str | None:
    return None if text is None else f"'{text}'"
