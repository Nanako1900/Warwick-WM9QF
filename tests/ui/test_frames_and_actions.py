"""Unit tests for the dashboard's tables and the Manage page's plans (FR-6.5)."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from basket_analytics.activity_log import ActivityRecord
from basket_analytics.algorithms.familywise import AdjustedPVerdict
from basket_analytics.algorithms.graph import Edge
from basket_analytics.algorithms.recommend import HubItem, ItemTriple
from basket_analytics.analytics.algorithm_service import AlgorithmService, Scope
from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.exceptions import InvalidInputError, RecordConflictError
from basket_analytics.models import (
    BasketFilter,
    CleaningReport,
    ImportRun,
    ImportRunInfo,
    QueryResult,
    StepRowCount,
)
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import frames, manage_actions
from basket_analytics.ui.manage_actions import ItemInputs

EXISTING_MILK = ItemInputs("milk", False, "")


@pytest.fixture
def repository(loaded_db: DatabaseManager) -> BasketRepository:
    return BasketRepository(loaded_db)


# --------------------------------------------------------------------------- tables


def test_lines_frame_has_the_line_fields_and_iso_dates(repository: BasketRepository):
    table = frames.lines_frame(repository.get_basket(4).lines)

    assert list(table.columns) == list(frames.LINE_COLUMNS)
    assert table.values.tolist() == [[4, "3_2015-07-21", 3, "2015-07-21", 3, "eggs", 1]]
    assert list(frames.lines_frame([]).columns) == list(frames.LINE_COLUMNS)


def test_recommendation_frame_without_and_with_validation(repository: BasketRepository):
    service = AlgorithmService(repository)
    plain = frames.recommendation_frame(service.recommend("milk", 4, "count"), Scope.BASKET)
    service.validate_associations(shuffles=5, seed=3, min_pair_count=2)
    rows = service.recommend("milk", 4, "count", scope=Scope.BASKET)
    annotated = frames.recommendation_frame(rows, Scope.BASKET)

    assert list(plain.columns) == [
        "item",
        "baskets_together",
        "confidence",
        "lift",
        "lift_reading",
        "z_score",
        "adjusted_p",
        "verdict",
    ]
    assert plain["verdict"].tolist() == [frames.NOT_VALIDATED] * 4
    assert plain["z_score"].isna().all()
    # bread 3 and butter 2 are tested (threshold 2); eggs and jam share 1 basket with milk.
    assert annotated["item"].tolist() == ["bread", "butter", "eggs", "jam"]
    assert annotated["adjusted_p"].tolist()[:2] == [row.adjusted_p for row in rows[:2]]
    assert annotated["adjusted_p"][2:].isna().all()
    assert annotated["z_score"].notna().all()
    assert annotated["verdict"].tolist() == ["within chance"] * 2 + [frames.NOT_TESTED] * 2


def test_an_untested_pair_is_labelled_apart_from_a_missing_validation(
    repository: BasketRepository,
):
    service = AlgorithmService(repository)
    service.validate_associations(shuffles=5, seed=3, scope=Scope.MEMBER, min_pair_count=3)
    rows = service.recommend("milk", 4, "count", scope=Scope.MEMBER)

    verdicts = frames.recommendation_frame(rows, Scope.MEMBER)["verdict"].tolist()

    assert verdicts == [frames.NOT_TESTED] * 4  # milk shares at most 2 members with any item
    assert frames.NOT_TESTED == "not tested"
    assert frames.NOT_TESTED != frames.NOT_VALIDATED


def test_the_untested_label_is_no_wider_than_the_other_verdicts():
    # The verdict column is sized by its longest text, and the widest recommendation tables
    # (long item names, k = 50) only just fit the page at 1440 px with the other verdicts.
    longest = max(
        len(frames.NOT_VALIDATED), *(len(frames.verdict_label(v)) for v in AdjustedPVerdict)
    )

    assert len(frames.NOT_TESTED) <= longest


@pytest.mark.parametrize(
    ("lift", "reading"),
    [
        (1.0001, frames.NEAR_INDEPENDENCE),
        (1.0, frames.NEAR_INDEPENDENCE),
        (frames.NEAR_INDEPENDENCE_HIGH, frames.NEAR_INDEPENDENCE),
        (1.1001, frames.ABOVE_INDEPENDENCE),
        (1.45, frames.ABOVE_INDEPENDENCE),
        (frames.NEAR_INDEPENDENCE_LOW, frames.NEAR_INDEPENDENCE),
        (0.8999, frames.BELOW_INDEPENDENCE),
        (0.77, frames.BELOW_INDEPENDENCE),
    ],
)
def test_lift_reading_has_a_band_near_independence(lift: float, reading: str):
    assert (frames.NEAR_INDEPENDENCE_LOW, frames.NEAR_INDEPENDENCE_HIGH) == (0.9, 1.1)
    assert frames.lift_reading(lift) == reading


def test_the_lift_readings_do_not_widen_their_column():
    # The widest recommendation table only just fits the page at 1440 px with the earlier
    # longest reading, "not above independence".
    readings = (frames.ABOVE_INDEPENDENCE, frames.NEAR_INDEPENDENCE, frames.BELOW_INDEPENDENCE)

    assert max(len(reading) for reading in readings) <= len("not above independence")


def test_member_scope_names_the_count_column_after_members():
    table = frames.recommendation_frame([], Scope.MEMBER)
    pairs = frames.pairs_frame([Edge("a", "b", 3)], Scope.MEMBER)
    triples = frames.triples_frame([ItemTriple(("a", "b", "c"), 2)], Scope.BASKET)

    assert "members_together" in table.columns
    assert pairs.values.tolist() == [["a", "b", 3]]
    assert list(pairs.columns) == ["item_a", "item_b", "members_together"]
    assert triples.values.tolist() == [["a", "b", "c", 2]]
    assert frames.hubs_frame([HubItem("milk", 7, 4)]).values.tolist() == [["milk", 7, 4]]


def test_statistics_tables_for_the_exports(repository: BasketRepository):
    tables = frames.statistics_tables(BasketAnalytics(repository), 2)

    assert list(tables) == [
        "overview",
        "top_items",
        "bottom_items",
        "top_members",
        "repeat_purchasers",
        "monthly_baskets",
        "basket_sizes",
        "top_pairs",
    ]
    assert tables["overview"].iloc[0].to_dict() == {
        "units": 12,
        "basket_lines": 11,
        "members": 3,
        "items": 5,
        "baskets": 4,
        "first_date": "2015-01-05",
        "last_date": "2015-07-21",
    }
    assert len(tables["top_items"]) == 2
    assert len(tables["basket_sizes"]) == 3


def test_import_and_cleaning_tables():
    info = ImportRunInfo(
        "tiny.csv", "0" * 32, datetime(2026, 12, 9, 10, 30, tzinfo=UTC), 12, 0, 1, 11
    )
    report = CleaningReport(
        raw_rows=12,
        basket_lines=11,
        steps=(StepRowCount("merge duplicates", 12, 11),),
        missing_values=0,
        invalid_members=0,
        invalid_dates=0,
        invalid_items=0,
        duplicate_groups=1,
        merged_duplicates=1,
        normalised_names=((" Bread ", "bread"),),
        quantity_distribution=((1, 10), (2, 1)),
    )

    sources = frames.import_sources_frame([ImportRun(1, info)])
    counts = frames.import_counts_frame([ImportRun(1, info)])
    summary = frames.cleaning_summary_frame(report)

    assert sources.values.tolist() == [[1, "2026-12-09 10:30:00", "tiny.csv", "0" * 32]]
    assert list(sources.columns) == ["run_id", "imported_at_utc", "source_file", "source_md5"]
    assert counts.values.tolist() == [[1, 12, 0, 1, 11]]
    assert list(counts.columns) == [
        "run_id",
        "raw_rows",
        "rejected_rows",
        "merged_duplicates",
        "basket_lines",
    ]
    figures = dict(zip(summary["figure"], summary["value"], strict=True))
    assert figures["Units (sum of quantity)"] == 12
    assert figures["Rejected: invalid item name"] == 0
    assert frames.cleaning_steps_frame(report).values.tolist() == [["merge duplicates", 12, 11]]
    assert frames.quantity_frame(report).values.tolist() == [[1, 10], [2, 1]]
    # Quoted as on the command line, so leading and trailing spaces can be seen.
    assert frames.normalised_names_frame(report).values.tolist() == [["' Bread '", "'bread'"]]
    assert frames.table_counts_frame({"items": 5}).values.tolist() == [["items", 5]]


def test_reach_frame_lists_the_reachable_items_nearest_first_without_the_start():
    table = frames.reach_frame({"bread": 0, "milk": 1, "jam": 2, "butter": 1})

    assert list(table.columns) == ["item", "steps"]
    assert table.values.tolist() == [["butter", 1], ["milk", 1], ["jam", 2]]
    assert frames.reach_frame({"jam": 0}).empty


def test_console_frame_keeps_duplicated_column_names_apart():
    table = frames.console_frame(QueryResult(("n", "n", "x"), ((1, 2, None),)))

    assert list(table.columns) == ["n", "n (2)", "x"]
    assert table.iloc[0, 1] == 2


def test_console_frame_keeps_whole_numbers_whole_in_a_column_with_nulls():
    table = frames.console_frame(QueryResult(("month", "change"), (("a", None), ("b", -42))))

    assert table["change"].tolist() == [None, -42]
    assert isinstance(table["change"].tolist()[1], int)


def test_columns_with_nulls_become_text_with_null_and_the_command_line_formats():
    table = pd.DataFrame(
        {
            "month": ["2014-01", "2014-02"],
            "change": pd.Series([None, -1042], dtype=object),  # as console_frame builds it
            "member_id": pd.Series([None, 1042], dtype=object),
            "lift": [None, 1.44661],
            "z_score": [None, 4.1612],
            "baskets": [665, 1623],
        }
    )

    shown, numeric = frames.with_visible_nulls(table, {"z_score": "%.2f"})

    assert shown["change"].tolist() == ["NULL", "-1,042"]
    assert shown["member_id"].tolist() == ["NULL", "1042"]
    assert shown["lift"].tolist() == ["NULL", "1.4466"]
    assert shown["z_score"].tolist() == ["NULL", "4.16"]
    assert shown["baskets"].tolist() == [665, 1623]  # no null: left as numbers
    assert shown["month"].tolist() == ["2014-01", "2014-02"]
    assert numeric == ["change", "member_id", "lift", "z_score"]
    assert table["change"].isna().tolist() == [True, False]  # the input is not changed


def test_a_table_without_nulls_is_returned_as_it_is():
    table = pd.DataFrame({"item": ["jam"], "units": [3]})

    shown, numeric = frames.with_visible_nulls(table, {})

    assert shown is table
    assert numeric == []


def test_text_columns_are_given_a_width_that_fits_their_longest_text():
    # Streamlit sizes a text column by measuring a sample of its cells and cut "not above
    # independence" to "not above independen"; an explicit width keeps the whole text.
    table = pd.DataFrame(
        {
            "lift_reading": ["above independence", "not above independence"],
            "lift": [1.2, 0.9],
            "verdict": ["borderline", "within chance"],
            "detail": ["x" * 100, "y"],
        }
    )

    widths = frames.text_column_widths(table)

    assert widths == {"lift_reading": 22 * 8 + 24, "verdict": 13 * 8 + 24, "detail": 500}


def test_the_activity_log_fits_the_page_by_cutting_params_and_detail():
    # At 1440 px the filter of a Browse export, in params, pushed result to the edge of the
    # page (only "s" of "success" showed) and detail out of view.
    records = [
        ActivityRecord(
            "2026-12-12 04:46:07,610",
            "INFO",
            "export_filtered_csv",
            "filter=BasketFilter(member_id=4572, item_contains='milk', date_from=datetime.date("
            "2015, 8, 1), date_to=datetime.date(2015, 10, 31), year=None, month=None, "
            "min_size=None, max_size=None, min_item_baskets=None)",
            "success",
            "Exported 4 lines to exports/filtered_basket_lines.csv.",
        ),
        ActivityRecord("2026-12-12 04:50:10,575", "WARNING", "add_line", "-", "failure", "x" * 200),
    ]
    table = frames.records_frame(records)
    kept = ["timestamp", "level", "operation", "result"]

    natural = frames.text_column_widths(table)
    widths = frames.text_column_widths(table, frames.RECORD_FITTED_COLUMNS)

    assert list(table.columns) == [*kept, "params", "detail"]
    assert sum(widths.values()) <= frames.PAGE_WIDTH_PX < sum(natural.values())
    assert {name: widths[name] for name in kept} == {name: natural[name] for name in kept}
    assert widths["params"] < natural["params"]
    assert widths["detail"] < natural["detail"]


def test_fitted_columns_share_what_the_others_leave_but_keep_their_header():
    short = pd.DataFrame({"fixed": ["f" * 50], "params": ["-"], "detail": ["d" * 100]})
    crowded = pd.DataFrame({"a": ["a" * 100], "b": ["b" * 100], "params": ["p" * 100]})

    widths = frames.text_column_widths(short, ("params", "detail"))
    crowded_widths = frames.text_column_widths(crowded, ("params",))

    # params needs only its header, so detail gets the rest of the page.
    assert widths == {"fixed": 424, "params": 72, "detail": frames.PAGE_WIDTH_PX - 424 - 72}
    assert crowded_widths["params"] == len("params") * 8 + 24


def test_verdicts_are_short_in_the_table():
    assert [frames.verdict_label(verdict) for verdict in AdjustedPVerdict] == [
        "beyond chance",
        "borderline",
        "within chance",
    ]


def test_indicator_and_record_frames(repository: BasketRepository):
    result = AlgorithmService(repository).validate_associations(shuffles=3, seed=1)
    record = ActivityRecord("2026-12-09 10:30:00,000", "INFO", "ingest", "-", "success", "ok")

    indicators = frames.indicator_frame(result)

    assert list(indicators.columns) == list(frames.INDICATOR_COLUMNS)
    assert indicators["measure"].tolist()[:3] == ["pairs", "lift_above_one", "max_lift"]
    assert len(indicators) == len(result.comparisons) + len(result.composition)
    assert frames.records_frame([record]).iloc[0]["operation"] == "ingest"
    assert isinstance(frames.records_frame([]), pd.DataFrame)


# --------------------------------------------------------------------------- Manage plans


def test_adding_a_line_with_an_existing_item_runs_without_a_question(
    repository: BasketRepository,
):
    plan = manage_actions.plan_add_line(repository, "7", "2015-02-28", EXISTING_MILK, 2)

    assert plan.question is None
    assert plan.action() == (
        "Added 2 units of 'milk' to basket 5 (member 7, 2015-02-28); the line now has quantity 2."
    )


def test_adding_a_line_with_a_new_item_asks_first(repository: BasketRepository):
    plan = manage_actions.plan_add_line(
        repository, "7", "2015-02-28", ItemInputs(None, True, "Tea"), 1
    )

    assert plan.question is not None
    assert "There is no item called 'tea' yet" in plan.question
    assert "tea" not in repository.item_ids()  # nothing happens until the action runs
    plan.action()
    assert "tea" in repository.item_ids()


@pytest.mark.parametrize(
    ("member", "day", "quantity", "message"),
    [
        ("0", "2015-02-28", 1, "Member number"),
        ("7", "28-02-2015", 1, "YYYY-MM-DD"),
        ("7", "2015-02-28", 0, "Quantity"),
    ],
)
def test_add_line_inputs_are_checked_before_anything_runs(
    repository: BasketRepository, member: str, day: str, quantity: int, message: str
):
    with pytest.raises(InvalidInputError, match=message):
        manage_actions.plan_add_line(repository, member, day, EXISTING_MILK, quantity)
    assert repository.count_lines(BasketFilter()) == 11


@pytest.mark.parametrize("day", ["1999-12-31", "1900-01-01", "9999-12-31"])
def test_add_line_refuses_a_day_before_2000_or_after_today(repository: BasketRepository, day: str):
    with pytest.raises(InvalidInputError, match=rf"from 2000-01-01 to today \(.*\), got {day}\.$"):
        manage_actions.plan_add_line(repository, "7", day, EXISTING_MILK, 1)
    assert repository.count_lines(BasketFilter()) == 11


def test_line_plans_need_a_line(repository: BasketRepository):
    with pytest.raises(InvalidInputError, match="Choose a line"):
        manage_actions.plan_update_quantity(repository, None, 2)
    with pytest.raises(InvalidInputError, match="Choose a line"):
        manage_actions.plan_replace_item(repository, None, EXISTING_MILK)


def test_replace_with_a_new_item_asks_first(repository: BasketRepository):
    jam = next(line for line in repository.get_basket(2).lines if line.item_name == "jam")

    plan = manage_actions.plan_replace_item(repository, jam, ItemInputs(None, True, "Honey"))

    assert plan.question is not None
    assert plan.action() == "Basket 2 now has 'honey' instead of 'jam' (quantity 1)."


def test_rename_plan_counts_the_baskets_and_renames_only_when_run(
    repository: BasketRepository,
):
    plan = manage_actions.plan_rename_item(repository, repository.item_ids(), "milk", "Whole Milk")

    assert plan.question is not None
    assert "3 baskets" in plan.question
    assert "milk" in repository.item_ids()
    assert plan.action() == "Renamed 'milk' to 'whole milk' in every basket."
    with pytest.raises(InvalidInputError, match="Choose the item"):
        manage_actions.plan_rename_item(repository, repository.item_ids(), None, "x")


def test_rename_to_a_taken_name_fails_when_run(repository: BasketRepository):
    plan = manage_actions.plan_rename_item(repository, repository.item_ids(), "milk", "bread")

    with pytest.raises(RecordConflictError):
        plan.action()


def test_deleting_the_last_line_says_the_basket_goes_too(repository: BasketRepository):
    basket = repository.get_basket(4)  # eggs only

    plan = manage_actions.plan_delete_line(repository, basket, basket.lines[0])

    assert plan.question is not None
    assert "so the basket is deleted as well" in plan.question
    assert plan.action().endswith("It was the basket's last line, so the basket was deleted too.")
    assert repository.table_counts()["baskets"] == 3


def test_delete_basket_plan(repository: BasketRepository):
    plan = manage_actions.plan_delete_basket(repository, repository.get_basket(2))

    assert plan.question is not None
    assert plan.action() == "Deleted basket 2 and its 4 lines."
    assert repository.count_lines(BasketFilter(date_from=date(2015, 1, 5))) == 7
