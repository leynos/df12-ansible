"""Read the facts the Molecule dependency graph is built from.

Roles, modules, filter plugins and test files are found by scanning the
repository, so a new one is picked up without anything being listed by hand.
This module only reads and indexes; :mod:`molecule_selection_graph` decides
what depends on what.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

import yaml

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = [
    "Index",
    "ReadError",
    "files_under",
    "filter_index",
    "module_index",
    "read_text",
    "role_index",
    "role_names",
    "role_prefixes",
    "walk_nodes",
    "yaml_documents",
]

ROLE_ROOTS: typ.Final = (
    "ansible/roles/*",
    "ansible/ansible_collections/*/*/roles/*",
)
MODULE_DIRS: typ.Final = (
    "ansible/ansible_collections/*/*/plugins/modules",
    "ansible/roles/*/molecule/*/library",
)
FILTER_DIRS: typ.Final = ("ansible/ansible_collections/*/*/plugins/filter",)
_ROLE_KEYS: typ.Final = frozenset({
    "include_role",
    "import_role",
    "ansible.builtin.include_role",
    "ansible.builtin.import_role",
})


class ReadError(RuntimeError):
    """A file the graph is built from cannot be read, decoded or parsed.

    A file the graph cannot see could hide a dependency, so reading never
    substitutes an empty result: the failure names the file and the caller
    decides what to do about it.
    """


def read_text(path: Path) -> str:
    """Return the text of *path*.

    Returns
    -------
    str

    Raises
    ------
    ReadError
        Raised when the file cannot be read or is not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        message = f"cannot read {path}: {exc}"
        raise ReadError(message) from exc


def files_under(root: Path, prefix: str) -> list[Path]:
    """List the files below the repository-relative *prefix*.

    Interpreter caches are skipped: they are generated, untracked and binary.

    Returns
    -------
    list[Path]
    """
    path = root / prefix
    if path.is_file():
        return [path]
    if not path.is_dir():
        return []
    return sorted(
        p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    )


def walk_nodes(node: object) -> cabc.Iterator[object]:
    """Yield every mapping key and scalar below *node*.

    Yields
    ------
    object
    """
    match node:
        case dict():
            for key, value in node.items():
                yield key
                yield from walk_nodes(value)
        case list():
            for item in node:
                yield from walk_nodes(item)
        case _:
            yield node


def yaml_documents(path: Path) -> list[object]:
    """Parse *path* as YAML.

    Returns
    -------
    list[object]

    Raises
    ------
    ReadError
        Raised when the file cannot be read or is not valid YAML.
    """
    try:
        return [doc for doc in yaml.safe_load_all(read_text(path)) if doc is not None]
    except yaml.YAMLError as exc:
        message = f"invalid YAML in {path}: {exc}"
        raise ReadError(message) from exc


def role_names(node: object) -> set[str]:
    """Return every role named under *node*.

    Returns
    -------
    set[str]
    """
    names: set[str] = set()
    match node:
        case dict():
            for key, value in node.items():
                names |= _named_by(key, value) | role_names(value)
        case list():
            for item in node:
                names |= role_names(item)
    return {name for name in names if name and "{{" not in name}


def _named_by(key: object, value: object) -> set[str]:
    """Return the roles one mapping entry names directly.

    Returns
    -------
    set[str]
    """
    match key, value:
        case (str() as name, dict()) if name in _ROLE_KEYS:
            return {str(value.get("name", ""))}
        case ("roles" | "dependencies", list()):
            return {_entry_role(item) for item in value}
        case ("role", str()):
            return {value}
    return set()


def _entry_role(item: object) -> str:
    """Return the role a ``roles:`` or ``dependencies:`` entry names.

    Returns
    -------
    str
    """
    match item:
        case str():
            return item
        case dict():
            return str(item.get("role") or item.get("name") or "")
    return ""


@dc.dataclass(frozen=True, slots=True)
class Index:
    """Repository facts the walk needs: roles, modules and filter plugins."""

    root: Path
    roles: dict[str, str]
    modules: dict[str, tuple[str, ...]]
    filters: dict[str, str]


def role_index(root: Path) -> dict[str, str]:
    """Map short and fully qualified role names to their directories.

    Returns
    -------
    dict[str, str]
    """
    index: dict[str, str] = {}
    for pattern in ROLE_ROOTS:
        for path in sorted(root.glob(pattern)):
            if not path.is_dir():
                continue
            relative = path.relative_to(root).as_posix()
            parts = path.relative_to(root).parts
            if parts[:2] == ("ansible", "ansible_collections"):
                index[f"{parts[2]}.{parts[3]}.{path.name}"] = relative
            else:
                index[path.name] = relative
    return index


def _python_files(root: Path, patterns: cabc.Iterable[str]) -> list[Path]:
    """List the Python files directly inside every directory matching *patterns*.

    Returns
    -------
    list[Path]
    """
    return [
        path
        for pattern in patterns
        for directory in sorted(root.glob(pattern))
        for path in sorted(directory.glob("*.py"))
    ]


def module_index(root: Path) -> dict[str, tuple[str, ...]]:
    """Map short and fully qualified module names to every file defining them.

    A short name can be defined in more than one collection, so each name maps
    to all of its definitions.

    Returns
    -------
    dict[str, tuple[str, ...]]
    """
    index: dict[str, list[str]] = {}
    for path in _python_files(root, MODULE_DIRS):
        relative = path.relative_to(root).as_posix()
        parts = path.relative_to(root).parts
        names = [path.stem]
        if parts[:2] == ("ansible", "ansible_collections"):
            names.append(f"{parts[2]}.{parts[3]}.{path.stem}")
        for name in names:
            index.setdefault(name, []).append(relative)
    return {name: tuple(files) for name, files in index.items()}


def filter_index(root: Path) -> dict[str, str]:
    """Map each filter name a plugin defines to the plugin file.

    Returns
    -------
    dict[str, str]
    """
    index: dict[str, str] = {}
    for path in _python_files(root, FILTER_DIRS):
        relative = path.relative_to(root).as_posix()
        for name in re.findall(r"[\"'](\w+)[\"']\s*:", read_text(path)):
            index.setdefault(name, relative)
    return index


def role_prefixes(role_dir: str, root: Path, scenario: str | None) -> set[str]:
    """Return the prefixes a role contributes, optionally for one scenario.

    A role reached as a dependency contributes everything outside its
    ``molecule`` directory. The role under test also contributes its own
    scenario directory and any file sitting loose in ``molecule``.

    Returns
    -------
    set[str]
    """
    base = root / role_dir
    if not base.is_dir():
        return set()
    prefixes = {
        child.relative_to(root).as_posix()
        for child in sorted(base.iterdir())
        if child.name != "molecule"
    }
    if scenario is not None:
        prefixes |= _scenario_prefixes(role_dir, root, scenario)
    return prefixes


def _scenario_prefixes(role_dir: str, root: Path, scenario: str) -> set[str]:
    """Return the selected scenario directory and the loose Molecule files.

    Returns
    -------
    set[str]
    """
    molecule = root / role_dir / "molecule"
    loose = (
        {c.relative_to(root).as_posix() for c in molecule.iterdir() if not c.is_dir()}
        if molecule.is_dir()
        else set()
    )
    return {f"{role_dir}/molecule/{scenario}"} | loose
