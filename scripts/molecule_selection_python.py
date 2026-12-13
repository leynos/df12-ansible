"""Read the Python the Molecule dependency graph follows.

Three things come out of Python files: the ``module_utils`` a module imports,
the local helpers a recipe's tests import, and the files pytest loads
implicitly. Every file is parsed, and one that cannot be read or parsed is a
:class:`~molecule_selection_index.ReadError` rather than a silent gap.
"""

from __future__ import annotations

import ast
import re
import typing as typ

from molecule_selection_index import ReadError, read_text

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = ["pytest_context", "python_dependencies", "test_prefixes"]

MODULE_UTILS: typ.Final = "ansible/ansible_collections/{ns}/{coll}/plugins/module_utils"
_COLLECTION_IMPORT: typ.Final = re.compile(
    r"ansible_collections\.(\w+)\.(\w+)\.plugins\.module_utils((?:\.\w+)*)"
)


def python_dependencies(root: Path, path: Path) -> set[str]:
    """Return the ``module_utils`` files and packages a Python file imports.

    The full dotted path after ``module_utils`` is resolved, so an import of a
    module inside a package reaches the package directory that holds it.

    Returns
    -------
    set[str]
    """
    if path.suffix != ".py":
        return set()
    found: set[str] = set()
    for ns, coll, tail in _COLLECTION_IMPORT.findall(read_text(path)):
        base = MODULE_UTILS.format(ns=ns, coll=coll)
        found |= _module_utils_target(root, base, tail.strip(".").split("."))
    return found


def _module_utils_target(root: Path, base: str, parts: list[str]) -> set[str]:
    """Return what the dotted *parts* name under *base*.

    Every step that is a module file or a package ``__init__`` counts, and the
    last step also counts as a package directory, so an import that names a
    package reaches the modules inside it.

    Returns
    -------
    set[str]
    """
    names = [part for part in parts if part]
    found: set[str] = set()
    for depth in range(1, len(names) + 1):
        found |= _module_files(root, "/".join([base, *names[:depth]]))
    last = "/".join([base, *names])
    return found | ({last} if (root / last).is_dir() else set())


def _module_files(root: Path, relative: str) -> set[str]:
    """Return the module file and package ``__init__`` that *relative* names.

    Returns
    -------
    set[str]
    """
    candidates = (f"{relative}.py", f"{relative}/__init__.py")
    return {c for c in candidates if (root / c).is_file()}


def _imported_names(path: Path) -> set[str]:
    """Return the top-level module names *path* imports.

    Returns
    -------
    set[str]

    Raises
    ------
    ReadError
        Raised when the file cannot be parsed as Python.
    """
    try:
        tree = ast.parse(read_text(path))
    except SyntaxError as exc:
        message = f"invalid Python in {path}: {exc}"
        raise ReadError(message) from exc
    names = set().union(*(_modules_imported_by(node) for node in ast.walk(tree)))
    names.discard("")
    return names


def _modules_imported_by(node: ast.AST) -> set[str]:
    """Return the top-level module names one syntax node imports.

    Returns
    -------
    set[str]
    """
    match node:
        case ast.Import():
            return {alias.name.split(".")[0] for alias in node.names}
        case ast.ImportFrom(level=0):
            return {(node.module or "").split(".")[0]}
    return set()


def _local_imports(directory: Path, path: Path) -> set[Path]:
    """Return sibling Python files that *path* imports by bare module name.

    Returns
    -------
    set[Path]
    """
    names = _imported_names(path)
    candidates = {directory / f"{name}.py" for name in names} | {
        directory / name / "__init__.py" for name in names
    }
    return {c for c in candidates if c.is_file()}


def pytest_context(root: Path) -> set[str]:
    """Return the files pytest loads implicitly when a recipe runs a test.

    Returns
    -------
    set[str]
    """
    implicit = ["pyproject.toml", "pytest.ini", "tests/conftest.py"]
    found = {name for name in implicit if (root / name).is_file()}
    return found | test_prefixes(root, [n for n in found if n.endswith("conftest.py")])


def test_prefixes(root: Path, tests: cabc.Iterable[str]) -> set[str]:
    """Return the recipe tests and the local helpers they import.

    Returns
    -------
    set[str]
    """
    pending = [root / test for test in tests]
    seen: set[Path] = set()
    while pending:
        path = pending.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        pending.extend(_helpers_of(path, seen))
    return {p.relative_to(root).as_posix() for p in seen}


def _helpers_of(path: Path, seen: set[Path]) -> list[Path]:
    """Return the helpers *path* imports; a helper package is seen whole.

    Returns
    -------
    list[Path]
    """
    helpers = sorted(_local_imports(path.parent, path))
    packages = [h.parent for h in helpers if h.name == "__init__.py"]
    seen.update(packages)
    return helpers + [f for pkg in packages for f in sorted(pkg.rglob("*.py"))]
