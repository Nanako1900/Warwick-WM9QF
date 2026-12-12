"""Tests for AppConfig (EXT-6)."""

import dataclasses
from pathlib import Path

import pytest

from basket_analytics.algorithms.validation import MAX_REPETITIONS, MIN_REPETITIONS
from basket_analytics.config import (
    CONFIG_ENV_VAR,
    MAX_BENCHMARK_REPEATS,
    MAX_BENCHMARK_SCALE,
    MAX_BENCHMARK_TOP_K,
    MAX_CANDIDATE_COUNT,
    MAX_MIN_COUNT,
    MAX_PAGE_SIZE,
    MAX_SQL_ROW_LIMIT,
    MAX_TOP_N,
    AppConfig,
    BenchmarkSettings,
    ValidationSettings,
    locate_config,
)
from basket_analytics.exceptions import ConfigError

VALID_CONFIG = """\
[paths]
raw_csv      = "Supermarket_dataset_PAI.csv"
database     = "data/processed/basket.db"
cleaned_csv  = "data/processed/cleaned_basket_lines.csv"
rejects_csv  = "data/processed/rejected_rows.csv"
export_dir   = "exports"
evidence_dir = "evidence"
log_file     = "logs/activity.log"

[cleaning]
required_columns = ["Member_number", "Date", "itemDescription"]
date_format      = "%d-%m-%Y"

[analytics]
default_top_n      = 10
default_metric     = "lift"
min_pair_count     = 10
network_min_weight = 50
bfs_min_weight     = 30

[validation]
shuffles       = 1000
seed           = 20261209
pair_threshold = 30

[ui]
page_size         = 50
sql_row_limit     = 1000
sql_timeout_secs  = 2
"""

ALL_KEYS = [
    ("paths", "raw_csv"),
    ("paths", "database"),
    ("paths", "cleaned_csv"),
    ("paths", "rejects_csv"),
    ("paths", "export_dir"),
    ("paths", "evidence_dir"),
    ("paths", "log_file"),
    ("cleaning", "required_columns"),
    ("cleaning", "date_format"),
    ("analytics", "default_top_n"),
    ("analytics", "default_metric"),
    ("analytics", "min_pair_count"),
    ("analytics", "network_min_weight"),
    ("analytics", "bfs_min_weight"),
    ("validation", "shuffles"),
    ("validation", "seed"),
    ("validation", "pair_threshold"),
    ("ui", "page_size"),
    ("ui", "sql_row_limit"),
    ("ui", "sql_timeout_secs"),
]


def write_config(directory: Path, text: str = VALID_CONFIG) -> Path:
    path = directory / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def replace_line(text: str, key: str, new_line: str) -> str:
    lines = [new_line if line.split("=")[0].strip() == key else line for line in text.splitlines()]
    return "\n".join(lines) + "\n"


def test_project_config_matches_design(project_root: Path):
    config = AppConfig.from_file(project_root / "config.toml")

    assert config.paths.raw_csv == project_root / "Supermarket_dataset_PAI.csv"
    assert config.paths.database == project_root / "data/processed/basket.db"
    assert config.paths.log_file == project_root / "logs/activity.log"
    assert config.cleaning.required_columns == ("Member_number", "Date", "itemDescription")
    assert config.cleaning.date_format == "%d-%m-%Y"
    assert config.analytics.default_top_n == 10
    assert config.analytics.default_metric == "lift"
    assert config.analytics.min_pair_count == 10
    assert config.analytics.network_min_weight == 50
    assert config.analytics.bfs_min_weight == 30
    assert config.ui.page_size == 50
    assert config.ui.sql_row_limit == 1000
    assert config.ui.sql_timeout_secs == 2
    assert config.validation == ValidationSettings(shuffles=1000, seed=20261209, pair_threshold=30)
    assert config.benchmark == BenchmarkSettings()


BENCHMARK_KEYS = {
    "scales": "[1, 3]",
    "candidate_counts": "[50, 500]",
    "top_k": "5",
    "repeats": "2",
    "seed": "7",
}


def benchmark_section(**values: str | None) -> str:
    """A ``[benchmark]`` table; a key given as ``None`` is left out."""
    settings = {**BENCHMARK_KEYS, **values}
    lines = [f"{key} = {value}" for key, value in settings.items() if value is not None]
    return "\n[benchmark]\n" + "\n".join(lines) + "\n"


def test_benchmark_section_may_be_left_out_and_defaults_follow_the_design(tmp_path: Path):
    assert AppConfig.from_file(write_config(tmp_path)).benchmark == BenchmarkSettings()
    # 1x to 8x the real data; 10^2 to 10^6 candidates with k = 10.
    assert BenchmarkSettings() == BenchmarkSettings(
        scales=(1, 2, 4, 8),
        candidate_counts=(100, 1_000, 10_000, 100_000, 1_000_000),
        top_k=10,
        repeats=3,
        seed=20261209,
    )


def test_benchmark_section_is_read(tmp_path: Path):
    config = AppConfig.from_file(write_config(tmp_path, VALID_CONFIG + benchmark_section()))

    assert config.benchmark == BenchmarkSettings(
        scales=(1, 3), candidate_counts=(50, 500), top_k=5, repeats=2, seed=7
    )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("scales", "[]"),
        ("scales", "[1, 0]"),
        ("scales", '[1, "2"]'),
        ("scales", "[true]"),
        ("scales", "2"),
        ("candidate_counts", "[-1]"),
        ("candidate_counts", "[1.5]"),
        ("top_k", "0"),
        ("repeats", "0"),
        ("seed", "-1"),
    ],
)
def test_benchmark_settings_must_be_whole_numbers_in_range(tmp_path: Path, key: str, value: str):
    text = VALID_CONFIG + benchmark_section(**{key: value})

    with pytest.raises(ConfigError, match=f"'benchmark.{key}'"):
        AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize("key", list(BENCHMARK_KEYS))
def test_a_benchmark_section_needs_every_key(tmp_path: Path, key: str):
    text = VALID_CONFIG + benchmark_section(**{key: None})

    with pytest.raises(ConfigError, match=f"Missing required key 'benchmark.{key}'"):
        AppConfig.from_file(write_config(tmp_path, text))


def test_validation_section_may_be_left_out(tmp_path: Path):
    start = VALID_CONFIG.index("[validation]")
    text = VALID_CONFIG[:start] + VALID_CONFIG[VALID_CONFIG.index("[ui]") :]
    custom = replace_line(VALID_CONFIG, "shuffles", "shuffles = 200")

    assert AppConfig.from_file(write_config(tmp_path, text)).validation == ValidationSettings()
    assert ValidationSettings() == ValidationSettings(1000, 20261209, 30)
    assert AppConfig.from_file(write_config(tmp_path, custom)).validation.shuffles == 200


def test_relative_paths_resolve_against_config_directory(tmp_path: Path):
    config = AppConfig.from_file(write_config(tmp_path))

    assert config.paths.cleaned_csv == tmp_path / "data/processed/cleaned_basket_lines.csv"
    assert config.paths.export_dir == tmp_path / "exports"
    assert config.source == tmp_path / "config.toml"


def test_absolute_paths_are_kept(tmp_path: Path):
    target = tmp_path / "elsewhere" / "basket.db"
    text = replace_line(VALID_CONFIG, "database", f'database = "{target.as_posix()}"')

    config = AppConfig.from_file(write_config(tmp_path, text))

    assert config.paths.database == target


def test_config_is_frozen(tmp_path: Path):
    config = AppConfig.from_file(write_config(tmp_path))

    with pytest.raises(dataclasses.FrozenInstanceError):
        config.ui = config.ui  # type: ignore[misc]


@pytest.mark.parametrize(("section", "key"), ALL_KEYS)
def test_missing_key_raises_config_error_naming_it(tmp_path: Path, section: str, key: str):
    text = "\n".join(
        line for line in VALID_CONFIG.splitlines() if line.split("=")[0].strip() != key
    )

    with pytest.raises(ConfigError, match=rf"'{section}\.{key}'"):
        AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize("section", ["paths", "cleaning", "analytics", "ui"])
def test_missing_section_raises_config_error_naming_it(tmp_path: Path, section: str):
    text = VALID_CONFIG.replace(f"[{section}]", "[unrelated]")

    with pytest.raises(ConfigError, match=rf"'{section}'"):
        AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize(
    ("key", "line"),
    [
        ("default_top_n", 'default_top_n = "ten"'),
        ("default_top_n", "default_top_n = 0"),
        ("page_size", "page_size = true"),
        ("sql_timeout_secs", "sql_timeout_secs = -1"),
        ("date_format", "date_format = 5"),
        ("date_format", 'date_format = ""'),
        ("database", "database = 3"),
        ("required_columns", 'required_columns = "Date"'),
        ("required_columns", "required_columns = []"),
        ("required_columns", 'required_columns = ["Date", 1]'),
        ("shuffles", "shuffles = 0"),
        ("seed", "seed = -1"),
        ("seed", "seed = 1.5"),
        ("pair_threshold", 'pair_threshold = "30"'),
    ],
)
def test_invalid_value_raises_config_error_naming_key(tmp_path: Path, key: str, line: str):
    text = replace_line(VALID_CONFIG, key, line)

    with pytest.raises(ConfigError, match=key):
        AppConfig.from_file(write_config(tmp_path, text))


def test_unknown_metric_is_rejected(tmp_path: Path):
    text = replace_line(VALID_CONFIG, "default_metric", 'default_metric = "support"')

    with pytest.raises(ConfigError, match="default_metric"):
        AppConfig.from_file(write_config(tmp_path, text))


def test_fractional_timeout_is_accepted(tmp_path: Path):
    text = replace_line(VALID_CONFIG, "sql_timeout_secs", "sql_timeout_secs = 0.5")

    assert AppConfig.from_file(write_config(tmp_path, text)).ui.sql_timeout_secs == 0.5


@pytest.mark.parametrize("value", ["nan", "inf", "+inf", "-nan"])
def test_a_timeout_that_is_not_a_finite_number_is_rejected(tmp_path: Path, value: str):
    # TOML allows nan and inf; with nan no statement would ever be stopped.
    text = replace_line(VALID_CONFIG, "sql_timeout_secs", f"sql_timeout_secs = {value}")

    with pytest.raises(ConfigError, match=r"'ui\.sql_timeout_secs'.*a finite number"):
        AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize(
    ("key", "largest"),
    [
        ("default_top_n", MAX_TOP_N),
        ("min_pair_count", MAX_MIN_COUNT),
        ("network_min_weight", MAX_MIN_COUNT),
        ("bfs_min_weight", MAX_MIN_COUNT),
        ("sql_row_limit", MAX_SQL_ROW_LIMIT),
    ],
)
def test_settings_the_dashboard_shows_in_its_boxes_have_an_upper_bound(
    tmp_path: Path, key: str, largest: int
):
    at_most = replace_line(VALID_CONFIG, key, f"{key} = {largest}")
    above = replace_line(VALID_CONFIG, key, f"{key} = {largest + 1}")

    AppConfig.from_file(write_config(tmp_path, at_most))
    with pytest.raises(ConfigError, match=rf"\.{key}'.* from 1 to {largest:,}, got {largest + 1}"):
        AppConfig.from_file(write_config(tmp_path, above))


@pytest.mark.parametrize(
    ("key", "lowest", "largest"),
    [("page_size", 1, MAX_PAGE_SIZE), ("shuffles", MIN_REPETITIONS, MAX_REPETITIONS)],
)
def test_page_size_and_shuffles_must_lie_in_their_range(
    tmp_path: Path, key: str, lowest: int, largest: int
):
    # A page size of 2**63 made every Browse query fail; fewer than three shuffles, or more
    # than the null model takes, were refused only when the validation ran.
    for value in (lowest, largest):
        AppConfig.from_file(
            write_config(tmp_path, replace_line(VALID_CONFIG, key, f"{key} = {value}"))
        )
    for value in (lowest - 1, largest + 1, 2**63):
        text = replace_line(VALID_CONFIG, key, f"{key} = {value}")
        with pytest.raises(
            ConfigError, match=rf"\.{key}'.* from {lowest:,} to {largest:,}, got {value}$"
        ):
            AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize(
    ("key", "largest", "listed"),
    [
        ("scales", MAX_BENCHMARK_SCALE, True),
        ("candidate_counts", MAX_CANDIDATE_COUNT, True),
        ("top_k", MAX_BENCHMARK_TOP_K, False),
        ("repeats", MAX_BENCHMARK_REPEATS, False),
    ],
)
def test_benchmark_settings_have_an_upper_bound(
    tmp_path: Path, key: str, largest: int, listed: bool
):
    def setting(value: int) -> str:
        return f"[1, {value}]" if listed else str(value)

    at_most = VALID_CONFIG + benchmark_section(**{key: setting(largest)})
    above = VALID_CONFIG + benchmark_section(**{key: setting(largest + 1)})

    AppConfig.from_file(write_config(tmp_path, at_most))
    with pytest.raises(ConfigError, match=rf"'benchmark\.{key}'.* from 1 to {largest:,}"):
        AppConfig.from_file(write_config(tmp_path, above))


def test_the_benchmark_defaults_lie_within_the_bounds():
    defaults = BenchmarkSettings()

    assert max(defaults.scales) <= MAX_BENCHMARK_SCALE
    assert max(defaults.candidate_counts) <= MAX_CANDIDATE_COUNT
    assert defaults.top_k <= MAX_BENCHMARK_TOP_K
    assert defaults.repeats <= MAX_BENCHMARK_REPEATS


@pytest.mark.parametrize("value", ["%Q", "%d-%m", "%Y", "%H:%M", "%B %Y", "day"])
def test_a_date_format_that_cannot_read_a_full_date_is_rejected(tmp_path: Path, value: str):
    text = replace_line(VALID_CONFIG, "date_format", f'date_format = "{value}"')

    with pytest.raises(ConfigError, match=r"'cleaning\.date_format'.*day, month and year"):
        AppConfig.from_file(write_config(tmp_path, text))


@pytest.mark.parametrize("value", ["%Y-%m-%d", "%d/%m/%y", "%d %b %Y"])
def test_other_full_date_formats_are_accepted(tmp_path: Path, value: str):
    text = replace_line(VALID_CONFIG, "date_format", f'date_format = "{value}"')

    assert AppConfig.from_file(write_config(tmp_path, text)).cleaning.date_format == value


@pytest.mark.parametrize(
    "value",
    ['["member", "Date", "itemDescription"]', '["Date", "itemDescription"]', '["Member_number"]'],
)
def test_required_columns_must_include_the_three_columns_the_cleaner_reads(
    tmp_path: Path, value: str
):
    text = replace_line(VALID_CONFIG, "required_columns", f"required_columns = {value}")

    with pytest.raises(
        ConfigError,
        match=r"'cleaning\.required_columns'.*'Member_number', 'Date' and 'itemDescription'",
    ):
        AppConfig.from_file(write_config(tmp_path, text))


def test_required_columns_may_name_further_columns_the_file_must_have(tmp_path: Path):
    value = '["itemDescription", "Date", "Member_number", "store"]'
    text = replace_line(VALID_CONFIG, "required_columns", f"required_columns = {value}")

    config = AppConfig.from_file(write_config(tmp_path, text))

    assert config.cleaning.required_columns == ("itemDescription", "Date", "Member_number", "store")


def test_missing_file_raises_config_error_with_path(tmp_path: Path):
    missing = tmp_path / "nope.toml"

    with pytest.raises(ConfigError, match=r"nope\.toml"):
        AppConfig.from_file(missing)


def test_malformed_toml_raises_config_error(tmp_path: Path):
    with pytest.raises(ConfigError, match="not valid TOML"):
        AppConfig.from_file(write_config(tmp_path, "[paths\nraw_csv = "))


@pytest.mark.parametrize("encoding", ["utf-16", "cp1252"])
def test_a_file_that_is_not_utf8_is_refused_with_a_message_saying_so(tmp_path: Path, encoding: str):
    # Windows Notepad saves "Unicode" as UTF-16; an older editor may save "café" in cp1252.
    path = tmp_path / "config.toml"
    path.write_bytes(VALID_CONFIG.replace("exports", "café").encode(encoding))

    with pytest.raises(ConfigError, match=r"config\.toml .* must be saved as UTF-8"):
        AppConfig.from_file(path)


@pytest.mark.parametrize("key", ["raw_csv", "database", "log_file"])
def test_a_path_with_a_nul_character_is_refused_when_the_file_is_read(tmp_path: Path, key: str):
    # TOML writes the character as \u0000; no file system accepts it in a path.
    text = VALID_CONFIG.replace(f"{key} ", f'{key} = "a\\u0000b"\n# ', 1)

    with pytest.raises(ConfigError, match=f"'paths.{key}'.*without a NUL character"):
        AppConfig.from_file(write_config(tmp_path, text))


def test_locate_prefers_explicit_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    explicit = tmp_path / "explicit.toml"
    monkeypatch.setenv(CONFIG_ENV_VAR, str(tmp_path / "from_env.toml"))
    monkeypatch.chdir(tmp_path)

    assert locate_config(explicit) == explicit


def test_locate_falls_back_to_environment_variable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from_env = tmp_path / "from_env.toml"
    monkeypatch.setenv(CONFIG_ENV_VAR, str(from_env))
    monkeypatch.chdir(tmp_path)

    assert locate_config() == from_env


def test_locate_falls_back_to_current_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(CONFIG_ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)

    assert locate_config() == Path("config.toml")


def test_empty_environment_variable_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(CONFIG_ENV_VAR, "")
    monkeypatch.chdir(tmp_path)

    assert locate_config() == Path("config.toml")


def test_load_uses_lookup_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    env_dir = tmp_path / "env"
    env_dir.mkdir()
    env_config = write_config(env_dir)
    monkeypatch.setenv(CONFIG_ENV_VAR, str(env_config))

    assert AppConfig.load().source == env_config
    assert AppConfig.load(write_config(tmp_path)).source == tmp_path / "config.toml"


def test_section_that_is_not_a_table_is_rejected(tmp_path: Path):
    text = 'ui = "compact"\n' + VALID_CONFIG.split("[ui]", maxsplit=1)[0]

    with pytest.raises(ConfigError, match=r"'ui' .* must be a table"):
        AppConfig.from_file(write_config(tmp_path, text))
