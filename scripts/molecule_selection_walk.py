"""Follow what one Molecule scenario's files name, to a fixed point.

A walk starts from the role under test and keeps scanning every file it owns
for roles, modules, filter plugins, ``module_utils`` and repository paths until
no new prefix appears. A file that cannot be read or parsed raises
:class:`~molecule_selection_index.ReadError`.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

from molecule_selection_index import (
    Index,
    files_under,
    read_text,
    role_names,
    role_prefixes,
    walk_nodes,
    yaml_documents,
)
from molecule_selection_python import python_dependencies

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = ["Walk"]

_MIN_PATH_DEPTH: typ.Final = 2
_YAML_SUFFIXES: typ.Final = frozenset({".yml", ".yaml"})
_REPO_PATH: typ.Final = re.compile(
    r"(?<![\w/.-])((?:ansible|scripts|python|tools)/[\w./@-]+)"
)


@dc.dataclass(slots=True)
class Walk:
    """Accumulate the closure of one scenario's inputs."""

    index: Index
    prefixes: set[str] = dc.field(default_factory=set)
    roles: set[str] = dc.field(default_factory=set)
    scanned: set[str] = dc.field(default_factory=set)

    def add_role(self, role_dir: str, scenario: str | None = None) -> None:
        """Add a role, scanning it and following the roles it names."""
        self.roles.add(role_dir)
        self.add_prefixes(role_prefixes(role_dir, self.index.root, scenario))

    def add_prefixes(self, prefixes: cabc.Iterable[str]) -> None:
        """Scan new prefixes until the closure stops growing."""
        pending = [p for p in prefixes if p not in self.scanned]
        while pending:
            prefix = pending.pop()
            if prefix in self.scanned:
                continue
            self.scanned.add(prefix)
            self.prefixes.add(prefix)
            for path in files_under(self.index.root, prefix):
                pending.extend(self._references(path))

    def _references(self, path: Path) -> list[str]:
        """Return new prefixes that one owned file pulls in.

        Returns
        -------
        list[str]
        """
        found: set[str] = set(python_dependencies(self.index.root, path))
        text = read_text(path)
        if path.suffix != ".md":
            for match in _REPO_PATH.findall(text):
                found |= self._named_path(match.rstrip("/."))
        if path.suffix in _YAML_SUFFIXES:
            found |= self._yaml_references(path)
        found |= self._filters(text)
        return [p for p in sorted(found) if p not in self.scanned]

    def _named_path(self, candidate: str) -> set[str]:
        """Return the prefixes a repository path named in a file implies.

        A path inside a role claims that role; a container directory such as
        ``ansible/roles`` claims nothing, since naming it says nothing about
        which role is meant.

        Returns
        -------
        set[str]
        """
        for role_dir in self.index.roles.values():
            if candidate == role_dir or candidate.startswith(f"{role_dir}/"):
                self.roles.add(role_dir)
                return role_prefixes(role_dir, self.index.root, None)
        target = self.index.root / candidate
        if candidate.count("/") >= _MIN_PATH_DEPTH and target.exists():
            return {candidate}
        return set()

    def _yaml_references(self, path: Path) -> set[str]:
        """Return roles and modules named in a YAML file.

        Returns
        -------
        set[str]
        """
        found: set[str] = set()
        for doc in yaml_documents(path):
            found |= self._named_roles(doc)
            found |= self._named_modules(doc)
        return found

    def _named_roles(self, doc: object) -> set[str]:
        """Return the prefixes of roles *doc* names that are not yet followed.

        Returns
        -------
        set[str]
        """
        found: set[str] = set()
        for name in role_names(doc):
            role_dir = self.index.roles.get(name)
            if role_dir is not None and role_dir not in self.roles:
                self.roles.add(role_dir)
                found |= role_prefixes(role_dir, self.index.root, None)
        return found

    def _named_modules(self, doc: object) -> set[str]:
        """Return the files of repository modules used as keys in *doc*.

        Returns
        -------
        set[str]
        """
        return {
            file
            for key in walk_nodes(doc)
            if isinstance(key, str)
            for file in self.index.modules.get(key, ())
        }

    def _filters(self, text: str) -> set[str]:
        """Return filter plugins used as ``| name`` in *text*.

        Returns
        -------
        set[str]

        Returns
        -------
        set[str]
        """
        used = set(re.findall(r"\|\s*(\w+)", text))
        return {path for name, path in self.index.filters.items() if name in used}
