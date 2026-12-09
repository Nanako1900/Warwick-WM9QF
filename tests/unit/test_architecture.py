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
