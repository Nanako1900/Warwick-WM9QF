"""Unit tests for the dashboard's input checks and sentences (EXT-4)."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from basket_analytics.algorithms.familywise import AdjustedPValues
from basket_analytics.algorithms.validation_results import ValidationResult
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.validation_store import SavedState, StoredValidation
from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import Basket, BasketFilter, BasketLine, ConsoleResult, DataVersion
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import wording
from basket_analytics.ui.form_inputs import (
    FilterInputs,
    basket_filter,
    chosen_item,
    optional_text,
    page_count,
    page_offset,
    query_parameters,
)
from basket_analytics.validation import InputValidator

VALIDATOR = InputValidator()
DAY = date(2015, 1, 5)


def line(item: str, quantity: int = 1) -> BasketLine:
    return BasketLine(2, "2_2015-01-05", 2, DAY, 1, item, quantity)


@pytest.fixture
def result(loaded_db: DatabaseManager) -> ValidationResult:
    service = AlgorithmService(BasketRepository(loaded_db))
    return service.validate_associations(shuffles=5, seed=3, min_pair_count=2)


# --------------------------------------------------------------------------- filter inputs


def test_empty_inputs_filter_nothing():
    assert basket_filter(FilterInputs(), VALIDATOR) == BasketFilter()


def test_every_filter_input_is_checked_and_normalised():
    inputs = FilterInputs(
        member=" 12 ",
        item_contains="  Whole   MILK ",
        date_from="2015-01-01",
        date_to=" 2015-01-31 ",
        year=2015,
        month=1,
        min_size=2,
        max_size=4,
        min_item_baskets=10,
    )

    assert basket_filter(inputs, VALIDATOR) == BasketFilter(
        member_id=12,
        item_contains="whole milk",
        date_from=date(2015, 1, 1),
        date_to=date(2015, 1, 31),
        year=2015,
        month=1,
        min_size=2,
        max_size=4,
        min_item_baskets=10,
    )


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        (FilterInputs(member="12a"), "Member number must be a positive whole number"),
        (FilterInputs(date_from="5/1/2015"), "form YYYY-MM-DD"),
        (
            FilterInputs(date_from="2015-02-01", date_to="2015-01-01"),
            "The 'from' date 2015-02-01 is after the 'to' date 2015-01-01.",
        ),
        (FilterInputs(min_size=5, max_size=2), "smallest basket size 5 is larger"),
        (FilterInputs(item_contains="x" * 101), "at most 100 characters"),
    ],
)
def test_invalid_filter_inputs_are_refused(inputs: FilterInputs, message: str):
    with pytest.raises(InvalidInputError, match=message):
        basket_filter(inputs, VALIDATOR)


def test_chosen_item_is_the_picked_one_unless_new_is_ticked():
    assert chosen_item("milk", False, "ignored", VALIDATOR) == "milk"
    assert chosen_item("milk", True, "  Green  TEA ", VALIDATOR) == "green tea"
    with pytest.raises(InvalidInputError, match="Choose an item from the list"):
        chosen_item(None, False, "tea", VALIDATOR)
    with pytest.raises(InvalidInputError, match="must not be empty"):
        chosen_item(None, True, "   ", VALIDATOR)


def test_query_parameters_normalise_the_item_and_check_n():
    checked = query_parameters({"item": " Sausage ", "n": 5, "metric": "lift"}, VALIDATOR)

    assert checked == {"item": "sausage", "n": 5, "metric": "lift"}
    with pytest.raises(InvalidInputError, match="k"):
        query_parameters({"n": 0}, VALIDATOR)


@pytest.mark.parametrize(
    ("total", "size", "pages"), [(0, 50, 1), (50, 50, 1), (51, 50, 2), (38_006, 50, 761)]
)
def test_page_count(total: int, size: int, pages: int):
    assert page_count(total, size) == pages


def test_page_offset_and_optional_text():
    assert page_offset(1, 50) == 0
    assert page_offset(3, 50) == 100
    assert optional_text("  ") is None
    assert optional_text(" a b ") == "a b"


# --------------------------------------------------------------------------- wording


def test_count_of_uses_the_singular_only_for_one():
    assert wording.count_of(1, "basket") == "1 basket"
    assert wording.count_of(2_363, "basket") == "2,363 baskets"
    assert wording.count_of(0, "line") == "0 lines"


def test_filter_description():
    assert wording.filter_description(BasketFilter()) == "No filters: every basket line."
    described = wording.filter_description(
        BasketFilter(member_id=7, item_contains="milk", year=2015, max_size=3)
    )
    assert described == (
        "Filters: member 7; item name contains 'milk'; year 2015; basket size at most 3"
    )


def test_page_caption():
    assert wording.page_caption(2, 761, 50, 38_006) == (
        "Lines 51 to 100 of 38,006 matching lines (page 2 of 761)."
    )
    assert wording.page_caption(761, 761, 50, 38_006).startswith("Lines 38,001 to 38,006")
    assert wording.page_caption(1, 1, 50, 0) == "No basket line matches these filters."


def test_empty_recommendations_name_the_threshold_and_the_scope():
    message = wording.empty_recommendations("honey", 30, Scope.MEMBER)

    assert "'honey' does not have enough co-occurrence records" in message
    assert "at least 30 members" in message
    assert "Lower the minimum co-occurrence" in message


def test_reach_counts_give_the_share_of_linked_items_and_every_step_including_empty_ones():
    hops = {"bread": 0, "milk": 1, "butter": 1, "jam": 2}

    assert wording.reach_counts(hops, 3, 4) == (
        "3 of the 4 other items with a link at this minimum are within 3 steps. "
        "Step 1: 2 items; step 2: 1 item; step 3: 0 items."
    )
    assert wording.reach_counts({"jam": 0, "milk": 1}, 1, 1) == (
        "1 of the 1 other item with a link at this minimum is within 1 step. Step 1: 1 item."
    )


def test_reach_guidance_holds_for_any_item_and_any_data():
    guidance = wording.REACH_GUIDANCE

    assert not any(character.isdigit() for character in guidance)
    assert "sausage" not in guidance
    assert "never reached" in guidance


def test_the_legend_gives_the_full_wording_of_the_short_verdicts():
    note = wording.adjusted_p_note(30, Scope.BASKET)

    assert "borderline (not robust to the number of shuffles)" in note
    assert "not tested" in note


def test_the_legend_explains_the_band_near_independence():
    note = wording.adjusted_p_note(30, Scope.BASKET)

    assert "A lift from 0.9 to 1.1 reads as near independence" in note
    assert "above 1.1 as above independence and below 0.9 as below independence" in note


@pytest.mark.parametrize(("scope", "unit"), [(Scope.BASKET, "baskets"), (Scope.MEMBER, "members")])
def test_the_legend_says_which_pairs_are_tested_and_why(scope: Scope, unit: str):
    note = wording.adjusted_p_note(30, scope)

    assert f"Only pairs bought together in at least 30 {unit} are tested" in note
    assert "vary too little" in note
    assert "same family" not in note  # one family only: the tested pairs


def test_within_chance_is_explained_as_no_evidence_not_as_proof_of_no_association():
    explanation = wording.VERDICT_EXPLANATION

    assert "no evidence that the two items are bought together more often than chance" in (
        explanation
    )
    assert "no more often than chance" not in explanation


def test_every_saved_state_is_explained_and_another_database_is_named():
    texts = {state: wording.validation_state_text(state) for state in SavedState}

    assert "another database" in texts[SavedState.OTHER_DATABASE]
    assert "changed" in texts[SavedState.STALE]
    assert "another database" not in texts[SavedState.STALE]


def test_empty_reach_names_the_minimum_and_the_scope():
    message = wording.empty_reach("kitchen utensil", 30, Scope.MEMBER)

    assert "'kitchen utensil' shares at least 30 members with no other item" in message
    assert "Lower the minimum" in message


def test_validation_finding_does_not_claim_an_association_within_chance(
    result: ValidationResult,
):
    finding = wording.validation_finding(result, Scope.BASKET)

    assert "the data give no reliable evidence that any pair is bought together more often" in (
        finding
    )
    assert "The strongest, bread and milk (z = 1.79, family-wise adjusted p = 0.5)" in finding
    assert "not enough to claim an association" in finding


def test_validation_finding_for_a_pair_beyond_chance(result: ValidationResult):
    strongest = result.strongest_pair()
    assert strongest is not None
    clear = replace(strongest, frequent_adjusted_p=AdjustedPValues(0.004, 1.0))
    deviations = tuple(
        clear if deviation == strongest else deviation for deviation in result.pair_deviations
    )

    finding = wording.validation_finding(replace(result, pair_deviations=deviations), Scope.BASKET)

    assert finding == (
        "Among pairs bought together in at least 2 baskets, bread and milk (z = 1.79, "
        "family-wise adjusted p = 0.004) is bought together more often than chance would give."
    )


def test_validation_finding_without_frequent_pairs(loaded_db: DatabaseManager):
    service = AlgorithmService(BasketRepository(loaded_db))
    result = service.validate_associations(shuffles=3, seed=1, min_pair_count=30)

    assert wording.validation_finding(result, Scope.BASKET).startswith(
        "No pair of items is bought together in at least 30 baskets"
    )


def test_validation_finding_at_member_scope_counts_members(result: ValidationResult):
    finding = wording.validation_finding(result, Scope.MEMBER)

    assert finding.startswith("Among pairs bought together in at least 2 members,")
    assert "baskets" not in finding


def with_positive_p_values(result: ValidationResult, p_values: list[float]) -> ValidationResult:
    """The result with these positive adjusted p-values for its frequent pairs, in pair order."""
    tested = iter(p_values)
    deviations = tuple(
        deviation
        if deviation.frequent_adjusted_p is None
        else replace(deviation, frequent_adjusted_p=AdjustedPValues(next(tested), 1.0))
        for deviation in result.pair_deviations
    )
    return replace(result, pair_deviations=deviations)


def test_stored_validation_details_count_the_verdicts_the_table_shows(result: ValidationResult):
    # tiny_clean.csv has three pairs in at least 2 baskets: bread-butter, bread-milk, butter-milk.
    counted = with_positive_p_values(result, [0.004, 0.05, 0.5])
    stored = StoredValidation(
        counted, Scope.BASKET, DataVersion("x", 1), datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
    )

    details = wording.stored_validation_details(stored)

    assert details == (
        "Computed 2026-12-12 09:30 UTC with 5 shuffles (seed 3); frequent pairs share at least "
        "2 baskets. Verdicts of the 3 pairs tested: 1 beyond chance, 1 borderline, 1 within "
        "chance."
    )


def test_questions_say_how_much_is_affected():
    two_lines = Basket(2, 2, DAY, (line("jam"), line("milk", 2)))
    one_line = Basket(2, 2, DAY, (line("jam"),))

    assert "keeps its other 1 line." in wording.delete_line_question(two_lines, "jam")
    assert "the basket is deleted as well" in wording.delete_line_question(one_line, "jam")
    assert "with 2 lines?" in wording.delete_basket_question(two_lines)
    assert wording.rename_question("jam", "jelly", 1).endswith("1 basket. Rename it?")
    question = wording.refresh_question("data.csv", {"basket_items": 38_006, "baskets": 14_963})
    assert "38,006 basket lines in 14,963 baskets" in question
    assert "stays in the item list for good" in wording.new_item_question("tea")


def test_truncation_notice_names_the_limit():
    result = ConsoleResult(("a",), ((1,),), truncated=True, row_limit=1_000)

    assert wording.truncation_notice(result).startswith("Only the first 1,000 rows are shown")
