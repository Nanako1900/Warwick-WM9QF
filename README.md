# Supermarket Basket Data Management and AI-Ready Analytics System

Individual coursework for WM9QF-15 Programming for Artificial Intelligence (WMG, University of Warwick).

Repository: <https://github.com/Nanako1900/Warwick-WM9QF>

## Status

Design complete; implementation has not started yet. This README will gain installation and
execution instructions as soon as there is code to run. Until then it describes what is in the
repository and what is being built.

## What the system will do

A Python application that loads the supermarket basket dataset, cleans and validates it, stores
it in a relational database, and supports retrieval, analysis, visualisation and record
management:

- load `Supermarket_dataset_PAI.csv` and validate its three columns
  (`Member_number`, `Date`, `itemDescription`);
- clean the data: date conversion, item-name standardisation, duplicate-row handling,
  basket identifiers built from member number and date;
- store the cleaned data in SQLite (`members`, `items`, `baskets`, `basket_items`) with
  primary keys, foreign keys and indexes;
- search, filter, add, update and delete basket records;
- basket analytics: item popularity, member activity, daily and monthly activity,
  basket sizes, common item pairs, repeat purchases;
- an item co-occurrence graph with a "customers who bought this also bought" algorithm;
- charts, CSV/Excel export, activity logging and input validation;
- a Streamlit dashboard, plus command-line commands for reproducing results.

The dataset has no price, revenue or store fields, so the analysis covers purchasing
behaviour only, not financial performance.

## Planned architecture

Four layers; dependencies point downwards only.

| Layer | Contents |
|---|---|
| Presentation (`ui/`) | Streamlit dashboard, command-line interface |
| Services | `IngestionPipeline`, `BasketAnalytics`, `AlgorithmService`, `VisualisationService`, `ReportExporter` |
| Core (`algorithms/`) | `CooccurrenceGraph`, `BoundedMinHeap` (standard library only) |
| Data (`ingestion/`, `storage/`) | `DataLoader`, `DataCleaner`, `DatabaseManager`, `BasketRepository`, `SqlConsole` |

The package will live in `src/basket_analytics/` with tests in `tests/`.

## Repository layout

| Path | Contents |
|---|---|
| `Supermarket_dataset_PAI.csv` | Raw dataset (38,765 rows), read-only input |
| `docs/` | Development documents: requirements, architecture, database design, algorithms, testing, delivery plan (in Chinese) |
| `Markdown/` | Markdown conversions of the coursework brief, scenario, marking rubric and a dataset profile |
| `*.docx`, `Individual Assessment Files-20261128/` | Original coursework materials as issued |

## Requirements

Python 3.11 or later. Dependencies will be declared in `pyproject.toml` and locked in `uv.lock`
once the project environment is created.

The SQLite library that Python's `sqlite3` module uses must be version 3.35 or later: each
import is recorded with `INSERT ... RETURNING`, which older versions reject. Check it with
`python -c "import sqlite3; print(sqlite3.sqlite_version)"`.
