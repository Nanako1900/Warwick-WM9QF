"""Helpers for the dashboard tests: the app script, its pages, a configuration and AppTest."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

import basket_analytics.ui

APP_SCRIPT = Path(basket_analytics.ui.__file__).resolve().parent / "streamlit_app.py"
APP_TIMEOUT_SECS = 30.0
"""Generous, so a slow CI machine does not fail a page that draws several charts."""

PAGE_SCRIPTS = (
    "web_pages/data.py",
    "web_pages/browse.py",
    "web_pages/analytics.py",
    "web_pages/relationships.py",
    "web_pages/sql.py",
    "web_pages/manage.py",
    "web_pages/activity_log.py",
)

CONFIG_TEMPLATE = """\
[paths]
raw_csv      = "{raw_csv}"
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
min_pair_count     = 1
network_min_weight = 1
bfs_min_weight     = 1

[validation]
shuffles       = 5
seed           = 3
pair_threshold = 2

[ui]
page_size         = {page_size}
sql_row_limit     = 3
sql_timeout_secs  = 2
"""


def write_config(directory: Path, raw_csv: Path, page_size: int = 50) -> Path:
    path = directory / "config.toml"
    text = CONFIG_TEMPLATE.format(raw_csv=raw_csv.as_posix(), page_size=page_size)
    path.write_text(text, encoding="utf-8")
    return path


def run_page(page: str) -> AppTest:
    """Run the dashboard and switch to ``page`` (a path under ``ui/``), as a user would."""
    app = AppTest.from_file(APP_SCRIPT, default_timeout=APP_TIMEOUT_SECS).run()
    return app.switch_page(page).run()
