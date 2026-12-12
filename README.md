# Supermarket Basket Data Management and AI-Ready Analytics System

[![CI](https://github.com/Nanako1900/Warwick-WM9QF/actions/workflows/ci.yml/badge.svg)](https://github.com/Nanako1900/Warwick-WM9QF/actions/workflows/ci.yml)

Individual coursework for WM9QF-15 Programming for Artificial Intelligence (WMG, University of
Warwick). Repository: <https://github.com/Nanako1900/Warwick-WM9QF>

## Contents

1. [Overview](#overview)
2. [Requirements](#requirements)
3. [Installation](#installation)
4. [Quick start](#quick-start)
5. [Command-line interface](#command-line-interface)
6. [Dashboard](#dashboard)
7. [Configuration](#configuration)
8. [Quality gates and tests](#quality-gates-and-tests)
9. [Project structure and architecture](#project-structure-and-architecture)
10. [Data structures and algorithms](#data-structures-and-algorithms)
11. [Requirements traceability](#requirements-traceability)
12. [Troubleshooting](#troubleshooting)

## Overview

`basket_analytics` is a Python package that loads the supermarket basket dataset, validates and
cleans it, and stores it in a relational SQLite database. On top of the database it offers
retrieval and filtering, adding, changing and deleting records, statistics, charts, CSV and Excel
exports, two AI-ready tables for machine learning, and an item co-occurrence graph that answers
"customers who bought this also bought". A permutation null model tests whether those
associations are more than chance. Everything is available in a Streamlit dashboard, and a
command-line interface reproduces the results and evidence files without the dashboard.
[Requirements traceability](#requirements-traceability) maps every requirement to its code, its
tests and the evidence that shows it.

**Dataset.** `Supermarket_dataset_PAI.csv` has 38,765 rows and three columns: `Member_number`,
`Date` (day-first, `DD-MM-YYYY`) and `itemDescription`. One basket is one member's purchases on
one day. Cleaning rejects no row, normalises four item names (case and surrounding spaces) and
merges 759 duplicate rows (same member, day and item) into a quantity (at most 4 for a line),
which gives:

| Figure | Value |
|---|---|
| Raw rows (units bought) | 38,765 |
| Basket lines (distinct member, day, item) | 38,006 |
| Baskets | 14,963 |
| Members | 3,898 |
| Items | 167 |
| Date range | 2014-01-01 to 2015-12-30 |

The dataset has no price, revenue or store fields, so the analysis covers purchasing behaviour,
not sales.

## Requirements

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.11 or later | CI tests 3.11, 3.12, 3.13 and 3.14; `.python-version` selects 3.12 for uv. |
| SQLite (the library Python's `sqlite3` module uses) | 3.35 or later | The import records each run with `INSERT ... RETURNING`, which older versions reject. |
| uv (recommended) | tested with 0.11.6 | Only needed for the uv installation route. |

The SQLite version comes with the Python build, not with this project. Check it with the
first line after installing with uv, or the second with any Python (on macOS outside a virtual
environment the command is `python3`, not `python`):

```bash
uv run python -c "import sqlite3; print(sqlite3.sqlite_version)"
python3 -c "import sqlite3; print(sqlite3.sqlite_version)"
```

The tests pass with SQLite 3.50 and 3.53. The query plans written into the evidence
(`EXPLAIN QUERY PLAN` text) depend on the SQLite version: another version may word a step
differently or choose another plan for a small table.

CI runs on Ubuntu. On Windows, activate a virtual environment with `.venv\Scripts\activate`
instead of `source .venv/bin/activate`.

## Installation

Clone the repository and work in its root directory; every command below assumes it.

```bash
git clone https://github.com/Nanako1900/Warwick-WM9QF.git
cd Warwick-WM9QF
```

### With uv (recommended)

```bash
uv sync --locked
```

This creates `.venv/` with the exact versions in `uv.lock`: the package itself (editable), its
runtime dependencies (pandas, matplotlib, openpyxl, Streamlit) and the development tools (ruff,
pyright, pytest, pytest-cov, Hypothesis, NetworkX, pandas-stubs). Run commands with `uv run`, for
example `uv run basket-analytics --help`.

### With pip

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

`requirements.txt` is exported from `uv.lock` and pins the same versions, development tools
included. Its line `-e .` installs this package in editable mode, which provides the
`basket-analytics` command; no separate `pip install -e .` is needed. With the environment
active, run the commands below without the `uv run` prefix.

`python -m basket_analytics` is equivalent to `basket-analytics` in either installation.

## Quick start

```bash
uv sync --locked                     # 1. install
uv run basket-analytics ingest       # 2. load, clean and store the dataset
uv run basket-analytics dashboard    # 3. open the dashboard
```

Step 2 rebuilds `data/processed/basket.db` and prints the cleaning report, starting with:

```text
Ingested Supermarket_dataset_PAI.csv (MD5 b0f5c26394ad0f9572606ff706097770)
38,765 raw rows -> 38,006 basket lines (759 duplicate rows merged, 0 rejected)
```

then `Loaded, cleaned and stored in` the measured time, followed by tables of rejected rows by
reason, rows per cleaning step, the quantity distribution, the four normalised item names, the
row count of each database table and the output files. The time (NFR-2 allows 10 seconds) is
under one second on the development machine and varies with the computer and from run to run;
the activity log records it too.

Step 3 prints `Starting the dashboard with config.toml. Stop it with Ctrl+C.`, then Streamlit
prints `URL: http://localhost:8501` and opens it in the browser on the Data page. Streamlit
also prints a line like `Uvicorn server started on localhost:8501` and, on macOS, advice to
install the Watchdog module for better performance; both are harmless and need no action. The
dashboard listens on this computer only, not on the local network, because the Manage page
changes the data; it opens in the light theme whatever the system setting, sends no usage
statistics and hides Streamlit's developer options, such as the Deploy button. These settings
are in `src/basket_analytics/ui/.streamlit/config.toml`, which Streamlit reads whatever the
working directory. Step 2 is optional: the Data page's **Load dataset** button does the same.

## Command-line interface

```text
basket-analytics [--config PATH] COMMAND [--scope {basket,member}]
```

The global option `--config PATH` goes before the command (default: `$BASKET_CONFIG`, then
`./config.toml`). The only option of a subcommand is `validate --scope`; every other setting
comes from the configuration file. Apart from `dashboard`, each command prints its results as
plain-text tables, with `-` where a value is missing, and records the run in
`logs/activity.log`. On failure a command prints one line starting with `Error:` to standard
error and exits with status 1. The log records a refused request (an invalid value, a command
run before any data were loaded) as a warning, and a failure of the system as an error with
its traceback. Commands that compute for a while (`validate`, `benchmark`) check first that
they can write their output directory. Paths below are the defaults from `config.toml`.

| Command | What it does | What it writes |
|---|---|---|
| `ingest` | Loads the CSV file, checks the three required columns (a file separated by `;` or tabs is told to be comma-separated), cleans the rows and replaces the database contents in one transaction; prints how long that took and the cleaning report. Rows that are valid on their own are never quarantined for being duplicates: they are merged into one line, and if one line would then hold more than 1,000 units, the largest quantity a line may have, nothing is imported and the message names the line. | `data/processed/basket.db`, `data/processed/cleaned_basket_lines.csv`, `data/processed/rejected_rows.csv` |
| `summary` | Prints the overview figures and the most purchased items, least purchased items and most active members (`analytics.default_top_n` of each). | Nothing besides the log |
| `queries` | Runs the named queries Q01 to Q14 with example parameters, and `EXPLAIN QUERY PLAN` for retrieval by member, by date range and by item. | `evidence/sql/named_queries.md` (SQL and first rows of each query, then the plans), `evidence/sql/Q01.csv` to `Q14.csv` (all rows), `evidence/sql/query_plans.csv` |
| `validate` | Runs the permutation null model with the `[validation]` settings, at basket level, or with `--scope member` at member level (FR-4.15), and prints the real data against the shuffles, how many frequent pairs get each verdict (beyond chance, borderline, within chance: the verdicts of the recommendation table) and the strongest frequent pair with its verdict. With the default 1,000 shuffles the full dataset takes some tens of seconds, the member level somewhat longer. It refuses data with more than 500,000 raw rows (the sum of the quantities), or with more raw rows times shuffles than 100,000,000, and says how many shuffles the data allow. Run it before `charts`. | Basket level: `evidence/algorithms/validation_basket.json` (the saved result, reused by `charts` and the dashboard), `validation_summary.csv`, `validation_summary.md`, `ch7_observed_vs_shuffled.png`. Member level: `validation_member.json`, `validation_summary_member.csv`, `validation_summary_member.md`, `ch7_observed_vs_shuffled_member.png`, so neither level overwrites the other |
| `charts` | Draws charts CH-1 to CH-7 as PNG files; item names longer than 25 characters (the longest real name) are shortened with an ellipsis. CH-7 needs the basket-level result saved by `validate` for this database and its current data; without one, `charts` draws CH-1 to CH-6, leaves any existing CH-7 file as it is, and says why (no result yet, a result for a different database, or data changed since) and to run `validate` first. | `evidence/charts/ch1_top_items.png`, `ch2_monthly_baskets.png`, `ch3_basket_sizes.png`, `ch4_top_members.png`, `ch5_cooccurrence_network.png`, `ch6_weekday_baskets.png`, `ch7_observed_vs_shuffled.png` |
| `benchmark` | Timing experiments with the `[benchmark]` settings: graph construction with 1, 2, 4 and 8 times as many baskets as the real data; the bounded heap against a full sort for 100 to 1,000,000 candidates (time and peak memory), with the candidates in random order and in ascending order of score, the heap's worst case, in which every candidate displaces its worst entry; retrieval by member, date range and item with and without indexes (with query plans); and the most common item pairs from the SQL self-join Q08 against the graph, which is timed from baskets already in memory (`graph_ms`), with the time to read the baskets from the database beside it (`read_ms`; `read_seconds` in `benchmark_pairs.csv`). The synthetic baskets follow the real basket-size distribution and item frequencies and are stored in temporary databases that are deleted afterwards; the first copy of the data keeps the real members and dates, every further copy gets new member numbers, so the member lookup finds about the same rows at every scale while the date-range and item lookups find about s times as many. | `evidence/algorithms/benchmark_graph_build.csv`, `benchmark_top_k.csv` (one row per order and number of candidates), `benchmark_graph_vs_sql.png`, `benchmark_heap_vs_sort.png`, `benchmark_summary.md` (the tables, what the measurements show, and the SQL with its query plans); `evidence/sql/benchmark_lookups.csv`, `benchmark_pairs.csv` |
| `dashboard` | Starts the Streamlit dashboard with the same configuration file; returns when it stops (Ctrl+C). | Nothing itself |

Every command except `ingest` and `dashboard` needs imported data. To regenerate all evidence
files: `ingest`, `validate`, `charts`, `queries`, `benchmark`. A saved validation result
belongs to the database it was computed on: the one in `evidence/` describes the author's
database, so after a fresh clone and `ingest`, run `validate` before `charts`.

## Dashboard

Start it with `uv run basket-analytics dashboard` (or `basket-analytics dashboard` in an active
pip environment). Equivalent direct form, which also accepts Streamlit options such as
`--server.port`; they go before `--`, and what follows `--` is for the dashboard itself:

```bash
uv run streamlit run src/basket_analytics/ui/streamlit_app.py --server.port 8502 -- --config config.toml
```

Open the dashboard at the address Streamlit prints; the Data page is the start page at that
address. Other pages have their own addresses, such as `/browse`.

The navigation lists seven pages. Every page except Data and Activity log asks for the data to be
loaded first. Inputs are checked before anything runs and problems appear as messages on the
page. Loads, changes, exports, queries, validation runs and every error are recorded in the
activity log.

| Page | What it does |
|---|---|
| Data | **Load dataset** runs the same pipeline as `ingest`. Once data exist the button becomes **Refresh dataset** and asks for confirmation first, stating how much is stored, because a refresh rebuilds the database and discards changes made on the Manage page. After a load in the session, **Cleaning report of the last load**: the counts of rejected rows, duplicates, basket lines and units, the rows before and after each cleaning step, the quantity distribution, the item names changed by normalisation (quoted, so removed spaces show), and how long the load took. Then the rows in each table and the recent imports (when and from which file, then the row counts). |
| Browse | The cleaned basket lines, `ui.page_size` (50) per page, in date, member and item order. Filters, combined with AND: member number, item name contains, date range, year and month, basket size range, item bought in at least N baskets. **Export filtered CSV** writes `exports/filtered_basket_lines.csv` and offers it for download. |
| Analytics | Overview figures; rankings of the most and least purchased items, the most active members and repeat purchases (length adjustable); baskets per month; basket sizes; charts CH-1 to CH-4 and CH-6. Exports: the statistics tables to `exports/statistics/` (one CSV each) and `exports/basket_statistics.xlsx` (one sheet each); the AI-ready tables to `exports/ai_ready/member_features.csv` (one row per member) and `exports/ai_ready/basket_transactions.csv` (one row per basket). |
| Relationships | "Bought together with" an item: choose the item, k, the ranking metric (count, confidence or lift), the minimum co-occurrence and the scope (basket: one member on one day; member: everything a member ever bought). Each related item that shares at least `validation.pair_threshold` (30) baskets (or members) with it is annotated with its verdict from the saved validation result when that result matches the current data; a rarer pair shows "not tested", because only pairs at or above that threshold are compared with chance. The lift reads as above, near (0.9 to 1.1) or below independence. Under the state of the saved result, its details count the tested pairs with each verdict, as `validate` does. A button runs the validation for the chosen scope and saves it to `evidence/algorithms/validation_<scope>.json`; with every basket deleted the page says there are no items to choose from and links to the Data page. Below: hub items, most common pairs, most common triples; the items within 1 to 3 steps of the chosen item over links of at least a minimum co-occurrence (default `analytics.bfs_min_weight`), with the number at each step; and charts CH-5 (co-occurrence network) and CH-7 (real against shuffled data). |
| SQL | Run a named query (Q01 to Q14, parameters editable) or type one statement of your own; show its rows or its `EXPLAIN QUERY PLAN`. |
| Manage | Add, change and delete records (see below). |
| Activity log | The most recent operations from `logs/activity.log`, newest first, with their inputs and outcome: level `INFO` for a success, `WARNING` for a refused request (an invalid value, a record that does not exist, a name already taken, a statement the SQL page refuses, a file without the required columns, a page opened before any data were loaded) and `ERROR` for any other failure. Only an error keeps its traceback in the file, where paths are written relative to the working directory and the home directory, the Python installation and its environment appear as `~`, `<python>` and `<environment>`. A read the page makes whenever it is drawn and that fails the same way on every rerun, such as while another program locks the database, is logged once until it succeeds or fails differently; every action a user takes (submitting a form, applying filters, starting a load or an export) is logged each time, also when it fails as before. Works before any data are loaded. |

**SQL console protections.** Statements typed on the SQL page run in a restricted console
(`storage/console.py`, `storage/database.py`):

- a new read-only connection (`mode=ro`) for every statement, closed afterwards;
- an authorizer that allows only reading: writes, schema changes, `PRAGMA`, `ATTACH`,
  `VACUUM INTO`, temporary tables and transactions are refused, as are the functions
  `load_extension`, `fts3_tokenizer`, `readfile`, `writefile` and `edit`;
- no attached databases (`SQLITE_LIMIT_ATTACHED` is 0) and no string or BLOB value above
  1,000,000 bytes;
- a time limit per statement (`ui.sql_timeout_secs`, 2 seconds) enforced by a progress handler;
- at most `ui.sql_row_limit` (1,000) rows, with a notice when there were more;
- exactly one statement per run.

A refused statement shows the reason and changes nothing. A failure of the database itself,
such as a lock held by another program, is reported as such, with what to do.

**Exports.** The Excel workbook stores every text cell as text, never as a formula: an item
name beginning with `=` stays a name, with Excel's quote prefix. CSV files hold the values
exactly as they are, as plain data for other programs, so a spreadsheet program that opens one
may still read such a name as a formula. Each file is written under a temporary name beside
its destination and renamed only when complete, so an export that fails, for example on a full
disk or on a control character an Excel sheet cannot store, leaves the previous file as it was.

**Manage page.** One form per operation:

- *Add a line*: member number, date (`YYYY-MM-DD`), item and quantity. The member and the basket
  are created if they do not exist; adding an item the basket already holds increases its
  quantity. A line holds 1 to 1,000 units (`MAX_QUANTITY` in `validation.py`): a request that
  would take it past 1,000 is refused and changes nothing, and replacing an item cannot merge
  two lines beyond it either. The date must be from 2000-01-01 (`MIN_BASKET_DATE` in
  `validation.py`) to today; any other date is refused and changes nothing, while the import
  loads the dates of a file as they are. Items are picked from the existing list; a new item
  needs the **New item** box ticked and a second confirmation. An item name may not contain a control character or `;`, which
  separates the items of a basket in the AI-ready export; the import quarantines such a row
  (reason `invalid_item`).
- *Change or delete lines of a basket*: enter a basket number (the `basket_id` column on the
  Browse page), then change a line's quantity, replace a line's item, delete a line (the
  confirmation says if the basket would become empty and be deleted too) or delete the whole
  basket (the confirmation states how many lines it holds).
- *Rename an item*: renames it in every basket, after a confirmation that states how many
  baskets change.

Changes stay until the dataset is refreshed on the Data page.

## Configuration

`config.toml` in the project root holds every setting. Another file can be used with
`--config PATH` or the `BASKET_CONFIG` environment variable. The file must be saved as UTF-8,
as TOML requires; a file in another encoding (such as the UTF-16 Windows Notepad writes as
"Unicode") is refused with a message saying so. Relative paths are resolved against the
directory of the configuration file. Every key is checked when the file is read, and an error
names the offending key; a path holding a NUL character (`\u0000`) is refused there too.
`[paths]`, `[cleaning]`, `[analytics]` and `[ui]` are required; `[validation]` and
`[benchmark]` may be left out (the defaults below apply), but if present they must contain
every key.

| Section | Keys (default) | Used for |
|---|---|---|
| `[paths]` | `raw_csv` (`Supermarket_dataset_PAI.csv`), `database` (`data/processed/basket.db`), `cleaned_csv`, `rejects_csv` (`data/processed/`), `export_dir` (`exports`), `evidence_dir` (`evidence`), `log_file` (`logs/activity.log`) | Input and output locations |
| `[cleaning]` | `required_columns` (`Member_number`, `Date`, `itemDescription`), `date_format` (`%d-%m-%Y`) | Loading and cleaning the CSV file. The cleaner reads these three columns by name, so `required_columns` must include all three; further names make the loader also require those columns in the file. `date_format` must hold a day, a month and a year (it is checked by writing a date and reading it back). |
| `[analytics]` | `default_top_n` (10; 1 to 50), `default_metric` (`lift`; or `count`, `confidence`), `min_pair_count` (10), `network_min_weight` (50), `bfs_min_weight` (30); the three minimums 1 to 1,000,000 | Ranking lengths, the default recommendation metric, the minimum shared baskets for recommendations, the edge threshold of the network chart CH-5 and the default minimum co-occurrence of a link in the Relationships page's breadth-first section. The dashboard starts its number boxes at these values, and a starting value above a box's maximum would stop the page, hence the upper limits. |
| `[validation]` | `shuffles` (1000; 3 to 2,000), `seed` (20261209), `pair_threshold` (30) | Permutation null model. It needs at least three shuffles, and the raw rows (the sum of the quantities) times the shuffles may be at most 100,000,000, which keeps a run within about four minutes: 2,000 shuffles of the real data, 200 of the largest data it takes (500,000 raw rows). |
| `[ui]` | `page_size` (50; 1 to 1,000), `sql_row_limit` (1000; 1 to 1,000,000), `sql_timeout_secs` (2; a finite number of seconds) | Browse paging and the SQL console limits |
| `[benchmark]` | `scales` (`[1, 2, 4, 8]`; each 1 to 16), `candidate_counts` (`[100, 1000, 10000, 100000, 1000000]`; each 1 to 1,000,000), `top_k` (10; 1 to 100), `repeats` (3; 1 to 10), `seed` (20261209) | The `benchmark` command. The upper limits keep a run's time and memory near those of the defaults. |

## Quality gates and tests

The same five checks run in CI on Python 3.11, 3.12, 3.13 and 3.14:

```bash
uv run ruff check .                                              # lint
uv run ruff format --check .                                     # formatting
uv run pyright                                                   # type check, strict for src/
uv run pytest --cov --cov-report=term-missing                    # tests with coverage
uv run coverage report --include="*/algorithms/*,*/ingestion/*" --fail-under=95
```

In a pip environment, drop `uv run`. Pyright looks for the environment in `.venv`, so give the
pip environment that name as shown above. Coverage must reach 85% (`fail_under` in
`pyproject.toml`) and is measured over everything except the presentation layer `ui/`, which the
UI tests exercise separately; `--cov` takes the package to measure from `pyproject.toml`
(`source_pkgs`), so it is named only once. The last command checks `algorithms/` and
`ingestion/` on their own against 95%, from the data the test run saved in `.coverage`, because
coverage has a single threshold of its own. Warnings raised while tests run fail them. One test,
`unit/test_database.py::test_db_06_autocommit_false_is_detected`, is skipped on Python 3.11,
whose `sqlite3` module has no `autocommit` setting; it runs on the other three versions.

| Test directory | Contents |
|---|---|
| `tests/unit/` | Single modules, including the layering and size rules in `test_architecture.py` |
| `tests/integration/` | The pipeline, repository, services and CLI working together; the `golden` tests |
| `tests/property/` | Property-based tests of the graph and the heap (Hypothesis) |
| `tests/ui/` | Every dashboard page, run headless with Streamlit's `AppTest` |
| `tests/fixtures/`, `tests/support/` | Small CSV files with hand-worked expected results; shared helpers |

Tests marked `golden` run the pipeline on the real dataset in a temporary directory and check the
reference figures above; some also cross-check the graph against NetworkX. Select or skip them
with:

```bash
uv run pytest -m golden
uv run pytest -m "not golden"
```

No test writes to `data/`, `evidence/`, `exports/` or `logs/`.

## Project structure and architecture

```text
.github/workflows/ci.yml     CI: ruff, pyright, pytest and coverage on Python 3.11-3.14
Supermarket_dataset_PAI.csv  Raw dataset (read-only input)
config.toml                  All settings
pyproject.toml               Package metadata, dependencies, ruff/pyright/pytest/coverage settings
uv.lock, requirements.txt    Locked dependency versions (for uv and for pip)
.python-version              Python version uv uses (3.12)
data/processed/
  cleaned_basket_lines.csv   Cleaned dataset, one row per basket and item (written by ingest)
  rejected_rows.csv          Rows ingest quarantined, with the reason for each
docs/bug_log.md              Log of defects found and how they were fixed
src/basket_analytics/
  __main__.py                python -m basket_analytics
  config.py, config_reader.py  Reads and validates config.toml
  models.py, exceptions.py   Immutable domain objects; exception hierarchy
  validation.py              Validation and normalisation of user input
  activity_log.py            Activity log file
  pipeline.py                Ingestion pipeline: load, clean, write outputs, store
  ingestion/                 Reading the CSV file and cleaning it
  storage/                   SQLite schema (schema.sql) and its upgrade, connections, repository,
                             named queries, filters, restricted SQL console, SQL timings; the only
                             place SQL appears
  algorithms/                Graph, heap, recommendations, null model, timings (standard library)
  analytics/                 Services: statistics, algorithms on stored data, saved validation
                             results, benchmark runs
  visualisation/             matplotlib charts CH-1 to CH-7 and the benchmark charts
  export/                    CSV, Excel and AI-ready exports
  ui/                        Command line (cli*.py) and dashboard (streamlit_app.py, web_pages/)
tests/                       See above
```

Created when the system runs: `data/processed/basket.db` (with its `-wal`, `-shm` and
`-journal` files), `logs/` and `exports/` in the project root, all ignored by git; `evidence/`
(files written by `queries`, `charts`, `validate` and `benchmark`, in `evidence/sql/`,
`evidence/charts/` and `evidence/algorithms/`). Also under `evidence/`: `screenshots/` (the
dashboard pages), `exports/` (copies of the files the dashboard's exports wrote: the filtered
lines, the statistics tables and workbook, the AI-ready tables) and `terminal/` (what commands
such as `ingest` and `benchmark` printed). `ingest` also rewrites
`data/processed/cleaned_basket_lines.csv` and `rejected_rows.csv`; these two are kept in the
repository as the cleaned dataset, and a fresh `ingest` of `Supermarket_dataset_PAI.csv`
reproduces them byte for byte.

**Database.** `storage/schema.sql` defines `members`, `items`, `baskets` (unique per member and
day), `basket_items` (basket, item, quantity: a whole number from 1 to 1,000), `import_runs` and
`meta`, with primary and foreign keys, `CHECK` constraints, indexes on the basket date and on
item lookups, and two views (`v_basket_lines`, `v_basket_summary`). Triggers raise the data
version in `meta` whenever a basket line changes, an item is renamed or a basket moves to
another member or day, also for writes made outside the program. The schema records its
version in `PRAGMA user_version`. A database made by an earlier version of the program, whose
quantities had no upper limit, can still be read and changed; the next `ingest` or **Load
dataset** brings it to the current schema in the same transaction that replaces its lines
(`storage/schema_upgrade.py`), so a line above the limit does not stop the load, and a load
that fails leaves the database as it was. A database made by a newer version of the program is
refused and left unchanged.

**Layers.** Dependencies point downwards only:

| Layer | Packages |
|---|---|
| Presentation | `ui/` (argparse CLI, Streamlit dashboard) |
| Services | `pipeline.py`, `analytics/`, `visualisation/`, `export/` |
| Core | `algorithms/` |
| Data | `storage/`, `ingestion/` |

`config.py`, `config_reader.py`, `models.py`, `exceptions.py`, `validation.py`, `paths.py` and
`activity_log.py` are shared; `config.py` takes the defaults of `[benchmark]` and the names of
the ranking metrics from `algorithms/`, which depends on the standard library only.

The presentation layer reaches the data in three ways. Statistics, algorithms, charts, exports,
the validation and the benchmark go through the services. Plain retrieval and changes to
records call `BasketRepository` directly, because the repository already is the interface for
them and a service would only pass the call on: the Browse page (the filtered lines), the
Manage page with `ui/manage_actions.py` (adding, changing and deleting records), the Data page
(table counts and recent imports), the dashboard's check that data exist
(`ui/web_services.py`) and the Relationships page (the data version that decides whether a
saved validation is current). SQL typed by the user runs only through the restricted
`SqlConsole` on the SQL page, and the `queries` command uses `SqlConsole` and `BasketReader`
for the named queries and their plans. The other commands (`summary`, `charts`, `validate`,
`benchmark`) create the repository only to hand it to the services; `validate` also reads the
data version. No presentation module contains SQL or opens SQLite itself.

`tests/unit/test_architecture.py` enforces the rules by scanning the source:

- only `ui/` imports `argparse` or `streamlit`;
- SQL appears only under `storage/`, both as string literals and as `.sql` files; nothing in
  `ui/` contains an SQL statement or imports `sqlite3`;
- `algorithms/` imports only the standard library and, from the project, only `algorithms`,
  `exceptions` and `models`, so the data structures work without a database, pandas or a user
  interface.

It also checks the two NFR-5 limits ruff has no stable rule for: no source file under
`src/basket_analytics/` is longer than 400 lines, and no function nests `if`, `for`, `while`,
`with`, `try` or `match` statements more than 4 deep (the counting rule is in the test).

## Data structures and algorithms

All in `src/basket_analytics/algorithms/`, standard library only. `analytics/algorithm_service.py`
serves them from the database at basket or member scope.

| What | Where | Notes |
|---|---|---|
| Co-occurrence graph | `graph.py`, `CooccurrenceGraph` | Adjacency dict `dict[str, dict[str, int]]`; each undirected edge is stored in both directions with its weight, the number of baskets containing both items. Built in O(sum of m²) for baskets of m distinct items; baskets can be added and removed. |
| Bounded min-heap, top-k | `heap.py`, `BoundedMinHeap`, `top_k` | Keeps the best k of n candidates with the worst at the root: O(n log k) time, O(k) extra memory, against O(n log n) for a full sort. Ties rank by name. Every ranking below uses it. |
| Recommendations | `recommend.py`, `recommend`; metrics in `metrics.py` | Related items for one item, ranked by count, confidence or lift, ignoring pairs below the minimum co-occurrence. |
| Most common pairs, hub items | `recommend.py`, `top_pairs`, `hub_items` | Heaviest edges; items with the largest weighted degree. |
| Breadth-first traversal | `graph.py`, `CooccurrenceGraph.breadth_first` | Items within a number of hops over edges of at least a minimum weight, with a `deque`; O(V + E). Served by `AlgorithmService.related_within` to the Relationships page. |
| Frequent triples | `recommend.py`, `frequent_triples` | Triangles in the graph as candidates, then counted in the baskets. |
| Permutation null model | `validation.py`, `AssociationValidator`; `validation_results.py` | Shuffles the item column of the raw rows R times with a seeded `random.Random`, keeping every basket's size and every item's frequency, rebuilds the graph each time and compares the real data with the shuffles: global indicators and a z-score for every pair. Refuses more than 500,000 raw rows (`MAX_SHUFFLED_ROWS`, about 13 times the real data) and more than 100,000,000 rows shuffled in all, the raw rows times the shuffles (`MAX_TOTAL_SHUFFLED_ROWS`); at that limit the slowest data measured took 223 seconds and 153 MB. The measurements, and the case they do not cover (data with thousands of distinct items), are in the docstrings. |
| Family-wise thresholds | `familywise.py` | Westfall-Young max-T critical values and adjusted p-values for the per-pair z-scores, for all pairs and for frequent pairs. Every verdict is that of the adjusted p-value: beyond chance below 0.01, borderline below 0.10, otherwise within chance. |
| Hypergeometric comparator | `significance.py` | Per-pair hypergeometric test with Benjamini-Hochberg selection. |
| Timing experiments | `benchmark.py` | Graph construction by scale, heap against sort with the candidates in random and in ascending order; used by `benchmark`. |

## Requirements traceability

Every requirement the system was built to, grouped by the seven required features of the
coursework brief, followed by the non-functional requirements. FR is a functional requirement,
EXT an extension feature, NFR a non-functional requirement; these identifiers in the source, the
tests and `docs/bug_log.md` refer to this table. "Implemented in" names modules under
`src/basket_analytics/`, "Verified by" names test files under `tests/` (`::` and a name, or a
name pattern ending in `*`, select individual tests), and "Evidence" names files under
`evidence/` written by the commands above, or the dashboard page that shows the result;
screenshots of the pages are in `evidence/screenshots/`. Q01 to Q14 are the named queries of
`storage/queries.py`, CH-1 to CH-7 the charts of `visualisation/charts.py`, and ALG-1 to ALG-5
the graph algorithms listed in `algorithms/recommend.py`.

### 1. Software design and object-oriented programming

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-1.1 | Separate classes for loading, cleaning, database management, data access, analytics, algorithms, visualisation, export, logging and user interaction | `DataLoader`, `DataCleaner`, `DatabaseManager`, `BasketRepository`, `BasketAnalytics`, `AlgorithmService`, `VisualisationService`, `ReportExporter`, `ActivityLogger`, `CommandLineInterface` and the dashboard pages | One test module per class, e.g. `unit/test_loader.py`, `unit/test_cleaner.py`, `unit/test_database.py`, `integration/test_algorithm_service.py` | [Project structure](#project-structure-and-architecture) |
| FR-1.2 | Dependencies point one way: interface, services, data access, database; `algorithms/` uses only the standard library | Package layout ([Layers](#project-structure-and-architecture)) | `unit/test_architecture.py` | — |
| FR-1.3 | Encapsulation, abstraction, inheritance and polymorphism, composition | `RankingMetric` and its three subclasses (`algorithms/metrics.py`); `ReportExporter` with `CsvExporter` and `ExcelExporter` (the Analytics page writes its statistics through both by the same `export` call); the `BasketSystemError` hierarchy (`exceptions.py`); `BasketRepository` from `BasketReader` and `BasketWriter`; services holding a store | `unit/test_metrics.py::test_new_metric_needs_no_change_to_the_algorithm`, `unit/test_exporters.py::test_report_exporter_is_abstract`, `unit/test_exceptions_and_models.py` | — |
| FR-1.4 | Type annotations and docstrings on every public method | Whole package | `ruff check .` (rules `ANN`, `D`) and `pyright` | CI runs |
| FR-1.5 | Services depend on the `BasketStore` protocol, not on SQLite; a second, in-memory store exists | `storage/store.py` `BasketStore`; `tests/support/in_memory_store.py` | `unit/test_basket_analytics.py` and `integration/test_algorithm_service.py`, run on both stores; `test_store_01_*` | — |

### 2. Data loading, cleaning and preparation

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-2.1 | Load the CSV file and check the three required columns | `ingestion/loader.py` `DataLoader`; `MissingColumnsError` | `unit/test_loader.py` (`test_load_03_*`) | `ingest` output; Data page |
| FR-2.2 | Detect missing values, duplicate rows, inconsistent item names and invalid dates, with a count of each | `ingestion/cleaner.py` `DataCleaner`; `models.py` `CleaningReport` | `unit/test_cleaner.py` (`test_clean_01_*` to `test_clean_07_*`); `integration/test_golden_cleaning.py` | `ingest` cleaning report; Data page |
| FR-2.3 | Parse `Date` day-first (`%d-%m-%Y`) into ISO dates | `DataCleaner.parse_dates` | `unit/test_cleaner.py::test_clean_04_dates_are_day_first_and_iso_formatted` | Browse page |
| FR-2.4 | Basket key from member number and date | `DataCleaner.add_basket_keys` | `unit/test_cleaner.py::test_clean_08_basket_key_combines_member_and_iso_date`; `integration/test_golden_cleaning.py` (14,963 baskets) | Browse page |
| FR-2.5 | One basket per member and day | `storage/schema.sql` (`baskets`, unique per member and day); `BasketWriter.replace_all` | `integration/test_golden_ingest.py::test_table_counts` | `ingest` table counts; Data page |
| FR-2.6 | Handle duplicate member-day-item rows, and say how: merged into a quantity | `DataCleaner.merge_duplicates` | `unit/test_cleaner.py` (`test_clean_06_*`, `test_clean_07_*`); `integration/test_golden_cleaning.py::test_duplicates_merge_into_quantities` | [Overview](#overview); `ingest` output |
| FR-2.7 | Rows that cannot be cleaned are quarantined with a reason, never dropped | `DataCleaner` steps 2 to 5; `IngestionPipeline` writes them out | `unit/test_cleaner.py::test_clean_10_accepted_plus_rejected_equals_input`; `integration/test_pipeline.py::test_rejected_csv_keeps_original_values_and_reasons` | `data/processed/rejected_rows.csv` (in the repository, rewritten by `ingest`; only the header line, because the real data have no rejected rows) |
| FR-2.8 | Write the cleaned data set | `pipeline.py` `IngestionPipeline` | `integration/test_pipeline.py::test_clean_11_cleaned_csv_matches_the_database` | `data/processed/cleaned_basket_lines.csv` (in the repository, rewritten by `ingest`) |

### 3. SQL database, CRUD and retrieval

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-3.1 | Tables `members`, `items`, `baskets` and `basket_items` with primary and foreign keys | `storage/schema.sql`; `DatabaseManager.create_schema` | `unit/test_database.py`; `integration/test_golden_ingest.py::test_integrity_checks` | `storage/schema.sql` |
| FR-3.2 | Insert the cleaned records | `storage/writer.py` `BasketWriter.replace_all`, called by `IngestionPipeline` | `unit/test_repository.py` (`test_repo_01_*`); `integration/test_golden_ingest.py::test_table_counts` | `ingest` table counts; Data page |
| FR-3.3 | Retrieve by member, item, date and date range | `storage/reader.py` `BasketReader.find_lines`; `storage/filters.py` | `unit/test_repository_reads.py` (`test_repo_05_*`) | Browse page |
| FR-3.4 | Update a line's quantity (1 to 1,000) | `BasketWriter.update_quantity`; `validation.py` `MAX_QUANTITY`; `storage/schema.sql` | `unit/test_repository_writes.py` (`test_repo_12_*`, `test_a_quantity_above_the_largest_quantity_cannot_be_set`); `unit/test_database.py::test_db_04_constraints_reject_invalid_writes`; `ui/test_pages_changes.py::test_change_a_quantity` | Manage page |
| FR-3.5 | Delete one line, or a whole basket with its lines | `BasketWriter.delete_line`, `delete_basket` | `unit/test_repository_writes.py` (`test_repo_13_*`, `test_repo_14_*`); `ui/test_pages_changes.py` (`test_delete_a_*`) | Manage page |
| FR-3.6 | Add a purchase for an existing or a new member, dated from 2000-01-01 to today | `BasketWriter.add_line`; `validation.py` `MIN_BASKET_DATE`, `InputValidator.validate_basket_date` | `unit/test_repository_writes.py` (`test_repo_10_*`, `test_repo_11_*`, `test_add_line_refuses_a_day_outside_the_basket_dates_without_writing`); `unit/test_validation.py` (`test_basket_date_*`); `ui/test_pages_changes.py` (`test_ui_02_an_added_line_can_be_found_on_browse`, `test_a_date_before_2000_is_explained_and_nothing_is_added`) | Manage page |
| FR-3.7 | Summary queries | Q01 to Q07 in `storage/queries.py` `QueryLibrary` | `unit/test_queries.py`; `integration/test_golden_analytics.py` | `evidence/sql/named_queries.md`, `Q01.csv` to `Q07.csv`; SQL page |
| FR-3.8 | Indexes for retrieval by member, date and item | `storage/schema.sql`: `UNIQUE (member_id, basket_date)`, `idx_baskets_date`, `idx_basket_items_item` | `integration/test_query_plans.py` | `evidence/sql/query_plans.csv`; plans in `named_queries.md` |
| FR-3.9 | Every value in SQL is a bound parameter | Placeholders throughout `storage/`; `storage/filters.py` `WhereClause` | `unit/test_filters.py`; `unit/test_repository_reads.py::test_repo_08_filter_text_is_plain_text`; `unit/test_architecture.py` (SQL only in `storage/`) | — |
| FR-3.10 | Writes run in a transaction and roll back on failure | `DatabaseManager.transaction` | `unit/test_database.py::test_db_03_transaction_rolls_back_every_write_on_error`; `unit/test_repository.py::test_repo_03_failed_import_leaves_previous_data_untouched` | — |
| FR-3.11 | Replace the item of one line; rename an item after showing how many baskets it changes | `BasketWriter.replace_line_item`, `rename_item`; `BasketReader.count_baskets_with_item` | `unit/test_repository_writes.py` (`test_repo_16_*`); `ui/test_pages_changes.py::test_ui_02_rename_shows_the_affected_baskets_and_waits_for_confirmation` | Manage page |
| FR-3.12 | Record each import's source file, MD5, time and row counts | `import_runs` table; `BasketWriter.replace_all` | `unit/test_repository.py::test_repo_04_import_records_one_run`; `integration/test_golden_ingest.py::test_import_run_is_recorded` | `ingest` output; Data page (recent imports) |
| FR-3.13 | The database keeps the data version: triggers raise it on every write | `storage/schema.sql` (`meta`, `trg_*` triggers, including `trg_baskets_update`); `BasketReader.data_version`; `storage/schema_upgrade.py` for a database made by an earlier version | `unit/test_repository.py` (`test_ver_01_*`); `unit/test_database.py::test_creating_the_schema_upgrades_an_earlier_database_in_place` | — |
| FR-3.14 | Measured SQL performance: lookups with and without indexes at several data sizes, and the self-join | `storage/sql_benchmark.py` `SqlBenchmark`; `analytics/benchmark_service.py` | `unit/test_sql_benchmark.py`; `integration/test_benchmark_service.py` | `evidence/sql/benchmark_lookups.csv`, `benchmark_pairs.csv`; `evidence/algorithms/benchmark_summary.md` |

### 4. Basket statistics, filtering and AI-ready insights

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-4.1 | Overview: units, members, items and baskets | Q01; `analytics/basket_analytics.py` `BasketAnalytics.summary` | `unit/test_basket_analytics.py::test_an_01_summary`; `integration/test_golden_analytics.py::test_overview` | `evidence/sql/Q01.csv`; `summary`; Analytics page |
| FR-4.2 | Most and least purchased items | Q02, Q03; `top_items`, `bottom_items` | `test_an_02_*`; `integration/test_golden_analytics.py::test_most_purchased_items` | `Q02.csv`, `Q03.csv`; `evidence/charts/ch1_top_items.png` |
| FR-4.3 | Most active members and purchases per member | Q04, Q12; `top_members`, `member_features` | `test_an_03_*`; `integration/test_golden_analytics.py::test_member_activity` | `Q04.csv`, `Q12.csv`; `ch4_top_members.png` |
| FR-4.4 | Baskets per day and per month | Q05, Q06; `monthly_baskets`, `daily_baskets` | `test_an_04_*`; `integration/test_golden_analytics.py::test_baskets_per_month` | `Q05.csv`, `Q06.csv`; `ch2_monthly_baskets.png`, `ch6_weekday_baskets.png` |
| FR-4.5 | Basket sizes | Q07; `basket_sizes` | `test_an_05_*`; `integration/test_golden_analytics.py::test_basket_size_distribution` | `Q07.csv`; `ch3_basket_sizes.png` |
| FR-4.6 | Common item combinations | Q08; `BasketAnalytics.top_pairs` | `test_an_06_*`; `integration/test_golden_analytics.py::test_q08_every_pair` | `Q08.csv`; `ch5_cooccurrence_network.png` |
| FR-4.7 | "Customers who bought this also bought", with count, confidence and lift | Q09; `BasketAnalytics.also_bought`; `AlgorithmService.recommend` | `test_an_07_*`; `integration/test_cross_validation.py::test_recommendations_equal_q09` | `Q09.csv`; Relationships page |
| FR-4.8 | At least three filters: member, item name, date range | `models.py` `BasketFilter`; `storage/filters.py` | `unit/test_filters.py`; `unit/test_repository_reads.py` (`test_repo_05_*`, `test_repo_06_*`) | Browse page |
| FR-4.9 | Three more filters: year and month, basket size range, item frequency | `BasketFilter`; `storage/filters.py` | `unit/test_repository_reads.py` (`test_repo_07_*`) | Browse page |
| FR-4.10 | Repeat purchases: a member buying the same item in several baskets | Q10; `repeat_purchasers` | `test_an_09_repeat_purchasers`; `integration/test_golden_analytics.py::test_repeat_purchasers` | `Q10.csv`; Analytics page |
| FR-4.11 | Analyses in both SQL and Python | Named queries in `storage/queries.py`; graph algorithms in `algorithms/` | `integration/test_cross_validation.py` (graph against Q08, Q09, Q13, Q14); `integration/test_cross_validation_after_edits.py` (Q08, Q13, Q14 after items are added and renamed) | `evidence/sql/benchmark_pairs.csv` (`agrees`) |
| FR-4.12 | AI-ready export: one row per member with features, one row per basket with its items | `BasketAnalytics.member_features`, `basket_transactions`; `export/exporters.py` `export_ai_ready` | `test_an_10_*` (`unit/test_basket_analytics.py`, `unit/test_exporters.py`); `ui/test_pages_changes.py::test_ai_ready_export`; `integration/test_golden_charts.py` | Analytics page export (`exports/ai_ready/`) |
| FR-4.13 | Test whether the associations exceed chance with a permutation null model that keeps basket sizes, and label each recommendation | `algorithms/validation.py` `AssociationValidator`, `algorithms/familywise.py`; `AlgorithmService.validate_associations`; `analytics/validation_store.py` | `unit/test_association_validation.py`, `unit/test_familywise.py`, `unit/test_validation_store.py`; `integration/test_golden_algorithms.py`; `integration/test_cli_charts_validate.py::test_summary_counts_the_verdicts_of_the_table_not_passes_of_the_critical_value` | `evidence/algorithms/validation_summary.md`, `validation_summary.csv`, `validation_basket.json`, `ch7_observed_vs_shuffled.png`; Relationships page |
| FR-4.14 | Common three-item combinations | Q13; `BasketAnalytics.top_triples`; `algorithms/recommend.py` `frequent_triples` | `unit/test_basket_analytics.py::test_top_triples`; `integration/test_cross_validation.py::test_three_item_combinations_equal_q13` | `Q13.csv`; Relationships page |
| FR-4.15 | Member-level "also bought": items one member bought in any of their baskets, validated against chance like the basket level | Q14; `BasketAnalytics.member_pairs`; `AlgorithmService` at `Scope.MEMBER`; `validate --scope member` (`ui/cli_validate.py`) | `integration/test_cross_validation.py::test_member_level_graph_equals_q14`; `ui/test_pages_changes.py::test_member_scope_counts_members`; `integration/test_cli_charts_validate.py::test_validate_at_member_scope_writes_its_own_files_beside_the_basket_files` | `Q14.csv`; `evidence/algorithms/validation_member.json`, `validation_summary_member.md`, `validation_summary_member.csv`, `ch7_observed_vs_shuffled_member.png`; Relationships page (member scope) |

### 5. Data structures and algorithms

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-5.1 | Own weighted, undirected item co-occurrence graph with adjacency lists, no NetworkX | `algorithms/graph.py` `CooccurrenceGraph` | `unit/test_graph.py`; `property/test_graph_properties.py`; `integration/test_golden_algorithms.py::test_matches_networkx` | `evidence/charts/ch5_cooccurrence_network.png`; Relationships page |
| FR-5.2 | ALG-1: the top k related items of an item, from its neighbours in the graph | `algorithms/recommend.py` `recommend` | `unit/test_metrics.py` (`test_recommend_by_*`) | Relationships page |
| FR-5.3 | Explain why the structures fit, how data are represented, which algorithms run, what they output, and their Big-O | [Data structures and algorithms](#data-structures-and-algorithms); docstrings in `algorithms/` | — | `evidence/algorithms/benchmark_summary.md` |
| FR-5.4 | Own bounded min-heap for top-k selection | `algorithms/heap.py` `BoundedMinHeap`, `top_k` | `unit/test_heap.py`; `property/test_heap_properties.py::test_top_k_equals_sort_then_slice` | `evidence/algorithms/benchmark_top_k.csv`, `benchmark_heap_vs_sort.png` |
| FR-5.5 | ALG-2 most common item pairs; ALG-3 hub items | `algorithms/recommend.py` `top_pairs`, `hub_items` | `unit/test_heap.py::test_top_pairs`, `::test_hub_items`; `integration/test_golden_algorithms.py::test_degrees_and_hub_items` | Relationships page |
| FR-5.6 | Check the Big-O claims with measurements | `algorithms/benchmark.py`; `analytics/benchmark_service.py` | `unit/test_heap.py::test_graph_build_timing_rows`; `integration/test_benchmark_service.py`; `integration/test_cli_benchmark.py` | `evidence/algorithms/benchmark_graph_build.csv`, `benchmark_top_k.csv`, `benchmark_graph_vs_sql.png`, `benchmark_heap_vs_sort.png` |
| FR-5.7 | The graph's edge weights equal the SQL self-join | `CooccurrenceGraph`; Q08 | `integration/test_cross_validation.py::test_graph_edges_equal_q08`; `integration/test_benchmark_service.py::test_the_graph_and_the_self_join_agree_at_every_scale` | `evidence/sql/benchmark_pairs.csv` (`agrees`) |
| FR-5.8 | ALG-4: breadth-first traversal | `CooccurrenceGraph.breadth_first`; `AlgorithmService.related_within` | `unit/test_graph.py` (`test_breadth_first_*`); `ui/test_relationships_reach.py` | Relationships page ("Within a few steps of") |
| FR-5.9 | Polymorphic ranking metrics: `RankingMetric` with count, confidence and lift, registered in one place (`METRICS`) | `algorithms/metrics.py` | `unit/test_metrics.py` (including `test_a_registered_metric_is_a_valid_choice_everywhere`); `ui/test_pages_changes.py::test_a_registered_metric_is_offered_on_the_relationships_page` | Relationships page (metric choice) |
| FR-5.10 | ALG-5: triangles of the graph as candidate triples, then counted in the baskets | `algorithms/recommend.py` `triangle_candidates`, `frequent_triples` | `unit/test_heap.py::test_triangle_candidates`; `integration/test_cross_validation.py::test_three_item_combinations_equal_q13` | Relationships page |

### 6. Interface, visualisation and export

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| FR-6.1 | Load or refresh the dataset | `ui/web_pages/data.py`; `ingest` | `ui/test_pages.py::test_ui_02_load_shows_the_report_counts_and_import`, `::test_confirmed_refresh_rebuilds_the_database` | Data page |
| FR-6.2 | View the cleaned records | `ui/web_pages/browse.py` | `ui/test_pages.py::test_ui_02_browse_shows_every_line_then_the_filtered_ones`, `::test_browse_pages_through_the_lines` | Browse page |
| FR-6.3 | Run SQL queries | `ui/web_pages/sql.py`; `storage/console.py` `SqlConsole`; `DatabaseManager.open_restricted` | `unit/test_console.py`; `unit/test_console_refusals.py`; `integration/test_console_real.py`; `ui/test_pages.py::test_ui_02_run_a_named_query` | SQL page; `evidence/sql/named_queries.md` |
| FR-6.4 | Filter basket data | `ui/web_pages/browse.py`; `ui/form_inputs.py` | `ui/test_pages.py::test_ui_02_browse_shows_every_line_then_the_filtered_ones`, `::test_invalid_filters_are_explained_and_not_applied` | Browse page |
| FR-6.5 | Add, change and delete records | `ui/web_pages/manage.py`; `ui/manage_actions.py` | `ui/test_pages_changes.py`; `ui/test_frames_and_actions.py` | Manage page |
| FR-6.6 | Generate statistics | `ui/web_pages/analytics.py`; `summary` | `ui/test_pages_changes.py::test_analytics_shows_the_figures_tables_and_charts`; `integration/test_cli.py::test_cli_02_summary_prints_overview_and_rankings` | Analytics page |
| FR-6.7 | Run the selected algorithm | `ui/web_pages/relationships.py` | `ui/test_pages_changes.py::test_running_the_validation_saves_it_and_annotates_every_row`; `ui/test_relationships_reach.py` | Relationships page |
| FR-6.8 | Export results | Browse page (filtered lines), Analytics page (statistics and AI-ready tables) | `ui/test_pages.py::test_export_filtered_csv_writes_a_file_and_offers_it`; `ui/test_pages_changes.py::test_statistics_export_writes_csv_files_and_one_workbook`, `::test_ai_ready_export` | Browse and Analytics pages (`exports/`) |
| FR-6.9 | View visualisations | Analytics page (CH-1 to CH-4, CH-6); Relationships page (CH-5, CH-7) | `ui/test_pages_changes.py::test_analytics_shows_the_figures_tables_and_charts`, `::test_member_scope_counts_members` | Analytics and Relationships pages |
| FR-6.10 | At least three charts | `visualisation/charts.py` `VisualisationService`: CH-1 to CH-7 | `unit/test_charts.py`; `integration/test_golden_charts.py` | `evidence/charts/ch1_top_items.png` to `ch7_observed_vs_shuffled.png` |
| FR-6.11 | Subcommands `ingest`, `summary`, `queries`, `charts`, `validate` and `benchmark` | `ui/cli.py` `CommandLineInterface`; `ui/cli_*.py` | `integration/test_cli.py`; `integration/test_cli_charts_validate.py`; `integration/test_cli_benchmark.py` | Every file under `evidence/sql/`, `evidence/charts/`, `evidence/algorithms/` |

### 7. Extension features

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| EXT-1 | Export filtered data to CSV | `export/exporters.py` `CsvExporter`; Browse page | `unit/test_exporters.py` (`test_exp_01_*`, `test_csv_*`); `ui/test_pages.py::test_export_filtered_csv_writes_a_file_and_offers_it` | Browse page (`exports/filtered_basket_lines.csv`) |
| EXT-2 | Export reports to Excel | `ExcelExporter`; Analytics page | `unit/test_exporters.py` (`test_exp_02_*`, `test_excel_*`, `test_text_that_looks_like_a_formula_is_stored_as_text`); `ui/test_pages_changes.py::test_statistics_export_writes_csv_files_and_one_workbook` | Analytics page (`exports/basket_statistics.xlsx`) |
| EXT-3 | Log user activity | `activity_log.py` `ActivityLogger`; `ui/cli_common.py`; `ui/web_feedback.py` | `unit/test_activity_log.py`; `*_recorded_in_the_activity_log` in `integration/test_cli*.py` | Activity log page; `logs/activity.log` |
| EXT-4 | Handle invalid input with a readable message | `validation.py` `InputValidator`; `ui/form_inputs.py`; `exceptions.py` | `unit/test_validation.py`; `ui/test_form_inputs_and_wording.py`; `ui/test_pages_changes.py::test_ui_02_an_invalid_date_is_explained_and_nothing_is_added` | Messages on every page |
| EXT-5 | Add, update and delete basket records | As FR-3.4 to FR-3.6 | As FR-3.4 to FR-3.6 | Manage page |
| EXT-6 | Configuration file | `config.toml`; `config.py` `AppConfig` (read with `tomllib`) | `unit/test_config.py` | [Configuration](#configuration) |
| EXT-7 | Unit tests | `tests/` (pytest, Hypothesis) | CI on Python 3.11, 3.12, 3.13 and 3.14, with at least 95% coverage of `algorithms/` and `ingestion/` | [Quality gates and tests](#quality-gates-and-tests) |
| EXT-8 | README | `README.md` | — | This file |

### Non-functional requirements

| Id | Requirement | Implemented in | Verified by | Evidence |
|---|---|---|---|---|
| NFR-1 | Usability: at most three commands from a fresh clone to the dashboard; errors say what is wrong and what to do | [Quick start](#quick-start); `ui/cli_dashboard.py`; messages in `ui/cli_common.py` and `ui/wording.py` | `integration/test_cli.py::test_reading_before_any_import_says_no_data_yet`; `ui/test_pages.py::test_ui_01_pages_say_no_data_yet_and_point_to_the_data_page` | [Troubleshooting](#troubleshooting) |
| NFR-2 | Efficiency: load, clean and store within 10 seconds; build the graph within 1 second | `pipeline.py` (`IngestionResult.elapsed_seconds`, measured with `time.perf_counter`); `ui/cli_ingest.py`; `algorithms/graph.py` | `integration/test_pipeline.py::test_nfr_2_pipeline_times_load_clean_and_store_with_its_clock`; `integration/test_golden_ingest.py::test_nfr_2_load_clean_and_store_take_less_than_ten_seconds`; graph construction timed by `benchmark` | The `ingest` output and its activity-log record (under one second on the development machine); `evidence/algorithms/benchmark_graph_build.csv` |
| NFR-3 | Reliability: no user input makes the program crash | `ui/web_feedback.py` (`guarded`, `perform`); `ui/cli_common.py` (one `Error:` line, exit status 1) | `integration/test_cli.py::test_domain_error_gives_one_line_and_failure_code`, `::test_cli_03_bad_usage_prints_usage_and_fails`, `::test_settings_that_would_break_a_command_are_refused_in_one_line`, `::test_an_item_name_with_a_control_character_is_quarantined_on_import`; `ui/test_pages.py::test_ui_02_a_refused_statement_shows_why_and_changes_nothing`, `::test_every_page_opens_with_the_largest_settings_the_configuration_accepts`; `unit/test_config.py` (`test_a_timeout_that_is_not_a_finite_number_is_rejected`, `test_settings_the_dashboard_shows_in_its_boxes_have_an_upper_bound`, `test_a_date_format_that_cannot_read_a_full_date_is_rejected`, `test_a_file_that_is_not_utf8_is_refused_with_a_message_saying_so`, `test_a_path_with_a_nul_character_is_refused_when_the_file_is_read`); `unit/test_exporters.py::test_a_value_excel_cannot_store_raises_export_error_naming_the_file`; `unit/test_validation.py::test_quantity_above_the_largest_quantity_of_a_line_is_refused`; `unit/test_charts.py` (`test_ch*_shortens_*`) | Messages on every page |
| NFR-4 | Reliability: importing the same file again gives the same tables; ties are broken by a fixed rule | `BasketWriter.replace_all`; ties by name in `algorithms/heap.py` and in the named queries | `unit/test_repository.py::test_repo_02_importing_twice_gives_the_same_tables`; `integration/test_golden_ingest.py::test_second_import_changes_only_the_run_log`; `unit/test_heap.py::test_ties_prefer_the_alphabetically_earlier_name` | — |
| NFR-5 | Maintainability: functions of at most 50 lines, files of at most 400 lines, nesting of at most 4 levels | Whole package (largest module `ui/frames.py`, 398 lines) | `ruff check .` (`PLR0915`: at most 50 statements per function; `C901`: complexity at most 10); `unit/test_architecture.py::test_nfr_5_no_source_file_is_longer_than_400_lines`, `::test_nfr_5_no_function_nests_compound_statements_more_than_4_deep` | — |
| NFR-6 | Maintainability: at least 85% line coverage outside `ui/` | `pyproject.toml` (`fail_under = 85`, `ui/` omitted) | `pytest --cov` (100% at present) | CI runs |
| NFR-7 | Python 3.11 or later on macOS, Windows and Linux; paths through `pathlib` | `pyproject.toml` (`requires-python = ">=3.11"`); ruff rules `PTH` | CI on Ubuntu with Python 3.11, 3.12, 3.13 and 3.14 | CI runs |
| NFR-8 | Maintainability: the database or the interface can be replaced without changing analytics or algorithms | `BasketStore` protocol; the layers | `unit/test_architecture.py`; `test_store_01_*` | — |
| NFR-9 | Traceability of every import (as FR-3.12) | `import_runs` table | As FR-3.12 | Data page (recent imports) |
| NFR-10 | Cleaning never modifies its input; domain objects are frozen dataclasses | `DataCleaner`; `models.py` | `unit/test_cleaner.py` (`test_clean_09_*`); `unit/test_exceptions_and_models.py::test_domain_objects_are_frozen` | — |
| NFR-11 | Scalability: measured behaviour with 1, 2, 4 and 8 times as many baskets, and which operation becomes the bottleneck first | `analytics/benchmark_service.py`; `benchmark`; `ui/cli_benchmark_findings.py` (the findings, computed from the measurements) | `integration/test_benchmark_service.py::test_every_experiment_runs_at_every_scale`; `unit/test_benchmark_findings.py`; `integration/test_cli_benchmark.py::test_benchmark_summary_states_what_the_measurements_show_after_the_tables` | `evidence/algorithms/benchmark_graph_build.csv`, `benchmark_summary.md` (section "What the measurements show"); `evidence/sql/benchmark_lookups.csv`, `benchmark_pairs.csv` |
| NFR-12 | Readability: consistent naming, no magic numbers, docstrings on public interfaces | Whole package | `ruff check .` (rules `N`, `D`, `PLR2004`) | — |
| NFR-13 | Type checking: pyright in strict mode without errors | `pyproject.toml` (`strict = ["src"]`) | `pyright` | CI runs |
| NFR-14 | Continuous integration: ruff, pyright, pytest and the coverage of `algorithms/` and `ingestion/` on Python 3.11, 3.12, 3.13 and 3.14 on every push | `.github/workflows/ci.yml` | The workflow itself | GitHub Actions runs (badge at the top) |
| NFR-15 | Property-based tests of the graph and the heap | `tests/property/` (Hypothesis) | `property/test_graph_properties.py`; `property/test_heap_properties.py` | — |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Error: Cannot read configuration file config.toml: No such file or directory` | The command was run outside the project root. `cd` into it, or pass `--config path/to/config.toml` before the command, or set `BASKET_CONFIG`. The dashboard shows the same problem as "The dashboard cannot read its configuration: ..." on every page. |
| `Error: No data has been imported yet: the database data/processed/basket.db does not exist. Load the dataset first.` | Run `basket-analytics ingest`, or use **Load dataset** on the Data page. The other dashboard pages say "No data has been imported yet. Go to the Data page and load the dataset first". |
| `ingest` fails with `Error: Importing the cleaned data failed: ...` and an SQL syntax error (**Load dataset** shows the same message) | The SQLite library is older than 3.35. Check it with the command under [Requirements](#requirements) and use a Python build with a newer SQLite. |
| Port 8501 is already in use | `dashboard` moves to the next free port (8502, ...) and prints the URL it uses. With an explicit `--server.port`, Streamlit stops with "Port ... is not available"; choose another port. |
| `charts` prints "CH-7 was not drawn: ..." | There is no validation result for this database and its current data: none was saved, the saved one belongs to another database (as after a fresh clone), or the data changed since. Run `validate`, then `charts`. CH-1 to CH-6 were written and the existing CH-7 file was left as it was. |
| `Error: ... failed: database is locked. Close any other program that is using the database file, then try again.` | Another program, such as an SQLite browser or a second dashboard writing to the same file, holds a lock on `data/processed/basket.db`. Close it, or finish its transaction, and run the command again. |
| `Error: The database data/processed/basket.db was made by a newer version of the program (schema version ...; this version knows versions up to 1), so it is left unchanged. ...` | The database file was written by a later version of this program. Use it with that version, or set another `database` under `[paths]` in `config.toml` and load the dataset into it. |
| `Error: Cannot open the database data/processed/basket.db: Permission denied` | The file, or a directory above it, cannot be read with your account's permissions. Fix the permissions, or set another `database` under `[paths]` in `config.toml`. |
| `Error: Configuration file config.toml is not valid text: it must be saved as UTF-8 (...)` | The file was saved in another encoding, for example as "Unicode" (UTF-16) by Windows Notepad. Save it again as UTF-8. |
| Loading a file reports all three columns missing and says the file must be comma-separated | The file was saved with `;` or tabs between the values, as spreadsheet programs do in some locales. Save it again as comma-separated values. |
| Opening `http://localhost:8501/data` shows "Page not found" | The Data page is the start page and Streamlit serves it only at the address itself (`http://localhost:8501/`); the dashboard then shows the Data page. |
