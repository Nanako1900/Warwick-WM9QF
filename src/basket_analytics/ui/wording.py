"""Sentences the dashboard shows, built from service results.

Kept apart from the pages so that each wording can be tested without Streamlit. The texts
describe what customers bought, never sales or revenue, which the data do not contain.
"""

from collections import Counter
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
from basket_analytics.ui import frames

P_VALUE_DIGITS = 3
"""Significant digits of an adjusted p-value, as on CH-7."""

Z_DECIMALS = 2

_STATE_TEXT: Mapping[SavedState, str] = {
    SavedState.MISSING: (
        "No validation result has been saved for this scope yet, so the verdict column is "
        "empty. Run the validation below, or `basket-analytics validate` in a terminal."
    ),
    SavedState.OTHER_DATABASE: (
        "The saved validation result was computed on another database (a result belongs to "
        "the database it was computed on), so this database has none yet and the verdict "
        "column is empty. Run the validation below."
    ),
    SavedState.STALE: (
        "The data have changed since the saved validation result was computed (or it was "
        "written by an older version of the program), so it is not used. Run the validation "
        "again."
    ),
    SavedState.CURRENT: "The saved validation result describes the data as they are now.",
}

VERDICT_EXPLANATION = (
    "Each verdict compares the pair with shuffled copies of the data that keep every basket's "
    "size and every item's total, so 'within chance' means the data give no evidence that the "
    "two items are bought together more often than chance alone would give, and the row may "
    "then simply reflect how popular they are."
)
"""The one-sentence explanation at the top of the Relationships page."""

NO_ITEMS_MESSAGE = (
    "There are no items to choose from: no basket holds any item, because every basket has "
    "been deleted. Go to the Data page and refresh the dataset to load it again."
)
"""What the Relationships page says when the data hold no basket line."""

REACH_GUIDANCE = (
    "The first step reaches the items that share at least the minimum co-occurrence with the "
    "chosen item, the next step the items that share it with an item of the step before, and "
    "so on; an item without a link at the minimum is never reached. When the steps reach "
    "most of the items that have such a link, the table mainly tells direct neighbours from "
    "items further away."
)
"""How to read the breadth-first table; true for any item and any data (ALG-4)."""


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


def adjusted_p_note(threshold: int, scope: Scope) -> str:
    """How to read the annotation columns, under the recommendation table.

    Args:
        threshold: The validation's frequent-pair threshold: the pairs together at least this
            often are the ones tested.
        scope: What is counted as together.
    """
    return (
        "Adjusted p: the share of shuffles in which some tested pair is at least as far above "
        "its chance level as this pair, which allows for the many pairs compared. Only pairs "
        f"bought together in at least {threshold:,} {scope.unit} are tested ('not tested' "
        "otherwise), because the counts of rarer pairs vary too little over the shuffles for "
        f"their z-scores to mean much. Below {CLEAR_P_VALUE:g} the verdict is beyond chance, "
        f"below {BORDERLINE_P_VALUE:g} borderline (not robust to the number of shuffles), "
        f"otherwise within chance. A lift from {frames.NEAR_INDEPENDENCE_LOW:g} to "
        f"{frames.NEAR_INDEPENDENCE_HIGH:g} reads as near independence: the items are bought "
        "together hardly more or less often than if they were independent (a lift of 1); "
        f"above {frames.NEAR_INDEPENDENCE_HIGH:g} as above independence and below "
        f"{frames.NEAR_INDEPENDENCE_LOW:g} as below independence."
    )


def empty_recommendations(item: str, min_count: int, scope: Scope) -> str:
    """Why an item has no recommendations, and what to try instead."""
    return (
        f"'{item}' does not have enough co-occurrence records at the current threshold: no "
        f"other item shares at least {min_count:,} {scope.unit} with it. Lower the minimum "
        "co-occurrence to see weaker pairs, keeping in mind that pairs seen only a few times "
        "are not reliable."
    )


def reach_counts(hops: Mapping[str, int], steps: int, linked_others: int) -> str:
    """How many of the reachable items the steps reached, in all and at each step (ALG-4).

    Args:
        hops: Each item reached mapped to its distance in steps, the start item at 0.
        steps: The largest number of steps that was asked for; a step that reaches nothing
            new is reported with 0 items.
        linked_others: The items other than the start with at least one link at the
            minimum: the most that any number of steps could reach.
    """
    per_step = Counter(hops.values())
    numbers = range(1, steps + 1)
    total = sum(per_step[step] for step in numbers)
    verb = "is" if total == 1 else "are"
    each = "; step ".join(f"{step}: {count_of(per_step[step], 'item')}" for step in numbers)
    return (
        f"{total:,} of the {linked_others:,} other {'item' if linked_others == 1 else 'items'} "
        f"with a link at this minimum {verb} within {count_of(steps, 'step')}. Step {each}."
    )


def empty_reach(item: str, min_weight: int, scope: Scope) -> str:
    """Why nothing can be reached from an item, and what to try instead (ALG-4)."""
    return (
        f"'{item}' shares at least {min_weight:,} {scope.unit} with no other item, so nothing can "
        "be reached from it at this minimum. Lower the minimum to follow weaker links, keeping "
        "in mind that links seen only a few times are not reliable."
    )


def validation_finding(result: ValidationResult, scope: Scope) -> str:
    """What the strongest frequent pair of a result supports, in one sentence.

    Args:
        result: A result of the permutation null model.
        scope: The scope it was computed at, which says what the threshold counts.
    """
    strongest = result.strongest_pair()
    frequent = f"at least {result.min_pair_count:,} {scope.unit}"
    if strongest is None or strongest.frequent_adjusted_p is None:
        return (
            f"No pair of items is bought together in {frequent}, so this result cannot say "
            "whether any pair goes together more often than chance."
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
            f"Among pairs bought together in {frequent}, {pair} ({figures}) is bought together "
            "more often than chance would give."
        )
    return (
        f"Among pairs bought together in {frequent}, the data give no reliable evidence that "
        f"any pair is bought together more often than chance would give. The strongest, {pair} "
        f"({figures}), is {verdict.value}, which is not enough to claim an association."
    )


def validation_state_text(state: SavedState) -> str:
    """What the state of the saved validation result means for the verdict column."""
    return _STATE_TEXT[state]


def stored_validation_details(stored: StoredValidation) -> str:
    """When and how a saved result was computed, and how many tested pairs get each verdict.

    The counts are those of ``validate``'s summary: the verdicts the recommendation table
    shows, for the pairs of the frequent-pair family.
    """
    computed = stored.computed_at.strftime("%Y-%m-%d %H:%M UTC")
    verdicts = stored.result.verdict_counts()
    counts = ", ".join(
        f"{count:,} {frames.verdict_label(verdict)}" for verdict, count in verdicts.items()
    )
    return (
        f"Computed {computed} with {stored.shuffles:,} shuffles (seed {stored.seed}); "
        f"frequent pairs share at least {stored.result.min_pair_count:,} {stored.scope.unit}. "
        f"Verdicts of the {sum(verdicts.values()):,} pairs tested: {counts}."
    )


def truncation_notice(result: ConsoleResult) -> str:
    """Tells the user that only the first rows of a longer result are shown."""
    return (
        f"Only the first {result.row_limit:,} rows are shown: the query returned more. "
        "Add a WHERE clause or a LIMIT to narrow it down."
    )


def refresh_question(source: str, counts: Mapping[str, int]) -> str:
    """The warning shown before the database is rebuilt from the CSV file."""
    lines = counts.get("basket_items", 0)
    baskets = counts.get("baskets", 0)
    return (
        f"Refreshing rebuilds the whole database from {source}. Every change made on the "
        f"Manage page since the last import will be lost. The database now holds {lines:,} "
        f"basket lines in {baskets:,} baskets. Refresh anyway?"
    )


def new_item_question(name: str) -> str:
    """The warning shown before a line creates an item that does not exist yet."""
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
