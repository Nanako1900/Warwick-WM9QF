"""Tests for DataLoader (FR-2.1)."""

import hashlib
import re
from pathlib import Path

import pytest

from basket_analytics.exceptions import DataLoadError, MissingColumnsError
from basket_analytics.ingestion.loader import REQUIRED_COLUMNS, DataLoader

HEADER = "Member_number,Date,itemDescription\n"


def write_csv(directory: Path, text: str, name: str = "data.csv") -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def loader() -> DataLoader:
    return DataLoader()


def test_load_01_normal_file(loader: DataLoader, tiny_clean_csv: Path):
    loaded = loader.load(tiny_clean_csv)

    assert list(loaded.frame.columns) == list(REQUIRED_COLUMNS)
    assert len(loaded.frame) == 12
    assert loaded.frame.iloc[0].tolist() == ["1", "05-01-2015", "milk"]
    assert loaded.source == tiny_clean_csv
    assert loaded.md5 == hashlib.md5(tiny_clean_csv.read_bytes(), usedforsecurity=False).hexdigest()


def test_load_01_values_are_read_as_text(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, HEADER + "007,05-01-2015,1.50\n")

    row = loader.load(path).frame.iloc[0].tolist()

    assert row == ["007", "05-01-2015", "1.50"]


def test_load_02_missing_file_names_the_path(loader: DataLoader, tmp_path: Path):
    missing = tmp_path / "no_such_file.csv"

    with pytest.raises(DataLoadError, match=r"no_such_file\.csv"):
        loader.load(missing)


def test_load_02_directory_instead_of_file(loader: DataLoader, tmp_path: Path):
    with pytest.raises(DataLoadError, match=re.escape(str(tmp_path))):
        loader.load(tmp_path)


def test_load_03_missing_column_is_named(loader: DataLoader, missing_column_csv: Path):
    with pytest.raises(MissingColumnsError, match="'Date'") as caught:
        loader.load(missing_column_csv)

    assert caught.value.missing == ("Date",)
    assert "missing_column.csv" in str(caught.value)


@pytest.mark.parametrize("separator", [";", "\t"])
def test_a_file_with_another_separator_is_told_to_be_comma_separated(
    loader: DataLoader, tmp_path: Path, separator: str
):
    # Spreadsheet programs set to a European locale save CSV files with semicolons.
    header = separator.join(REQUIRED_COLUMNS)
    path = write_csv(tmp_path, f"{header}\n1808{separator}21-07-2015{separator}milk\n")

    with pytest.raises(MissingColumnsError, match="must be comma-separated") as raised:
        loader.load(path)

    assert raised.value.missing == REQUIRED_COLUMNS


def test_a_comma_separated_file_missing_one_column_gets_no_separator_hint(
    loader: DataLoader, missing_column_csv: Path
):
    with pytest.raises(MissingColumnsError) as raised:
        loader.load(missing_column_csv)

    assert "comma-separated" not in str(raised.value)


def test_load_03_configured_required_columns_are_checked(tiny_clean_csv: Path):
    loader = DataLoader(required_columns=("Member_number", "Date", "itemDescription", "Store"))

    with pytest.raises(MissingColumnsError, match="'Store'"):
        loader.load(tiny_clean_csv)


def test_load_04_header_whitespace_is_stripped(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, " Member_number , Date ,itemDescription \n1,05-01-2015,milk\n")

    loaded = loader.load(path)

    assert list(loaded.frame.columns) == list(REQUIRED_COLUMNS)
    assert len(loaded.frame) == 1


def test_load_04_extra_columns_are_kept(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, "Store," + HEADER.strip() + "\nS1,1,05-01-2015,milk\n")

    loaded = loader.load(path)

    assert list(loaded.frame.columns) == ["Store", *REQUIRED_COLUMNS]


def test_load_04_byte_order_mark_is_ignored(loader: DataLoader, tmp_path: Path):
    path = tmp_path / "bom.csv"
    path.write_bytes(b"\xef\xbb\xbf" + (HEADER + "1,05-01-2015,milk\n").encode("utf-8"))

    assert list(loader.load(path).frame.columns) == list(REQUIRED_COLUMNS)


def test_load_05_empty_file_raises_a_clear_error(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, "")

    with pytest.raises(DataLoadError, match="empty"):
        loader.load(path)


def test_load_05_header_only_gives_an_empty_frame(loader: DataLoader, tmp_path: Path):
    loaded = loader.load(write_csv(tmp_path, HEADER))

    assert list(loaded.frame.columns) == list(REQUIRED_COLUMNS)
    assert loaded.frame.empty


def test_load_06_na_like_item_names_stay_strings(loader: DataLoader, tmp_path: Path):
    rows = "".join(f"1,05-01-2015,{name}\n" for name in ["NA", "null", "None", "N/A", "nan", ""])
    path = write_csv(tmp_path, HEADER + rows)

    items = loader.load(path).frame["itemDescription"].tolist()

    assert items == ["NA", "null", "None", "N/A", "nan", ""]


def test_short_row_gives_empty_strings(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, HEADER + "1,05-01-2015\n")

    assert loader.load(path).frame.iloc[0].tolist() == ["1", "05-01-2015", ""]


@pytest.mark.parametrize(
    "body",
    [
        "1,05-01-2015,milk,extra\n2,05-01-2015,bread\n",  # pandas would shift the columns
        "1,05-01-2015,milk\n2,05-01-2015,bread,extra\n",
    ],
)
def test_row_with_too_many_fields_is_an_error(loader: DataLoader, tmp_path: Path, body: str):
    path = write_csv(tmp_path, HEADER + body)

    with pytest.raises(DataLoadError, match=r"data\.csv"):
        loader.load(path)


def test_unterminated_quote_is_an_error(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, HEADER + '1,05-01-2015,"milk\n')

    with pytest.raises(DataLoadError, match=r"data\.csv"):
        loader.load(path)


def test_file_that_is_not_utf8_is_an_error(loader: DataLoader, tmp_path: Path):
    path = tmp_path / "latin1.csv"
    path.write_bytes((HEADER + "1,05-01-2015,crème\n").encode("latin-1"))

    with pytest.raises(DataLoadError, match="UTF-8"):
        loader.load(path)


def test_blank_and_whitespace_only_lines_are_skipped(loader: DataLoader, tmp_path: Path):
    path = write_csv(tmp_path, HEADER + "1,05-01-2015,milk\n\n2,05-01-2015,bread\n   \n\t\n")

    frame = loader.load(path).frame

    assert len(frame) == 2
    assert frame["itemDescription"].tolist() == ["milk", "bread"]


def test_md5_and_rows_come_from_one_read(
    loader: DataLoader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Regression test (docs/bug_log.md, 2026-12-09): the loader once parsed the file and
    # hashed it in two separate reads, so the digest could describe different bytes.
    on_disk = write_csv(tmp_path, HEADER + "1,05-01-2015,milk\n")
    snapshot = (HEADER + "2,12-01-2015,bread\n").encode("utf-8")
    monkeypatch.setattr(Path, "read_bytes", lambda _self: snapshot)

    loaded = loader.load(on_disk)

    assert loaded.frame.iloc[0].tolist() == ["2", "12-01-2015", "bread"]
    assert loaded.md5 == hashlib.md5(snapshot, usedforsecurity=False).hexdigest()
