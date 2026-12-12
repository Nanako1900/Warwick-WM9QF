"""Tests for the ``benchmark`` subcommand (FR-5.6, FR-3.14).

A ``[benchmark]`` section with two scales, two candidate counts and one run of each experiment
keeps the subcommand fast on ``tiny_clean.csv`` (four baskets, eleven basket lines). The
synthetic baskets draw their items at random, so only what the data fix is checked exactly:
basket and line counts, the lookup parameters, and the agreement of the graph with the SQL.
"""

from pathlib import Path

import pytest
from tests.integration.test_cli import ingested_config, read_csv, section, write_config

from basket_analytics.analytics.benchmark_service import BenchmarkService
from basket_analytics.config import AppConfig
from basket_analytics.storage.database import DatabaseManager
from basket_analytics.storage.queries import QueryLibrary
from basket_analytics.storage.sql_benchmark import LOOKUP_STATEMENTS, PAIR_QUERY
from basket_analytics.ui.cli import main

BENCHMARK_SECTION = """
[benchmark]
scales           = [1, 2]
candidate_counts = [10, 100]
top_k            = 3
repeats          = 1
seed             = 5
"""
ALGORITHMS = Path("evidence") / "algorithms"
SQL = Path("evidence") / "sql"
TITLES = (
    "Graph construction",
    "Top-k: bounded heap against a full sort",
    "Lookups with and without indexes",
    "Item pairs: SQL self-join (Q08) against reading the baskets and building the graph",
)
ALGORITHM_FILES = {
    "benchmark_graph_build.csv",
    "benchmark_top_k.csv",
    "benchmark_graph_vs_sql.png",
    "benchmark_heap_vs_sort.png",
    "benchmark_summary.md",
}
SQL_FILES = {"benchmark_lookups.csv", "benchmark_pairs.csv"}
LOOKUP_COLUMNS = [
    "scale",
    "lookup",
    "parameter",
    "rows",
    "indexed_seconds",
    "unindexed_seconds",
    "speed_up",
    "indexed_plan",
    "unindexed_plan",
]
PAIR_COLUMNS = [
    "scale",
    "baskets",
    "basket_lines",
    "pairs",
    "sql_seconds",
    "read_seconds",
    "graph_seconds",
    "agrees",
]


def add_benchmark_section(config: Path, section_text: str = BENCHMARK_SECTION) -> Path:
    with config.open("a", encoding="utf-8") as handle:
        handle.write(section_text)
    return config


def benchmark_config(directory: Path, raw_csv: Path) -> Path:
    """An ingested configuration with a fast benchmark."""
    return add_benchmark_section(ingested_config(directory, raw_csv))


def run_benchmark(config: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    exit_code = main(["--config", str(config), "benchmark"])
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


def test_cli_02_benchmark_prints_four_tables_and_writes_the_evidence(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    exit_code, out, _ = run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    assert exit_code == 0
    settings_line = out.splitlines()[0]
    for expected in ["1, 2", "k = 3", "seed 5"]:
        assert expected in settings_line
    # The scales multiply the number of baskets; the basket sizes stay those of the real data.
    assert "with 1, 2 times as many baskets as the real data" in settings_line
    assert "times the real basket sizes" not in out
    for title in TITLES:
        assert any(line == title for line in out.splitlines()), title
    assert "Wrote 7 files:" in out
    assert {path.name for path in (tmp_path / ALGORITHMS).iterdir()} == ALGORITHM_FILES
    assert {path.name for path in (tmp_path / SQL).iterdir()} == SQL_FILES
    assert all(path.stat().st_size > 0 for path in (tmp_path / ALGORITHMS).iterdir())


def test_benchmark_tables_show_every_scale_and_candidate_count(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    _, out, _ = run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    graph = section(out, TITLES[0])
    assert graph[0].split() == ["scale", "baskets", "weight_updates", "ms"]
    assert [line.split()[:2] for line in graph[1:]] == [["1", "4"], ["2", "8"]]
    top_k = section(out, TITLES[1])
    assert top_k[0].split()[:5] == ["order", "candidates", "k", "heap_ms", "sort_ms"]
    assert [line.split()[:3] for line in top_k[1:]] == [
        ["random", "10", "3"],
        ["random", "100", "3"],
        ["ascending", "10", "3"],
        ["ascending", "100", "3"],
    ]
    lookups = section(out, TITLES[2])
    assert len(lookups) == 1 + 2 * 3
    assert all("2015-01-05 to 2015-02-04" in line for line in lookups[2::3])
    pairs = section(out, TITLES[3])
    assert pairs[0].split() == [
        "scale",
        "baskets",
        "basket_lines",
        "pairs",
        "sql_ms",
        "read_ms",
        "graph_ms",
        "agrees",
    ]
    assert [line.split()[:3] for line in pairs[1:]] == [["1", "4", "11"], ["2", "8", "22"]]
    assert [line.split()[-1] for line in pairs[1:]] == ["yes", "yes"]


def test_benchmark_csv_files_hold_every_measurement(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    graph = read_csv(tmp_path / ALGORITHMS / "benchmark_graph_build.csv")
    assert graph[0] == ["scale", "baskets", "weight_updates", "seconds"]
    assert [row[:2] for row in graph[1:]] == [["1", "4"], ["2", "8"]]
    top_k = read_csv(tmp_path / ALGORITHMS / "benchmark_top_k.csv")
    assert top_k[0] == [
        "order",
        "candidates",
        "k",
        "heap_seconds",
        "sort_seconds",
        "heap_peak_bytes",
        "sort_peak_bytes",
    ]
    assert [row[:3] for row in top_k[1:]] == [
        [order, count, "3"] for order in ("random", "ascending") for count in ("10", "100")
    ]
    lookups = read_csv(tmp_path / SQL / "benchmark_lookups.csv")
    assert lookups[0] == LOOKUP_COLUMNS
    assert [row[:2] for row in lookups[1:]] == [
        [scale, lookup] for scale in ("1", "2") for lookup in ("member", "date range", "item")
    ]
    assert {row[2] for row in lookups[1::3]} == {"1"}
    assert {row[2] for row in lookups[2::3]} == {"2015-01-05 to 2015-02-04"}
    for row in lookups[1:]:
        speed_up = float(row[5]) / float(row[4])
        assert float(row[6]) == pytest.approx(speed_up)
        assert row[7].startswith(("SEARCH", "SCAN"))  # the planner's choice on tiny data
        assert row[8].startswith("SCAN")
        assert "INDEX" not in row[8]
    pairs = read_csv(tmp_path / SQL / "benchmark_pairs.csv")
    assert pairs[0] == PAIR_COLUMNS
    assert [row[:3] + row[-1:] for row in pairs[1:]] == [
        ["1", "4", "11", "True"],
        ["2", "8", "22", "True"],
    ]


def sql_block(sql: str) -> str:
    return f"```sql\n{sql.strip()}\n```"


def test_benchmark_summary_holds_the_tables_and_the_plans_at_scale_one(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    markdown = (tmp_path / ALGORITHMS / "benchmark_summary.md").read_text(encoding="utf-8")
    assert markdown.startswith("# Performance benchmark")
    for title in TITLES:
        assert f"## {title}" in markdown
    assert "| scale | baskets | weight_updates | ms |" in markdown
    assert "independent of each other given the basket size" in markdown
    assert "s times as many baskets of each size as the real data" in markdown
    # Only the first copy has the real members; the others get new member numbers.
    assert "reuse the real (member, date) keys" not in markdown
    assert "every further copy gives its baskets new member numbers" in markdown
    assert "times the real basket sizes" not in markdown
    evidence = markdown[markdown.index("## SQL and query plans at scale 1") :]
    # Each lookup with and without its index, then Q08: the exact SQL that was timed, each
    # followed by its plan.
    for statements in LOOKUP_STATEMENTS.values():
        assert sql_block(statements.indexed) in evidence
        assert sql_block(statements.unindexed) in evidence
    assert sql_block(QueryLibrary().get(PAIR_QUERY).sql) in evidence
    assert evidence.count("```sql") == evidence.count("```text") == 2 * 3 + 1
    for word in ("SEARCH", "SCAN", "USE TEMP B-TREE FOR GROUP BY"):
        assert word in evidence


def test_benchmark_summary_states_what_the_measurements_show_after_the_tables(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    markdown = (tmp_path / ALGORITHMS / "benchmark_summary.md").read_text(encoding="utf-8")
    start = markdown.index("## What the measurements show")
    end = markdown.index("## SQL and query plans")
    assert markdown.index(f"## {TITLES[-1]}") < start < end
    findings = markdown[start:end].strip().splitlines()
    assert [line[:2] for line in findings[2:6]] == ["- "] * 4
    assert findings[2].startswith("- From scale 1 to scale 2 the number of baskets went from 4 to")
    assert "the indexes made the member lookup" in findings[4]
    assert findings[-1].startswith("Of the operations timed at each scale, the slowest at the")


def test_benchmark_output_shows_no_absolute_path(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    config = benchmark_config(tmp_path, tiny_clean_csv)
    monkeypatch.chdir(tmp_path)

    _, out, _ = run_benchmark(config, capsys)

    assert "evidence/algorithms/benchmark_summary.md" in out.replace("\\", "/")
    assert str(tmp_path) not in out
    text_files = [
        path
        for directory in (ALGORITHMS, SQL)
        for path in (tmp_path / directory).iterdir()
        if path.suffix in {".csv", ".md"}
    ]
    assert len(text_files) == 5
    for path in text_files:
        assert str(tmp_path) not in path.read_text(encoding="utf-8"), path.name


def test_benchmark_is_recorded_in_the_activity_log(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    run_benchmark(benchmark_config(tmp_path, tiny_clean_csv), capsys)

    log = (tmp_path / "logs/activity.log").read_text(encoding="utf-8")
    assert "operation=benchmark" in log
    assert "seed=5" in log
    assert "result=success" in log


def test_benchmark_before_any_import_says_no_data_yet(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = add_benchmark_section(write_config(tmp_path, tiny_clean_csv))

    exit_code, _, err = run_benchmark(config, capsys)

    assert exit_code == 1
    assert err.startswith("Error: No data has been imported yet")
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err
    assert not (tmp_path / "evidence").exists()
    assert "result=failure" in (tmp_path / "logs/activity.log").read_text(encoding="utf-8")


def test_benchmark_of_an_empty_database_says_there_is_nothing_to_measure(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = add_benchmark_section(write_config(tmp_path, tiny_clean_csv))
    DatabaseManager(AppConfig.from_file(config).paths.database).create_schema()

    exit_code, _, err = run_benchmark(config, capsys)

    assert exit_code == 1
    assert err.startswith("Error: ")
    assert "no basket data" in err
    assert not (tmp_path / "evidence").exists()


def test_benchmark_with_an_unwritable_evidence_directory_gives_one_line(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = benchmark_config(tmp_path, tiny_clean_csv)
    (tmp_path / "evidence").write_text("a file where the directory should be", encoding="utf-8")

    exit_code, _, err = run_benchmark(config, capsys)

    assert exit_code == 1
    assert err.startswith("Error: Cannot")
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err


def test_benchmark_fails_before_timing_anything_when_the_evidence_cannot_be_written(
    tmp_path: Path,
    tiny_clean_csv: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    config = benchmark_config(tmp_path, tiny_clean_csv)
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "sql").write_text("a file in the way", encoding="utf-8")
    timed: list[object] = []
    monkeypatch.setattr(BenchmarkService, "run", lambda *args: timed.append(args))

    exit_code, _, err = run_benchmark(config, capsys)

    assert exit_code == 1
    assert err.startswith("Error: Cannot write ")
    assert err.rstrip().endswith("evidence/sql: File exists")
    assert timed == []


def test_benchmark_rejects_an_impossible_setting_in_the_configuration(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    bad_section = BENCHMARK_SECTION.replace("[1, 2]", "[]")
    config = add_benchmark_section(ingested_config(tmp_path, tiny_clean_csv), bad_section)

    exit_code, _, err = run_benchmark(config, capsys)

    assert exit_code == 1
    assert "'benchmark.scales'" in err
    assert len(err.strip().splitlines()) == 1
    assert not (tmp_path / "evidence").exists()


def test_benchmark_takes_its_settings_from_the_configuration_only(
    tmp_path: Path, tiny_clean_csv: Path, capsys: pytest.CaptureFixture[str]
):
    config = benchmark_config(tmp_path, tiny_clean_csv)
    capsys.readouterr()

    exit_code = main(["--config", str(config), "benchmark", "--scales", "1"])

    err = capsys.readouterr().err
    assert exit_code == 2
    assert "unrecognized arguments" in err
    assert not (tmp_path / "evidence").exists()
