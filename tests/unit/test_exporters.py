"""Tests for the exporters and the AI-ready tables (EXT-1, EXT-2, FR-4.12).

T-EXP-01 to T-EXP-03 and T-AN-10. The AI-ready figures for ``tiny_clean.csv`` are worked out
in tests/fixtures/README.md ("Repeat purchases and AI-ready tables").
"""

from pathlib import Path

import pandas as pd
import pytest

from basket_analytics.analytics.basket_analytics import BasketAnalytics
from basket_analytics.exceptions import ExportError, InvalidInputError
from basket_analytics.export.exporters import (
    AI_READY_FILES,
    EXCEL_SHEET_NAME_LIMIT,
    CsvExporter,
    ExcelExporter,
    ReportExporter,
    ai_ready_tables,
    excel_sheet_names,
    export_ai_ready,
)
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.repository import BasketRepository

MEMBER_FEATURE_COLUMNS = [
    "member_id",
    "baskets",
    "units",
    "distinct_items",
    "first_date",
    "last_date",
]
TRANSACTION_COLUMNS = ["basket_key", "member_id", "basket_date", "items"]


@pytest.fixture
def items() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item": ["whole milk", "rolls/buns", "soda"],
            "units": [2502, 1716, 1514],
            "lift": [1.0, 0.1 + 0.2, 1 / 3],
        }
    )


@pytest.fixture
def members() -> pd.DataFrame:
    return pd.DataFrame({"member_id": [1379, 2193], "baskets": [11, 11]})


@pytest.fixture
def analytics(loaded_db: DatabaseManager) -> BasketAnalytics:
    return BasketAnalytics(BasketRepository(loaded_db))


def read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path)  # pandas 3 parses floats exactly by default


# ------------------------------------------------------------------------------- T-EXP-01


def test_exp_01_csv_round_trip_gives_the_same_table(items: pd.DataFrame, tmp_path: Path):
    target = tmp_path / "items.csv"

    written = CsvExporter().export({"items": items}, target)

    assert written == [target]
    pd.testing.assert_frame_equal(read_csv(target), items)


def test_csv_several_tables_give_one_file_each_in_a_directory(
    items: pd.DataFrame, members: pd.DataFrame, tmp_path: Path
):
    written = CsvExporter().export({"top items": items, "top/members": members}, tmp_path / "out")

    assert written == [tmp_path / "out" / "top_items.csv", tmp_path / "out" / "top_members.csv"]
    pd.testing.assert_frame_equal(read_csv(written[0]), items)
    pd.testing.assert_frame_equal(read_csv(written[1]), members)


def test_csv_table_names_that_collide_are_rejected(
    items: pd.DataFrame, members: pd.DataFrame, tmp_path: Path
):
    with pytest.raises(InvalidInputError, match="top_items"):
        CsvExporter().export({"top items": items, "top/items": members}, tmp_path)


def test_csv_empty_table_keeps_its_header(tmp_path: Path):
    empty = pd.DataFrame({"item": [], "units": []})

    [path] = CsvExporter().export({"empty": empty}, tmp_path / "empty.csv")

    assert path.read_text(encoding="utf-8").strip() == "item,units"


# ------------------------------------------------------------------------------- T-EXP-02


def test_exp_02_excel_has_one_named_sheet_per_table(
    items: pd.DataFrame, members: pd.DataFrame, tmp_path: Path
):
    target = tmp_path / "report.xlsx"

    written = ExcelExporter().export({"Top items": items, "Top members": members}, target)

    assert written == [target]
    sheets = pd.read_excel(target, sheet_name=None)
    assert list(sheets) == ["Top items", "Top members"]
    assert [len(frame) for frame in sheets.values()] == [3, 2]
    pd.testing.assert_frame_equal(sheets["Top items"], items)


def test_excel_sheet_names_follow_excels_rules():
    long_name = "Members who bought the same item in more than one basket"

    names = excel_sheet_names(
        [long_name, "a/b:c*d?e[f]g\\h", "'quoted'", "", "Summary", "SUMMARY", "History"]
    )

    assert names[0] == long_name[:EXCEL_SHEET_NAME_LIMIT]
    assert names[1] == "a_b_c_d_e_f_g_h"
    assert names[2] == "quoted"
    assert names[3] == "Sheet"
    assert names[4] == "Summary"
    assert names[5] == "SUMMARY (2)"  # Excel compares sheet names without case
    assert names[6] == "History_"  # reserved by Excel
    assert all(0 < len(name) <= EXCEL_SHEET_NAME_LIMIT for name in names)


def test_excel_sheet_names_stay_unique_after_truncation():
    base = "x" * 40

    names = excel_sheet_names([base, base + "y", base + "z"])

    assert len({name.lower() for name in names}) == 3
    assert names[1].endswith(" (2)")
    assert names[2].endswith(" (3)")
    assert all(len(name) == EXCEL_SHEET_NAME_LIMIT for name in names)


def test_excel_sheet_with_a_long_name_round_trips(items: pd.DataFrame, tmp_path: Path):
    target = tmp_path / "report.xlsx"
    long_name = "Items bought by the most members in any of their baskets"

    ExcelExporter().export({long_name: items}, target)

    assert list(pd.read_excel(target, sheet_name=None)) == [long_name[:EXCEL_SHEET_NAME_LIMIT]]


# ------------------------------------------------------------------------------- T-EXP-03


@pytest.mark.parametrize(
    ("exporter", "name"), [(CsvExporter(), "table.csv"), (ExcelExporter(), "report.xlsx")]
)
def test_exp_03_missing_directories_are_created(
    exporter: ReportExporter, name: str, items: pd.DataFrame, tmp_path: Path
):
    target = tmp_path / "does" / "not" / "exist" / name

    [written] = exporter.export({"items": items}, target)

    assert written == target
    assert target.is_file()


@pytest.mark.parametrize(
    ("exporter", "name"), [(CsvExporter(), "table.csv"), (ExcelExporter(), "report.xlsx")]
)
def test_io_failure_raises_export_error_naming_the_path(
    exporter: ReportExporter, name: str, items: pd.DataFrame, tmp_path: Path
):
    blocker = tmp_path / "plain_file"
    blocker.write_text("x", encoding="utf-8")

    with pytest.raises(ExportError, match="plain_file"):
        exporter.export({"items": items}, blocker / name)


@pytest.mark.parametrize("exporter", [CsvExporter(), ExcelExporter()])
def test_writing_onto_a_directory_raises_export_error(
    exporter: ReportExporter, items: pd.DataFrame, tmp_path: Path
):
    target = tmp_path / "occupied"
    target.mkdir()

    with pytest.raises(ExportError, match="occupied"):
        exporter.export({"items": items}, target)


@pytest.mark.parametrize("exporter", [CsvExporter(), ExcelExporter()])
def test_nothing_to_export_is_invalid(exporter: ReportExporter, tmp_path: Path):
    with pytest.raises(InvalidInputError):
        exporter.export({}, tmp_path / "nothing")


def test_report_exporter_is_abstract():
    with pytest.raises(TypeError):
        ReportExporter()  # type: ignore[abstract]  # the point: the base cannot be created

    assert issubclass(CsvExporter, ReportExporter)
    assert issubclass(ExcelExporter, ReportExporter)


# ------------------------------------------------------------------------------- T-AN-10


def test_an_10_ai_ready_tables(analytics: BasketAnalytics):
    tables = ai_ready_tables(analytics)

    assert list(tables) == ["member_features", "basket_transactions"]
    assert list(tables["member_features"].columns) == MEMBER_FEATURE_COLUMNS
    assert len(tables["member_features"]) == 3  # members
    assert list(tables["basket_transactions"].columns) == TRANSACTION_COLUMNS
    assert len(tables["basket_transactions"]) == 4  # baskets


def test_an_10_ai_ready_files(analytics: BasketAnalytics, tmp_path: Path):
    directory = tmp_path / "exports" / "ai_ready"

    written = export_ai_ready(analytics, directory)

    assert written == [directory / name for name in AI_READY_FILES]
    assert AI_READY_FILES == ("member_features.csv", "basket_transactions.csv")
    features = pd.read_csv(written[0])
    assert list(features.columns) == MEMBER_FEATURE_COLUMNS
    assert list(features.itertuples(index=False, name=None)) == [
        (1, 2, 7, 4, "2015-01-05", "2015-01-12"),
        (2, 1, 4, 4, "2015-01-05", "2015-01-05"),
        (3, 1, 1, 1, "2015-07-21", "2015-07-21"),
    ]
    transactions = pd.read_csv(written[1])
    assert list(transactions.columns) == TRANSACTION_COLUMNS
    assert list(transactions.itertuples(index=False, name=None)) == [
        ("1_2015-01-05", 1, "2015-01-05", "bread;butter;milk"),
        ("2_2015-01-05", 2, "2015-01-05", "bread;butter;jam;milk"),
        ("1_2015-01-12", 1, "2015-01-12", "bread;eggs;milk"),
        ("3_2015-07-21", 3, "2015-07-21", "eggs"),
    ]
