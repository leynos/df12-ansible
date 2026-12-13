"""Decide which Molecule scenarios a set of changed paths can affect.

Every path lands in exactly one of three outcomes, tried in this order:

1. *Shared infrastructure* runs everything: the harness, the scheduler, the
   Makefile, the workflow itself, tool pins and collection metadata. A change
   there can alter any scenario.
2. *Claimed* paths run the scenarios whose dependency graph includes them.
3. *Ignored* paths affect no scenario: documentation, the pytest suites that
   run in another job, and workflows other than the Molecule one.

A path none of these recognise runs everything. The graph is derived from the
repository, so a gap in it must cost minutes, never coverage.
"""

from __future__ import annotations

import dataclasses as dc
import fnmatch
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from molecule_selection_graph import Graph

__all__ = ["Selection", "classify_path", "select"]

# Prefixes (directories end in ``/``) and exact files whose change can alter
# any scenario.
RUN_ALL: typ.Final = (
    "Makefile",
    ".github/workflows/molecule.yml",
    ".github/actions/",
    "scripts/",
    "tools/",
    "ansible/ansible.cfg",
    "ansible/requirements.yml",
    ".python-version",
    ".tool-versions",
)
# Shared-infrastructure prefixes that are nonetheless tests of the scripts.
RUN_ALL_EXEMPT: typ.Final = ("scripts/tests/",)
# Patterns for paths that no scenario can run: they are checked only after the
# graph, so a scenario that reads one of them still claims it.
IGNORED: typ.Final = (
    "docs/*",
    "*.md",
    "tests/*",
    "scripts/tests/*",
    ".github/*",
    "ansible/ansible_collections/*/*/tests/*",
    "ansible/ansible_collections/*/*/README.md",
    "ansible/ansible_collections/*/*/examples/*",
    "ansible/ansible_collections/*/*/LICENSE",
    "LICENSE*",
    ".gitignore",
    "typos*.toml",
    "python/*",
    "ansible/site.yml",
    "ansible/weave.yml",
    "ansible/inventory.ini",
    "ansible/group_vars/*",
    "ansible/host_vars/*",
    "pyproject.toml",
    "uv.lock",
    "pytest.ini",
    ".coderabbit.yaml",
    ".markdownlint*",
)


@dc.dataclass(frozen=True, slots=True)
class Selection:
    """The scenarios to run and why.

    Parameters
    ----------
    targets
        Scenario targets, in Makefile order. All of them when *run_all*.
    run_all
        Whether the whole suite was chosen rather than a subset.
    reason
        One line for the job summary.
    """

    targets: tuple[str, ...]
    run_all: bool
    reason: str


@dc.dataclass(frozen=True, slots=True)
class _Verdict:
    """What one path means for the run."""

    kind: typ.Literal["all", "scenarios", "ignored"]
    targets: frozenset[str] = frozenset()
    why: str = ""


def _matches(path: str, prefix: str) -> bool:
    """Report whether *path* is *prefix* or lies below the directory *prefix*.

    Returns
    -------
    bool
    """
    return path == prefix if not prefix.endswith("/") else path.startswith(prefix)


def _is_shared_infrastructure(path: str) -> bool:
    """Report whether *path* is shared infrastructure that is not a script test.

    Returns
    -------
    bool
    """
    return any(_matches(path, p) for p in RUN_ALL) and not any(
        _matches(path, p) for p in RUN_ALL_EXEMPT
    )


def classify_path(path: str, graph: Graph) -> _Verdict:
    """Classify one changed repository path.

    Parameters
    ----------
    path
        Repository-relative POSIX path.
    graph
        The dependency graph.

    Returns
    -------
    _Verdict
    """
    if _is_shared_infrastructure(path):
        return _Verdict("all", why=f"{path} is shared Molecule infrastructure")
    claimed = graph.claimed_by(path)
    if claimed:
        return _Verdict("scenarios", targets=claimed)
    if _is_ignored(path):
        return _Verdict("ignored")
    if _is_unclaimed_in_reached_role(path, graph):
        return _Verdict("all", why=f"{path} is in a role under test but unclaimed")
    if _is_unreached(path, graph):
        return _Verdict("ignored")
    return _Verdict("all", why=f"{path} is not recognised, so everything runs")


def _is_ignored(path: str) -> bool:
    """Report whether *path* matches a pattern no scenario can run.

    Returns
    -------
    bool
    """
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in IGNORED)


def _role_of(path: str, graph: Graph) -> str | None:
    """Return the known role directory that contains *path*, if any.

    Returns
    -------
    str | None
    """
    return next((r for r in graph.known_roles if path.startswith(f"{r}/")), None)


def _is_unclaimed_in_reached_role(path: str, graph: Graph) -> bool:
    """Report whether *path* lies in a role a scenario reaches yet nothing claims it.

    A deleted file leaves no prefix in the head graph, so deleting the last
    file of a role directory would otherwise look like a change to nothing.
    Other scenarios' ``molecule`` directories stay out of this rule.

    Returns
    -------
    bool
    """
    role = _role_of(path, graph)
    if role is None or role not in graph.reached_roles():
        return False
    return not path.startswith(f"{role}/molecule/")


def _is_unreached(path: str, graph: Graph) -> bool:
    """Report whether *path* is a known role or plugin that no scenario reaches.

    Returns
    -------
    bool
    """
    return path in graph.known_plugins or _role_of(path, graph) is not None


def select(
    paths: cabc.Iterable[str],
    graph: Graph,
    *,
    makefile_affects_molecule: bool = True,
) -> Selection:
    """Choose the scenarios a change set can affect.

    Parameters
    ----------
    paths
        Every path the pull request changes against its merge base, deleted
        paths included.
    graph
        The dependency graph.
    makefile_affects_molecule
        Whether a changed ``Makefile`` changes what the gate runs. The caller
        proves it does not by comparing the dry-run commands of the gate; the
        default treats any ``Makefile`` change as shared infrastructure.

    Returns
    -------
    Selection
    """
    everything = tuple(s.target for s in graph.scenarios)
    changed = list(paths)
    verdicts = [
        classify_path(path, graph)
        for path in changed
        if path != "Makefile" or makefile_affects_molecule
    ]
    blocker = next((v for v in verdicts if v.kind == "all"), None)
    if blocker is not None:
        return Selection(everything, run_all=True, reason=blocker.why)
    chosen = frozenset().union(*(v.targets for v in verdicts))
    return _subset(everything, chosen, has_changes=bool(changed))


def _subset(
    everything: tuple[str, ...], chosen: frozenset[str], *, has_changes: bool
) -> Selection:
    """Return the selection of *chosen* targets in Makefile order.

    Returns
    -------
    Selection
    """
    if not chosen:
        noun = "only documentation and tests" if has_changes else "no changed paths"
        return Selection((), run_all=False, reason=f"no scenarios selected: {noun}")
    targets = tuple(t for t in everything if t in chosen)
    return Selection(
        targets, run_all=False, reason=f"{len(targets)} of {len(everything)} scenarios"
    )
