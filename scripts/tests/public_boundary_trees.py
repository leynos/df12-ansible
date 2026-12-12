"""Generated trees, and an oracle for them, for the guard's property tests.

A tree is a set of files, each placed in one of three scopes (public-bound,
private or split-pending) with chosen lines carrying chosen synthetic private
tokens. The oracle computes the findings a correct guard must report straight
from that placement; it shares no code with the scanner, so a bug in the
scanner's matching or scoping cannot hide behind the same bug in the test.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from hypothesis import strategies as st

SCOPES: typ.Final = ("pub", "priv", "pend")
LABELS: typ.Final = ("alpha", "beta")
TOKENS: typ.Final = {"alpha": "ZQX-ALPHA-{n}", "beta": "ZQX-BETA"}
# The filler word ``note`` is lower case, so it cannot contain either upper-case
# token: a line carries a label exactly when the generator planted it.


@dc.dataclass(frozen=True, slots=True)
class PlantedFile:
    """One generated file: its scope, name, and the labels planted per line."""

    path: str
    scope: str
    lines: tuple[tuple[str, ...], ...]
    is_binary: bool

    @property
    def text(self) -> str | None:
        """The file text, or ``None`` for an undecodable file."""
        if self.is_binary:
            return None
        return "".join(
            _render(labels, number) for number, labels in enumerate(self.lines)
        )


@dc.dataclass(frozen=True, slots=True)
class Exemption:
    """An allowlist entry: a path prefix (or exact file) and one class."""

    prefix: str
    is_directory: bool
    label: str

    @property
    def toml(self) -> str:
        """The entry as the allowlist file's TOML."""
        glob = f"{self.prefix}**" if self.is_directory else self.prefix
        return (
            f'[[allow]]\npath = "{glob}"\nclass = "{self.label}"\n'
            'reason = "generated"\n'
        )

    def covers(self, path: str, label: str) -> bool:
        """Test whether this entry excuses *label* in *path* (oracle logic).

        Returns
        -------
        bool
            Whether the entry's class and path both match.
        """
        if label != self.label:
            return False
        return (
            path.startswith(self.prefix) if self.is_directory else path == self.prefix
        )


@dc.dataclass(frozen=True, slots=True)
class Tree:
    """A generated tree and the exemptions that apply to it."""

    files: tuple[PlantedFile, ...]
    exemptions: tuple[Exemption, ...]

    def as_files(self) -> dict[str, str | None]:
        """Express the tree as the tracked files the guard consumes.

        Returns
        -------
        dict[str, str | None]
            Path to text, ``None`` for binary files.
        """
        return {planted.path: planted.text for planted in self.files}

    @property
    def allowlist_toml(self) -> str:
        """The generated allowlist file's text."""
        return "".join(exemption.toml for exemption in self.exemptions)


def _render(labels: tuple[str, ...], number: int) -> str:
    """Render one line carrying *labels*; *number* varies the token suffix.

    Returns
    -------
    str
        The newline-terminated line.
    """
    parts = [TOKENS[label].format(n=number) for label in labels]
    return " ".join(["note", *parts]) + "\n"


def expected_findings(tree: Tree) -> set[tuple[str, int, str]]:
    """Compute the (path, line, class) triples a correct guard must report.

    Returns
    -------
    set[tuple[str, int, str]]
        Planted, public-scope, non-binary, non-exempted findings.
    """
    return {
        (planted.path, number, label)
        for planted in tree.files
        if planted.scope == "pub" and not planted.is_binary
        for number, labels in enumerate(planted.lines, start=1)
        for label in labels
        if not any(item.covers(planted.path, label) for item in tree.exemptions)
    }


@st.composite
def planted_files(draw: st.DrawFn, index: int) -> PlantedFile:
    """Draw one file; *index* keeps every path in a tree distinct.

    Returns
    -------
    PlantedFile
        A generated file.
    """
    scope = draw(st.sampled_from(SCOPES))
    folder = draw(st.sampled_from(("a", "b/c")))
    lines = draw(
        st.lists(
            st.lists(st.sampled_from(LABELS), max_size=2, unique=True).map(
                lambda chosen: tuple(sorted(chosen))
            ),
            min_size=1,
            max_size=4,
        )
    )
    is_binary = draw(st.integers(min_value=0, max_value=9)) == 0
    return PlantedFile(
        path=f"{scope}/{folder}/f{index}.txt",
        scope=scope,
        lines=tuple(lines),
        is_binary=is_binary,
    )


@st.composite
def trees(draw: st.DrawFn) -> Tree:
    """Draw a tree of up to six files and a few exemptions over its public files.

    Returns
    -------
    Tree
        A generated tree.
    """
    count = draw(st.integers(min_value=1, max_value=6))
    files = tuple(draw(planted_files(index)) for index in range(count))
    exemptions = draw(
        st.lists(
            st.builds(
                Exemption,
                prefix=st.sampled_from(("pub/a/", "pub/b/", "pub/a/f0.txt")),
                is_directory=st.booleans(),
                label=st.sampled_from(LABELS),
            ).filter(lambda item: item.is_directory == item.prefix.endswith("/")),
            max_size=2,
        )
    )
    return Tree(files=files, exemptions=tuple(exemptions))
