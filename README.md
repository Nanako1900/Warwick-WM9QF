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
11. [Troubleshooting](#troubleshooting)

## Overview

`basket_analytics` is a Python package that loads the supermarket basket dataset, validates and
cleans it, and stores it in a relational SQLite database. On top of the database it offers
retrieval and filtering, adding, changing and deleting records, statistics, charts, CSV and Excel
exports, two AI-ready tables for machine learning, and an item co-occurrence graph that answers
"customers who bought this also bought". A permutation null model tests whether those
associations are more than chance. Everything is available in a Streamlit dashboard, and a
command-line interface reproduces the results and evidence files without the dashboard.

**Dataset.** `Supermarket_dataset_PAI.csv` has 38,765 rows and three columns: `Member_number`,
`Date` (day-first, `DD-MM-YYYY`) and `itemDescription`. One basket is one member's purchases on
one day. Cleaning rejects no row, normalises four item names (case and surrounding spaces) and
merges 759 duplicate rows (same member, day and item) into a quantity, which gives:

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
| Python | 3.11 or later | CI tests 3.11, 3.12 and 3.13; `.python-version` selects 3.12 for uv. |
| SQLite (the library Python's `sqlite3` module uses) | 3.35 or later | The import records each run with `INSERT ... RETURNING`, which older versions reject. |
| uv (recommended) | tested with 0.11.6 | Only needed for the uv installation route. |

The SQLite version comes with the Python build, not with this project. Check it with:

```bash
python -c "import sqlite3; print(sqlite3.sqlite_version)"
```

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

followed by tables of rejected rows by reason, rows per cleaning step, the quantity
distribution, the four normalised item names, the row count of each database table and the
output files.

Step 3 prints `Starting the dashboard with config.toml. Stop it with Ctrl+C.`, then Streamlit
prints `URL: http://localhost:8501` and opens it in the browser on the Data page. The dashboard
listens on this computer only, not on the local network, because the Manage page changes the
data; it opens in the light theme whatever the system setting, and sends no usage statistics. These settings are in
`src/basket_analytics/ui/.streamlit/config.toml`, which Streamlit reads whatever the working
directory. Step 2 is optional: the Data page's **Load dataset** button does the same.

## Command-line interface

```text
basket-analytics [--config PATH] COMMAND
```

The only option is the global `--config PATH`, which goes before the command (default:
`$BASKET_CONFIG`, then `./config.toml`). The subcommands take no options of their own; their
settings come from the configuration file. Apart from `dashboard`, each prints its results as
plain-text tables and records the run in `logs/activity.log`. On failure a command prints one
line starting with `Error:` to standard error and exits with status 1; failures inside a command
are also logged with their full traceback. Paths below are the defaults from `config.toml`.

| Command | What it does | What it writes |
|---|---|---|
| `ingest` | Loads the CSV file, checks the three required columns, cleans the rows and replaces the database contents in one transaction; prints the cleaning report. | `data/processed/basket.db`, `data/processed/cleaned_basket_lines.csv`, `data/processed/rejected_rows.csv` |
| `summary` | Prints the overview figures and the most purchased items, least purchased items and most active members (`analytics.default_top_n` of each). | Nothing besides the log |
| `queries` | Runs the named queries Q01 to Q14 with example parameters, and `EXPLAIN QUERY PLAN` for retrieval by member, by date range and by item. | `evidence/sql/named_queries.md` (SQL and first rows of each query, then the plans), `evidence/sql/Q01.csv` to `Q14.csv` (all rows), `evidence/sql/query_plans.csv` |
| `charts` | Draws charts CH-1 to CH-7 as PNG files. CH-7 uses the result saved by `validate` if it matches the current data; otherwise the chart says to run `validate` first. | `evidence/charts/ch1_top_items.png`, `ch2_monthly_baskets.png`, `ch3_basket_sizes.png`, `ch4_top_members.png`, `ch5_cooccurrence_network.png`, `ch6_weekday_baskets.png`, `ch7_observed_vs_shuffled.png` |
| `validate` | Runs the permutation null model at basket level with the `[validation]` settings and prints the real data against the shuffles, the frequent-pair family and the strongest frequent pair with its verdict. About half a minute with the default 1,000 shuffles. | `evidence/algorithms/validation_basket.json` (the saved result, reused by `charts` and the dashboard), `validation_summary.csv`, `validation_summary.md`, `ch7_observed_vs_shuffled.png` |
| `benchmark` | Timing experiments with the `[benchmark]` settings: graph construction at 1, 2, 4 and 8 times the real data; the bounded heap against a full sort for 100 to 1,000,000 candidates (time and peak memory); retrieval by member, date range and item with and without indexes (with query plans); and the most common item pairs from the SQL self-join Q08 against the graph. The synthetic baskets follow the real basket-size distribution and are stored in temporary databases that are deleted afterwards. | `evidence/algorithms/benchmark_graph_build.csv`, `benchmark_top_k.csv`, `benchmark_graph_vs_sql.png`, `benchmark_heap_vs_sort.png`, `benchmark_summary.md`; `evidence/sql/benchmark_lookups.csv`, `benchmark_pairs.csv` |
| `dashboard` | Starts the Streamlit dashboard with the same configuration file; returns when it stops (Ctrl+C). | Nothing itself |

Every command except `ingest` and `dashboard` needs imported data. To regenerate all evidence
files: `ingest`, `validate`, `charts`, `queries`, `benchmark`.

## Dashboard

Start it with `uv run basket-analytics dashboard` (or `basket-analytics dashboard` in an active
pip environment). Equivalent direct form, which also accepts Streamlit options such as
`--server.port`:

```bash
uv run streamlit run src/basket_analytics/ui/streamlit_app.py -- --config config.toml
```

The navigation lists seven pages. Every page except Data and Activity log asks for the data to be
loaded first. Inputs are checked before anything runs and problems appear as messages on the
page. Loads, changes, exports, queries, validation runs and every error are recorded in the
activity log.

| Page | What it does |
|---|---|
| Data | **Load dataset** runs the same pipeline as `ingest`. Once data exist the button becomes **Refresh dataset** and asks for confirmation first, stating how much is stored, because a refresh rebuilds the database and discards changes made on the Manage page. Shows the cleaning report of a load made in the session, the size of each table and the recent imports. |
| Browse | The cleaned basket lines, `ui.page_size` (50) per page, in date, member and item order. Filters, combined with AND: member number, item name contains, date range, year and month, basket size range, item bought in at least N baskets. **Export filtered CSV** writes `exports/filtered_basket_lines.csv` and offers it for download. |
| Analytics | Overview figures; rankings of the most and least purchased items, the most active members and repeat purchases (length adjustable); baskets per month; basket sizes; charts CH-1 to CH-4 and CH-6. Exports: the statistics tables to `exports/statistics/` (one CSV each) and `exports/basket_statistics.xlsx` (one sheet each); the AI-ready tables to `exports/ai_ready/member_features.csv` (one row per member) and `exports/ai_ready/basket_transactions.csv` (one row per basket). |
| Relationships | "Bought together with" an item: choose the item, k, the ranking metric (count, confidence or lift), the minimum co-occurrence and the scope (basket: one member on one day; member: everything a member ever bought). Each related item is annotated with its verdict from the saved validation result when that result matches the current data. A button runs the validation for the chosen scope and saves it to `evidence/algorithms/validation_<scope>.json`. Below: hub items, most common pairs, most common triples; the items within 1 to 3 steps of the chosen item over links of at least a minimum co-occurrence (default `analytics.bfs_min_weight`), with the number at each step; and charts CH-5 (co-occurrence network) and CH-7 (real against shuffled data). |
| SQL | Run a named query (Q01 to Q14, parameters editable) or type one statement of your own; show its rows or its `EXPLAIN QUERY PLAN`. |
| Manage | Add, change and delete records (see below). |
| Activity log | The most recent operations from `logs/activity.log`, newest first, with their inputs and outcome. Works before any data are loaded. |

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

A refused statement shows the reason and changes nothing.

**Manage page.** One form per operation:

- *Add a line*: member number, date (`YYYY-MM-DD`), item and quantity. The member and the basket
  are created if they do not exist; adding an item the basket already holds increases its
  quantity. Items are picked from the existing list; a new item needs the **New item** box ticked
  and a second confirmation.
- *Change or delete lines of a basket*: enter a basket number (the `basket_id` column on the
  Browse page), then change a line's quantity, replace a line's item, delete a line (the
  confirmation says if the basket would become empty and be deleted too) or delete the whole
  basket (the confirmation states how many lines it holds).
- *Rename an item*: renames it in every basket, after a confirmation that states how many
  baskets change.

Changes stay until the dataset is refreshed on the Data page.

## Configuration

`config.toml` in the project root holds every setting. Another file can be used with
`--config PATH` or the `BASKET_CONFIG` environment variable. Relative paths are resolved against
the directory of the configuration file. Every key is checked when the file is read, and an error
names the offending key. `[paths]`, `[cleaning]`, `[analytics]` and `[ui]` are required;
`[validation]` and `[benchmark]` may be left out (the defaults below apply), but if present they
must contain every key.

| Section | Keys (default) | Used for |
|---|---|---|
| `[paths]` | `raw_csv` (`Supermarket_dataset_PAI.csv`), `database` (`data/processed/basket.db`), `cleaned_csv`, `rejects_csv` (`data/processed/`), `export_dir` (`exports`), `evidence_dir` (`evidence`), `log_file` (`logs/activity.log`) | Input and output locations |
| `[cleaning]` | `required_columns` (`Member_number`, `Date`, `itemDescription`), `date_format` (`%d-%m-%Y`) | Loading and cleaning the CSV file |
| `[analytics]` | `default_top_n` (10), `default_metric` (`lift`; or `count`, `confidence`), `min_pair_count` (10), `network_min_weight` (50), `bfs_min_weight` (30) | Ranking lengths, the default recommendation metric, the minimum shared baskets for recommendations, the edge threshold of the network chart CH-5 and the default minimum co-occurrence of a link in the Relationships page's breadth-first section. |
| `[validation]` | `shuffles` (1000), `seed` (20261209), `pair_threshold` (30) | Permutation null model |
| `[ui]` | `page_size` (50), `sql_row_limit` (1000), `sql_timeout_secs` (2) | Browse paging and the SQL console limits |
| `[benchmark]` | `scales` (`[1, 2, 4, 8]`), `candidate_counts` (`[100, 1000, 10000, 100000, 1000000]`), `top_k` (10), `repeats` (3), `seed` (20261209) | The `benchmark` command |

## Quality gates and tests

The same four checks run in CI on Python 3.11, 3.12 and 3.13:

```bash
uv run ruff check .                                              # lint
uv run ruff format --check .                                     # formatting
uv run pyright                                                   # type check, strict for src/
uv run pytest --cov=basket_analytics --cov-report=term-missing   # tests with coverage
```

In a pip environment, drop `uv run`. Pyright looks for the environment in `.venv`, so give the
pip environment that name as shown above. Coverage must reach 85% (`fail_under` in
`pyproject.toml`) and is measured over everything except the presentation layer `ui/`, which the
UI tests exercise separately. Warnings fail the tests.

| Test directory | Contents |
|---|---|
| `tests/unit/` | Single modules, including the layering rules in `test_architecture.py` |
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
.github/workflows/ci.yml     CI: ruff, pyright and pytest on Python 3.11-3.13
Supermarket_dataset_PAI.csv  Raw dataset (read-only input)
config.toml                  All settings
pyproject.toml               Package metadata, dependencies, ruff/pyright/pytest/coverage settings
uv.lock, requirements.txt    Locked dependency versions (for uv and for pip)
.python-version              Python version uv uses (3.12)
docs/bug_log.md              Log of defects found and how they were fixed
src/basket_analytics/
  __main__.py                python -m basket_analytics
  config.py                  Reads and validates config.toml
  models.py, exceptions.py   Immutable domain objects; exception hierarchy
  validation.py              Validation and normalisation of user input
  activity_log.py            Activity log file
  pipeline.py                Ingestion pipeline: load, clean, write outputs, store
  ingestion/                 Reading the CSV file and cleaning it
  storage/                   SQLite schema (schema.sql), connections, repository, named queries,
                             filters, restricted SQL console, SQL timings; the only place SQL appears
  algorithms/                Graph, heap, recommendations, null model, timings (standard library)
  analytics/                 Services: statistics, algorithms on stored data, saved validation
                             results, benchmark runs
  visualisation/             matplotlib charts CH-1 to CH-7 and the benchmark charts
  export/                    CSV, Excel and AI-ready exports
  ui/                        Command line (cli*.py) and dashboard (streamlit_app.py, web_pages/)
tests/                       See above
```

Created when the system runs: `data/processed/` (database and cleaned CSV files), `logs/`,
`exports/` (all three ignored by git) and `evidence/` (files written by `queries`, `charts`,
`validate` and `benchmark`).

**Database.** `storage/schema.sql` defines `members`, `items`, `baskets` (unique per member and
day), `basket_items` (basket, item, quantity of at least 1), `import_runs` and `meta`, with
primary and foreign keys, `CHECK` constraints, indexes on the basket date and on item lookups,
and two views (`v_basket_lines`, `v_basket_summary`).

**Layers.** Dependencies point downwards only:

| Layer | Packages |
|---|---|
| Presentation | `ui/` (argparse CLI, Streamlit dashboard) |
| Services | `pipeline.py`, `analytics/`, `visualisation/`, `export/` |
| Core | `algorithms/` |
| Data | `storage/`, `ingestion/` |

`config.py`, `models.py`, `exceptions.py`, `validation.py` and `activity_log.py` are shared.
`tests/unit/test_architecture.py` enforces the rules by scanning the source:

- only `ui/` imports `argparse` or `streamlit`;
- SQL appears only under `storage/`, both as string literals and as `.sql` files; nothing in
  `ui/` contains an SQL statement or imports `sqlite3`;
- `algorithms/` imports only the standard library and, from the project, only `algorithms`,
  `exceptions` and `models`, so the data structures work without a database, pandas or a user
  interface.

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
| Permutation null model | `validation.py`, `AssociationValidator`; `validation_results.py` | Shuffles the item column of the raw rows R times with a seeded `random.Random`, keeping every basket's size and every item's frequency, rebuilds the graph each time and compares the real data with the shuffles: global indicators and a z-score for every pair. |
| Family-wise thresholds | `familywise.py` | Westfall-Young max-T critical values and adjusted p-values for the per-pair z-scores, for all pairs and for frequent pairs. |
| Hypergeometric comparator | `significance.py` | Per-pair hypergeometric test with Benjamini-Hochberg selection. |
| Timing experiments | `benchmark.py` | Graph construction by scale, heap against sort; used by `benchmark`. |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Error: Cannot read configuration file config.toml: No such file or directory` | The command was run outside the project root. `cd` into it, or pass `--config path/to/config.toml` before the command, or set `BASKET_CONFIG`. The dashboard shows the same problem as "The dashboard cannot read its configuration: ..." on every page. |
| `Error: No data has been imported yet: the database data/processed/basket.db does not exist. Load the dataset first.` | Run `basket-analytics ingest`, or use **Load dataset** on the Data page. The other dashboard pages say "No data has been imported yet. Go to the Data page and load the dataset first". |
| `ingest` fails with `Error: Importing the cleaned data failed: ...` and an SQL syntax error (**Load dataset** shows the same message) | The SQLite library is older than 3.35. Check it with the command under [Requirements](#requirements) and use a Python build with a newer SQLite. |
| Port 8501 is already in use | `dashboard` moves to the next free port (8502, ...) and prints the URL it uses. With an explicit `--server.port`, Streamlit stops with "Port ... is not available"; choose another port. |
| `charts` prints "CH-7 shows no comparison" | No current validation result. Run `validate`, then `charts`. |
