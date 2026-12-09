"""The SQL console and the ``queries`` subcommand on the real dataset (docs/01 §3, docs/03 §4).

Uses the configured limits from ``config.toml`` (1,000 rows, 2 seconds). Attacks run against
a copy of the session database, never against ``real_db`` itself, so that a defect could not
spoil the other golden tests. The two control tests show, on another copy, why the
restrictions are needed: a plain ``mode=ro`` connection can be written through ``ATTACH``
and copied with ``VACUUM INTO``, as docs/01 §3 says.
"""

import csv
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from tests.support.console import assert_refused, snapshot

from basket_analytics.config import AppConfig
from basket_analytics.exceptions import QueryError
from basket_analytics.storage.console import SqlConsole
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.ui.cli import main

pytestmark = pytest.mark.golden

PROJECT_CONFIG = Path(__file__).resolve().parents[2] / "config.toml"
REAL_ITEMS = 167
REAL_LINES = 38_006
# The time limit is checked every 1,000 virtual-machine instructions; the grace only absorbs
# a slow or busy test machine.
TIMEOUT_GRACE_SECS = 1.5
VIEW_ALIASES = {"b": "baskets", "bi": "basket_items", "i": "items"}
TRANSACTION_TABLES = {"baskets", "basket_items"}


@pytest.fixture(scope="module")
def settings() -> AppConfig:
    return AppConfig.from_file(PROJECT_CONFIG)


@pytest.fixture
def real_copy(real_db: DatabaseManager, tmp_path: Path) -> DatabaseManager:
    """A private copy of the real database, alone in its own directory."""
    shutil.copyfile(real_db.path, tmp_path / "basket.db")
    return DatabaseManager(tmp_path / "basket.db")


def console_for(database: DatabaseManager, settings: AppConfig) -> SqlConsole:
    return SqlConsole(
        database,
        row_limit=settings.ui.sql_row_limit,
        timeout_secs=settings.ui.sql_timeout_secs,
    )


def count_items(database: DatabaseManager) -> int:
    with database.connection() as connection:
        return int(connection.execute("SELECT COUNT(*) FROM items").fetchone()[0])


# --------------------------------------------------------------------------- controls


def test_read_only_mode_alone_lets_attach_write(real_copy: DatabaseManager):
    path = real_copy.path.as_posix()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None)
    try:
        connection.execute(f"ATTACH DATABASE '{path}' AS rw")
        connection.execute("DELETE FROM rw.basket_items")
    finally:
        connection.close()

    with real_copy.connection() as check:
        assert check.execute("SELECT COUNT(*) FROM basket_items").fetchone() == (0,)


def test_read_only_mode_alone_lets_vacuum_into_copy_the_data(real_copy: DatabaseManager):
    target = real_copy.path.parent / "copied.db"
    path = real_copy.path.as_posix()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None)
    try:
        connection.execute(f"VACUUM INTO '{target.as_posix()}'")
    finally:
        connection.close()

    assert target.exists()


# --------------------------------------------------------------------------- the console


def test_sql_03_attach_then_delete_is_refused_on_the_real_data(
    real_copy: DatabaseManager, settings: AppConfig
):
    console = console_for(real_copy, settings)
    same_file = real_copy.path.as_posix()

    assert_refused(console, real_copy, f"ATTACH DATABASE '{same_file}' AS rw", "not authorized")
    assert_refused(console, real_copy, "DELETE FROM rw.items")
    assert_refused(console, real_copy, f"VACUUM INTO '{same_file}.copy'", "authoriz")

    assert count_items(real_copy) == REAL_ITEMS


def test_sql_05_real_rows_beyond_the_configured_limit_are_cut(
    real_db: DatabaseManager, settings: AppConfig
):
    console = console_for(real_db, settings)

    lines = console.execute("SELECT * FROM v_basket_lines")
    members = console.run_named("Q12")

    assert settings.ui.sql_row_limit < REAL_LINES
    assert len(lines.rows) == settings.ui.sql_row_limit
    assert lines.truncated
    assert len(members.rows) == settings.ui.sql_row_limit
    assert members.truncated


def test_sql_06_endless_query_stops_at_the_configured_time_limit(
    real_copy: DatabaseManager, settings: AppConfig
):
    console = console_for(real_copy, settings)
    before = snapshot(real_copy)
    endless = (
        "WITH RECURSIVE forever(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM forever) "
        "SELECT COUNT(*) FROM forever"
    )
    start = time.monotonic()

    with pytest.raises(QueryError, match="interrupted"):
        console.execute(endless)

    assert time.monotonic() - start < settings.ui.sql_timeout_secs + TIMEOUT_GRACE_SECS
    assert snapshot(real_copy) == before


def test_monthly_baskets_through_the_console(real_db: DatabaseManager, settings: AppConfig):
    result = console_for(real_db, settings).run_named("Q05")

    assert len(result.rows) == 24
    assert result.rows[:2] == (("2014-01", 665, None), ("2014-02", 623, -42))


# --------------------------------------------------------------------------- queries command


def read_csv(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def table_accesses(details: list[str]) -> set[tuple[str, str]]:
    """``(SCAN or SEARCH, table)`` for every table access, with view aliases resolved."""
    accesses: set[tuple[str, str]] = set()
    for detail in details:
        kind, name, *_ = detail.split()
        if kind in {"SCAN", "SEARCH"}:
            accesses.add((kind, VIEW_ALIASES.get(name, name)))
    return accesses


@pytest.fixture(scope="module")
def evidence(real_db: DatabaseManager, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Run ``queries`` once on the real data, with a configuration pointing at ``real_db``."""
    workdir = tmp_path_factory.mktemp("queries")
    text = PROJECT_CONFIG.read_text(encoding="utf-8").replace(
        '"data/processed/basket.db"', f'"{real_db.path.as_posix()}"'
    )
    config = workdir / "config.toml"
    config.write_text(text, encoding="utf-8")

    assert main(["--config", str(config), "queries"]) == 0
    return workdir / "evidence" / "sql"


def test_golden_queries_overview(evidence: Path):
    assert read_csv(evidence / "Q01.csv")[1] == [
        "38765",
        "38006",
        "3898",
        "167",
        "14963",
        "2014-01-01",
        "2015-12-30",
    ]


def test_golden_queries_top_pair(evidence: Path):
    assert read_csv(evidence / "Q08.csv")[1] == ["other vegetables", "whole milk", "222"]


def test_golden_queries_sausage_recommendations(evidence: Path):
    rows = read_csv(evidence / "Q09.csv")

    assert rows[0] == ["item", "together", "confidence", "lift"]
    assert [row[0] for row in rows[1:4]] == ["cake bar", "beverages", "pasta"]


def test_golden_query_plans_search_the_transaction_tables(evidence: Path):
    rows = read_csv(evidence / "query_plans.csv")[1:]
    plans = {row[0] for row in rows}

    assert len(plans) == 3
    for plan in plans:
        accesses = table_accesses([row[3] for row in rows if row[0] == plan])
        assert {("SEARCH", table) for table in TRANSACTION_TABLES} <= accesses, plan
        assert not {("SCAN", table) for table in TRANSACTION_TABLES} & accesses, plan


def test_golden_markdown_shows_the_plans_and_overview(evidence: Path):
    markdown = (evidence / "named_queries.md").read_text(encoding="utf-8")

    assert "| 38,765 | 38,006 | 3,898 | 167 | 14,963 | 2014-01-01 | 2015-12-30 |" in markdown
    assert "SEARCH b USING COVERING INDEX sqlite_autoindex_baskets_1 (member_id=?)" in markdown
    assert "idx_baskets_date" in markdown
    assert "idx_basket_items_item" in markdown
