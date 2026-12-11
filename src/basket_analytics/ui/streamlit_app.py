"""Entry point of the Streamlit dashboard (FR-6.1 to FR-6.9).

Start it from the project directory::

    uv run streamlit run src/basket_analytics/ui/streamlit_app.py

To use another configuration file, add ``-- --config path/to/config.toml``; without it the
file named by ``BASKET_CONFIG`` is used, and then ``config.toml`` in the working directory.

Each page is one script in ``ui/web_pages/``. The pages only read inputs, check them, call a
service and show the result; the shared helpers are in ``ui/web_services.py``
and ``ui/web_feedback.py``.

The directory must not be called ``pages``: Streamlit treats a ``pages/`` directory next to
the entry script as an old-style multipage app, and until some session has called
``st.navigation`` it runs a page opened by its URL directly, without this script, so the page
has no configuration and the navigation lists file names (docs/bug_log.md, 2026-12-09).
"""

import sys
from dataclasses import dataclass

import streamlit as st

from basket_analytics.ui.web_services import load_dashboard_config

APP_TITLE = "Basket analytics"


@dataclass(frozen=True)
class PageEntry:
    """One page of the navigation: its script, title, icon, URL path and tooltip."""

    script: str
    title: str
    icon: str
    url_path: str
    help: str


# Every page in navigation order; the first is the default page. Streamlit serves the default
# page at the root URL only: its url_path is reserved but not served, so /data shows "Page not
# found" and then the Data page. There is no supported way to serve it at both addresses.
PAGES = (
    PageEntry(
        "web_pages/data.py",
        "Data",
        ":material/database:",
        "data",
        "Load or refresh the dataset; see the cleaning report, recent imports and table sizes.",
    ),
    PageEntry(
        "web_pages/browse.py",
        "Browse",
        ":material/table_view:",
        "browse",
        "View the cleaned basket lines, filter them six ways and export the result as CSV.",
    ),
    PageEntry(
        "web_pages/analytics.py",
        "Analytics",
        ":material/insights:",
        "analytics",
        "Overview figures, rankings, trends, distributions and charts; CSV, Excel and "
        "AI-ready exports.",
    ),
    PageEntry(
        "web_pages/relationships.py",
        "Relationships",
        ":material/hub:",
        "relationships",
        "Items bought together, with each pair checked against shuffled data; hub items, "
        "pairs, triples and the network chart.",
    ),
    PageEntry(
        "web_pages/sql.py",
        "SQL",
        ":material/terminal:",
        "sql",
        "Run a named query or your own read-only SELECT statement and see its query plan.",
    ),
    PageEntry(
        "web_pages/manage.py",
        "Manage",
        ":material/edit_note:",
        "manage",
        "Add, change and delete basket lines and baskets, and rename items.",
    ),
    PageEntry(
        "web_pages/activity_log.py",
        "Activity log",
        ":material/history:",
        "activity-log",
        "The most recent operations and how they ended.",
    ),
)


def main() -> None:
    """Read the configuration and run the page the user chose."""
    st.set_page_config(page_title=APP_TITLE, page_icon=":material/shopping_basket:", layout="wide")
    load_dashboard_config(sys.argv[1:])  # on failure every page says why and stops
    pages = [
        st.Page(
            entry.script,
            title=entry.title,
            icon=entry.icon,
            url_path=entry.url_path,
            default=index == 0,
            help=entry.help,
        )
        for index, entry in enumerate(PAGES)
    ]
    st.navigation(pages).run()


main()
