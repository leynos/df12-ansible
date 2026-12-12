"""Fixtures shared by the toolchain reporter's test modules.

The lock-freshness checks and the environment probe are tested separately, but
both need the same thing: a toolchain project small enough to reason about and
editable enough to be made wrong in one specific way. Building it here keeps
the two suites from growing two subtly different notions of what a project is.

The fixture is deliberately literal TOML rather than a structure rendered at
test time. The check under test parses real files with :mod:`tomllib`, and its
whole job is to judge what a human actually committed, so the tests read the
same kind of artefact the gate does.

The lock names one distribution (``PyYAML``) that no requirement pulls in and
that the tests never install. It is there for the corroboration tests: a lock
carries versions for other interpreters and other extras, so an entry that is
not installed is the ordinary case and must not be reported as a disagreement.
"""

from __future__ import annotations

import importlib.metadata as importlib_metadata
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "AGREEING_REQUIREMENTS",
    "LOCK_FIXTURE",
    "RequirementSets",
    "write_project",
    "write_project_for_this_interpreter",
]

LOCK_FIXTURE: typ.Final = """\
version = 1
revision = 3
requires-python = ">=3.12"

[[package]]
name = "example-toolchain"
version = "0.0.0"
source = { virtual = "." }
dependencies = [
    { name = "ansible-core" },
]

[package.metadata]
requires-dist = [
    { name = "ansible-core", specifier = "==2.20.5" },
]

[[package]]
name = "ansible-core"
version = "2.20.5"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "PyYAML"
version = "6.0.3"
source = { registry = "https://pypi.org/simple" }
"""


class RequirementSets(typ.NamedTuple):
    """The two requirement listings a fixture project is written from.

    The lock and the manifest are deliberately editable separately, because
    every drift the check detects is one of them moving without the other.
    """

    dependencies: str = '    "ansible-core==2.20.5",\n'
    requires_dist: str = '    { name = "ansible-core", specifier = "==2.20.5" },\n'


# The agreeing pair most tests want. Binding it once keeps the default out of
# the signature, where a call would be re-evaluated on every import.
AGREEING_REQUIREMENTS: typ.Final = RequirementSets()


def write_project(
    directory: Path,
    *,
    requirements: RequirementSets = AGREEING_REQUIREMENTS,
    optional: str = "",
    version: str = "0.0.0",
) -> Path:
    """Write a minimal manifest and lock pair, with the given requirement sets.

    Parameters
    ----------
    directory
        Directory to create the project in.
    requirements
        The literal bodies of the manifest's ``dependencies`` array and the
        lock's root ``requires-dist`` array.
    optional
        Extra manifest text, for example an ``optional-dependencies`` table.
    version
        The version to record for the project's own package.

    Returns
    -------
    Path
        The directory the project was written to.
    """
    dependencies = requirements.dependencies
    requires_dist = requirements.requires_dist
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyproject.toml").write_text(
        "[project]\n"
        'name = "example-toolchain"\n'
        f'version = "{version}"\n'
        'requires-python = ">=3.12"\n'
        "dependencies = [\n"
        f"{dependencies}"
        "]\n"
        f"{optional}\n"
        "[tool.uv]\n"
        "package = false\n",
        encoding="utf-8",
    )
    (directory / "uv.lock").write_text(
        LOCK_FIXTURE.replace(
            '    { name = "ansible-core", specifier = "==2.20.5" },\n', requires_dist
        ).replace('version = "0.0.0"\n', f'version = "{version}"\n', 1),
        encoding="utf-8",
    )
    return directory


def write_project_for_this_interpreter(directory: Path) -> Path:
    """Write a project whose lock names exactly what the running interpreter has.

    Built from the installing metadata rather than from a literal fixture, so a
    corroboration under test is compared against the environment the probe
    actually ran in rather than against a reading the test also supplied. The
    names are written verbatim — not normalized — because that is what makes
    normalization observable: a lock naming ``PyYAML`` must corroborate an
    installed ``pyyaml``, and one that did not would report every such package
    as absent.

    Parameters
    ----------
    directory
        Directory to create the project in.

    Returns
    -------
    Path
        The directory the project was written to.
    """
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyproject.toml").write_text(
        '[project]\nname = "probe-test"\nversion = "0.0.0"\n', encoding="utf-8"
    )
    entries = "\n".join(
        f"[[package]]\n"
        f'name = "{distribution.metadata["Name"]}"\n'
        f'version = "{distribution.version}"\n'
        for distribution in importlib_metadata.distributions()
        if distribution.metadata["Name"]
    )
    (directory / "uv.lock").write_text(entries, encoding="utf-8")
    return directory
