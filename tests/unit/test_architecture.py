"""Layering and size rules, enforced by scanning the source tree (FR-1.2, NFR-5).

- Only ``ui/`` may import ``argparse`` or ``streamlit``.
- Only ``storage/`` may contain SQL: neither SQL string literals nor ``.sql`` files elsewhere.
- ``algorithms/`` imports only the standard library and, from the project, only
  ``algorithms`` itself and the standard-library-only ``exceptions`` and ``models`` modules.
- No source file is longer than 400 lines, and no function nests compound statements more
  than 4 deep (the other NFR-5 limits are ruff's ``PLR0915`` and ``C901``).
"""

import ast
import re
import sys
from collections.abc import Sequence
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
# Only ui/ uses Streamlit; the pages hold no business logic and no SQL.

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


def stray_strings(body: list[ast.stmt], docstring_allowed: bool) -> list[int]:
    """Lines of string expressions that document nothing.

    A string expression is a docstring if it is the first statement of a module, class or
    function, or directly follows an assignment (the docstring of a constant). Any other is
    left over, such as a constant's docstring moved away from it by a new constant.
    """
    found: list[int] = []
    for index, node in enumerate(body):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            first = docstring_allowed and index == 0
            after_assignment = index > 0 and isinstance(body[index - 1], ast.Assign | ast.AnnAssign)
            if isinstance(node.value.value, str) and not (first or after_assignment):
                found.append(node.lineno)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.extend(stray_strings(node.body, docstring_allowed=True))
        else:
            for inner in blocks(node):
                found.extend(stray_strings(inner, docstring_allowed=False))
    return found


@pytest.mark.parametrize("path", python_files(), ids=lambda p: str(p.relative_to(PACKAGE_DIR)))
def test_every_string_statement_documents_what_is_above_it(path: Path):
    assert stray_strings(ast.parse(path.read_text(encoding="utf-8")).body, True) == []


def test_stray_string_scan_finds_a_docstring_moved_away_from_its_constant():
    tree = ast.parse(
        '"""Module."""\nROWS = 10\nNAME = "x"\n"""Name."""\n"""Rows."""\n'
        'class C:\n    """Doc."""\n    def f(self):\n        if self:\n            "stray"\n'
    )

    assert stray_strings(tree.body, True) == [5, 10]


# --------------------------------------------------------------------------- size limits, NFR-5
# ruff enforces at most 50 statements per function (PLR0915) and a complexity of at most 10
# (C901). It has no rule for the length of a file, and its nesting rule PLR1702
# (too-many-nested-blocks) is a preview rule in the pinned ruff 0.17, which the project does
# not enable, so the other two limits are checked here.

MAX_FILE_LINES = 400
MAX_NESTING_DEPTH = 4
SOURCE_SUFFIXES = {".py", ".sql"}
NESTING_STATEMENTS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.TryStar,
    ast.Match,
)
"""The compound statements that open a nesting level (``def`` and ``class`` do not)."""


def source_files() -> list[Path]:
    """Every Python module and SQL file of the package."""
    return sorted(path for path in PACKAGE_DIR.rglob("*") if path.suffix in SOURCE_SUFFIXES)


def line_count(path: Path) -> int:
    """Physical lines of a file: blank lines, comments and docstrings included.

    This is the number of the last line an editor shows, for a file that ends with a newline.
    """
    return len(path.read_text(encoding="utf-8").splitlines())


def is_elif(statement: ast.If, orelse: list[ast.stmt]) -> bool:
    """Whether ``orelse`` is an ``elif`` of ``statement`` rather than ``else:`` with an ``if``.

    Both give an ``If`` as the only statement of ``orelse``; an ``elif`` starts in the same
    column as its ``if``, while an ``if`` inside ``else:`` is indented further.
    """
    return (
        len(orelse) == 1
        and isinstance(orelse[0], ast.If)
        and orelse[0].col_offset == statement.col_offset
    )


def blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    """The blocks one level below a compound statement.

    Every branch of a statement is one level down: the ``else`` of ``if``, ``for`` and
    ``while``; the ``except``, ``else`` and ``finally`` blocks of ``try``; each ``case`` of
    ``match``. The branches of an ``elif`` belong to the ``if`` it continues.
    """
    if isinstance(statement, ast.If) and is_elif(statement, statement.orelse):
        return [statement.body, *blocks(statement.orelse[0])]
    if isinstance(statement, ast.Try | ast.TryStar):
        handlers = [handler.body for handler in statement.handlers]
        return [statement.body, *handlers, statement.orelse, statement.finalbody]
    if isinstance(statement, ast.Match):
        return [case.body for case in statement.cases]
    if isinstance(statement, ast.If | ast.For | ast.AsyncFor | ast.While):
        return [statement.body, statement.orelse]
    if isinstance(statement, ast.With | ast.AsyncWith):
        return [statement.body]
    return []


def nesting_depth(body: Sequence[ast.stmt]) -> int:
    """The deepest nesting of compound statements in a function body.

    Counting rule: each ``if``, ``for``, ``while``, ``with``, ``try`` or ``match`` (and the
    ``async`` forms) adds one level for the statements in its blocks, counting from the
    function body, whose own statements are at level 0. A function with one ``if`` therefore
    has depth 1, a ``for`` inside it depth 2. An ``elif`` is at the level of its ``if``, and
    ``else``, ``except``, ``finally`` and ``case`` blocks at the level of the statement's
    body; a ``with`` counts once however many context managers it has. Nested functions and
    classes are measured on their own, starting again at 0. Expressions never count:
    comprehensions, conditional expressions and lambdas add no level.
    """
    deepest = 0
    for statement in body:
        if isinstance(statement, NESTING_STATEMENTS):
            inner = max(nesting_depth(block) for block in blocks(statement))
            deepest = max(deepest, 1 + inner)
    return deepest


def function_depths(tree: ast.AST) -> dict[str, int]:
    """The nesting depth of every function and method, by name and line."""
    return {
        f"{node.name} (line {node.lineno})": nesting_depth(node.body)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def test_scan_finds_every_source_file():
    files = {path.relative_to(PACKAGE_DIR).as_posix() for path in source_files()}

    assert set(python_files()) < set(source_files())
    assert {"storage/schema.sql", "ui/web_pages/data.py"} <= files


@pytest.mark.parametrize("path", source_files(), ids=lambda p: str(p.relative_to(PACKAGE_DIR)))
def test_nfr_5_no_source_file_is_longer_than_400_lines(path: Path):
    assert line_count(path) <= MAX_FILE_LINES


@pytest.mark.parametrize("path", python_files(), ids=lambda p: str(p.relative_to(PACKAGE_DIR)))
def test_nfr_5_no_function_nests_compound_statements_more_than_4_deep(path: Path):
    depths = function_depths(ast.parse(path.read_text(encoding="utf-8")))

    assert {name: depth for name, depth in depths.items() if depth > MAX_NESTING_DEPTH} == {}


def test_line_count_counts_every_physical_line(tmp_path: Path):
    path = tmp_path / "module.py"
    path.write_text('"""Doc."""\n\n# comment\nx = 1\n', encoding="utf-8")

    assert line_count(path) == 4


NESTING_EXAMPLE = """\
def walk(rows):
    for row in rows:
        if row:
            pass
        elif row is None:
            with open(row) as a, open(row) as b:
                try:
                    pass
                except OSError:
                    match a:
                        case 1:
                            pass
                finally:
                    pass
        else:
            while b:
                pass
            else:
                pass

    def inner():
        if rows:
            pass

    return [cell for row in rows for cell in row if cell] or (lambda: 1 if rows else 2)


def flat():
    return 1


async def stream(rows):
    async for row in rows:
        async with row:
            pass


def else_if(row):
    if row:
        pass
    else:
        if row is None:
            pass
"""


def test_nesting_depth_follows_the_counting_rule():
    depths = function_depths(ast.parse(NESTING_EXAMPLE))

    assert depths == {
        "walk (line 1)": 5,  # for, if/elif, with, try/except, match
        "inner (line 21)": 1,  # measured on its own
        "flat (line 28)": 0,
        "stream (line 32)": 2,
        "else_if (line 38)": 2,  # an if inside else: is one level deeper, unlike elif
    }


def test_nesting_scan_measures_the_functions_of_the_package():
    # The rule is only worth something if the scan reaches real, nested code.
    depths = [
        depth
        for path in python_files()
        for depth in function_depths(ast.parse(path.read_text(encoding="utf-8"))).values()
    ]

    assert len(depths) > 100
    assert max(depths) >= 3
