"""Layering rules of docs/02 §1, enforced by scanning the source tree (FR-1.2).

- Only ``ui/`` may import ``argparse`` or ``streamlit``.
- Only ``storage/`` may contain SQL: neither SQL string literals nor ``.sql`` files elsewhere.
- ``algorithms/`` imports only the standard library and, from the project, only
  ``algorithms`` itself and the standard-library-only ``exceptions`` and ``models`` modules.
"""

import ast
import re
import sys
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parents[2] / "src" / "basket_analytics"
UI_ONLY_MODULES = {"argparse", "streamlit"}
ALGORITHM_PROJECT_IMPORTS = (
    "basket_analytics.algorithms",
    "basket_analytics.exceptions",
    "basket_analytics.models",
)
SQL_PATTERN = re.compile(
    r"\bSELECT\b[\s\S]*\bFROM\b"
    r"|\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b"
    r"|\bUPDATE\s+\w+\s+SET\b"
    r"|\bDELETE\s+FROM\b"
    r"|\b(?:CREATE|DROP)\s+(?:TEMP\s+|UNIQUE\s+)?(?:TABLE|INDEX|VIEW|TRIGGER)\b"
    r"|\bPRAGMA\s+\w+"
    r"|\bBEGIN\s+(?:IMMEDIATE|EXCLUSIVE|DEFERRED|TRANSACTION)\b"
    r"|\b(?:ANALYZE|COMMIT|ROLLBACK)\b"
)


def python_files() -> list[Path]:
    return sorted(PACKAGE_DIR.rglob("*.py"))


def layer_of(path: Path) -> str:
    return path.relative_to(PACKAGE_DIR).parts[0]


def imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module.split(".")[0])
    return modules


def imported_module_paths(path: Path) -> set[str]:
    """Full dotted names of the absolute imports of a module."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def sql_literals(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and SQL_PATTERN.search(node.value)
    ]


def test_scan_finds_the_source_tree():
    assert len(python_files()) > 10


@pytest.mark.parametrize("path", python_files(), ids=lambda p: str(p.relative_to(PACKAGE_DIR)))
def test_only_ui_imports_argparse_or_streamlit(path: Path):
    if layer_of(path) == "ui":
        return
    assert imported_modules(path).isdisjoint(UI_ONLY_MODULES)


@pytest.mark.parametrize("path", python_files(), ids=lambda p: str(p.relative_to(PACKAGE_DIR)))
def test_only_storage_contains_sql(path: Path):
    if layer_of(path) == "storage":
        return
    assert sql_literals(path) == []


@pytest.mark.parametrize("module", ["reader.py", "writer.py", "queries.py", "filters.py"])
def test_sql_detector_recognises_the_repository_sql(module: str):
    assert sql_literals(PACKAGE_DIR / "storage" / module)


def test_sql_files_live_in_storage():
    assert {layer_of(path) for path in PACKAGE_DIR.rglob("*.sql")} == {"storage"}


def algorithm_files() -> list[Path]:
    return [path for path in python_files() if layer_of(path) == "algorithms"]


def test_scan_finds_the_algorithms():
    assert len(algorithm_files()) >= 8


@pytest.mark.parametrize("path", algorithm_files(), ids=lambda p: p.name)
def test_algorithms_import_only_the_standard_library(path: Path):
    for module in imported_module_paths(path):
        if module.split(".")[0] == "basket_analytics":
            assert module.startswith(ALGORITHM_PROJECT_IMPORTS), module
        else:
            assert module.split(".")[0] in sys.stdlib_module_names, module


def test_import_scan_sees_forbidden_imports():
    # The service layer imports what algorithms/ may not: the scan must be able to see it.
    modules = imported_module_paths(PACKAGE_DIR / "analytics" / "algorithm_service.py")

    assert "basket_analytics.storage.store" in modules
    assert not all(module.startswith(ALGORITHM_PROJECT_IMPORTS) for module in modules)


# --------------------------------------------------------------------------- presentation layer
# docs/02 §1 and §5.1: only ui/ uses Streamlit; the pages hold no business logic and no SQL.

UI_DIR = PACKAGE_DIR / "ui"
STREAMLIT_SCRIPTS = sorted(
    [UI_DIR / "streamlit_app.py", *(UI_DIR / "web_pages").glob("[!_]*.py")]  # not __init__.py
)
"""Scripts Streamlit runs itself: the entry point and one script per page."""

SQL_STATEMENT_START = re.compile(
    r"^\s*(?:SELECT|WITH|INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|PRAGMA|ATTACH|DETACH"
    r"|VACUUM|BEGIN|COMMIT|ROLLBACK|EXPLAIN|ANALYZE|REINDEX)\b"
)
"""A string that starts like an SQL statement (keywords in capitals, as the project writes them)."""


def ui_files() -> list[Path]:
    return [path for path in python_files() if layer_of(path) == "ui"]


def test_scan_finds_the_dashboard_scripts():
    pages = {path.name for path in STREAMLIT_SCRIPTS}

    assert {"streamlit_app.py", "data.py", "browse.py", "manage.py", "sql.py"} <= pages
    assert set(STREAMLIT_SCRIPTS) <= set(ui_files())  # web_pages/ is part of the scan


@pytest.mark.parametrize("path", STREAMLIT_SCRIPTS, ids=lambda p: p.name)
def test_dashboard_scripts_import_streamlit_and_the_scan_sees_it(path: Path):
    # The rule "only ui/ imports streamlit" is only worth something if the scan sees imports.
    assert "streamlit" in imported_modules(path)


@pytest.mark.parametrize("path", ui_files(), ids=lambda p: str(p.relative_to(UI_DIR)))
def test_ui_has_no_sql_statements(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    strings = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]

    assert [text for text in strings if SQL_STATEMENT_START.search(text)] == []
    assert sql_literals(path) == []


@pytest.mark.parametrize("path", ui_files(), ids=lambda p: str(p.relative_to(UI_DIR)))
def test_ui_never_opens_sqlite_itself(path: Path):
    assert "sqlite3" not in imported_modules(path)


def test_ui_sql_detector_recognises_statements():
    assert SQL_STATEMENT_START.search("DROP TABLE items")
    assert SQL_STATEMENT_START.search("  ATTACH DATABASE 'x' AS rw")
    assert not SQL_STATEMENT_START.search("Explain query plan")
    assert not SQL_STATEMENT_START.search("Delete basket")


def magic_expressions(body: list[ast.stmt], docstring_allowed: bool) -> list[ast.expr]:
    """Expression statements Streamlit's "magic" would display with ``st.write``.

    Streamlit rewrites every expression statement of a script that is not a call, a docstring
    (first statement of the module or of a function), ``yield`` or ``await`` into
    ``st.write(...)``, recursing into functions, ``with``, ``if``, loops and ``try``. An
    attribute docstring after a constant is such an expression: it would appear on the page.
    """
    found: list[ast.expr] = []
    for index, node in enumerate(body):
        if isinstance(node, ast.Expr):
            value = node.value
            docstring = docstring_allowed and index == 0 and isinstance(value, ast.Constant)
            if not docstring and not isinstance(value, ast.Call | ast.Await | ast.Yield):
                found.append(value)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.extend(magic_expressions(node.body, docstring_allowed=True))
        else:
            for field in ("body", "orelse", "finalbody"):
                inner = getattr(node, field, None)
                if isinstance(inner, list) and not isinstance(node, ast.ClassDef):
                    found.extend(magic_expressions(inner, docstring_allowed=False))
    return found


@pytest.mark.parametrize("path", STREAMLIT_SCRIPTS, ids=lambda p: p.name)
def test_dashboard_scripts_show_nothing_by_accident(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))

    assert [ast.unparse(node)[:60] for node in magic_expressions(tree.body, True)] == []


def test_magic_scan_finds_an_attribute_docstring():
    tree = ast.parse(
        '"""Module."""\nLIMIT = 5\n"""Rows shown."""\n\ndef f():\n    """Doc."""\n    x\n'
    )

    assert [ast.unparse(node) for node in magic_expressions(tree.body, True)] == [
        "'Rows shown.'",
        "x",
    ]
