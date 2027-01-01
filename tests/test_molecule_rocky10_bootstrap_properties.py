"""Property test for the order that the Rocky 10 bootstrap contract requires.

The other modules give the contract one handwritten playbook at a time. This
one generates whole ``prepare.yml`` files and compares the contract with a
separate, simpler statement of the rule: every host runs the bootstrap, and runs
it before anything that could use DNF.

Bounds: one to three plays, each in ``prepare.yml`` itself or in a playbook that
it imports; up to three entries in each of ``pre_tasks``, ``roles``, ``tasks``,
``post_tasks`` and ``handlers``; one bootstrap, in any of the three task lists
and in any of the forms in :data:`_FORMS`.
"""

import tempfile
import typing as typ
from pathlib import Path

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_rocky10_bootstrap_contract import bootstrap_contract_violations
from molecule_scenario_builder import BOOTSTRAP, INSTALL, PROBE, write_role_file

type Entry = dict[str, typ.Any]
type Play = dict[str, typ.Any]

_BOOTSTRAP: typ.Final[Entry] = yaml.safe_load(BOOTSTRAP)[0]
_INSTALL: typ.Final[Entry] = yaml.safe_load(INSTALL)[0]
_PROBE: typ.Final[Entry] = yaml.safe_load(PROBE)[0]
_HARMLESS_BLOCK: typ.Final[Entry] = {"block": [_PROBE]}
_INSTALL_BLOCK: typ.Final[Entry] = {"block": [_PROBE, _INSTALL]}
# A listed role counts too: what it runs is not read.
_MAY_RUN_DNF: typ.Final = (_INSTALL, _INSTALL_BLOCK, "other")
_QUIET: typ.Final = st.lists(st.sampled_from([_PROBE, _HARMLESS_BLOCK]), max_size=3)
_ANY: typ.Final = st.lists(
    st.sampled_from([_PROBE, _INSTALL, _HARMLESS_BLOCK, _INSTALL_BLOCK]), max_size=3
)
_TASK_LISTS: typ.Final = ("pre_tasks", "tasks", "post_tasks")
# Each way to write the bootstrap, and whether every host is sure to run it.
_FORMS: typ.Final[tuple[tuple[Entry, bool], ...]] = (
    (_BOOTSTRAP, True),
    ({**_BOOTSTRAP, "tags": ["always"]}, True),
    ({**_BOOTSTRAP, "when": "wanted"}, False),
    ({**_BOOTSTRAP, "run_once": True}, False),
    ({**_BOOTSTRAP, "loop": [1]}, False),
    ({**_BOOTSTRAP, "tags": "never"}, False),
    ({"block": [_BOOTSTRAP]}, False),
)


class Case(typ.NamedTuple):
    """One generated scenario and what its parts say about it."""

    plays: list[Play]
    imported: list[bool]
    play: int
    section: str
    position: int
    is_sure: bool


@st.composite
def _cases(draw: st.DrawFn) -> Case:
    """Generate the plays of a ``prepare.yml`` that holds one bootstrap.

    Returns
    -------
    Case
        The plays, and where and how the bootstrap stands in them.
    """
    # Most task lists hold no DNF, and few plays a role or a handler, so that
    # the bootstrap's own form and place decide. Otherwise an early DNF hides
    # nearly every fault.
    is_quiet = draw(st.sampled_from([True, True, False]))
    tasks = _QUIET if is_quiet else _ANY
    plays: list[Play] = []
    for _ in range(draw(st.integers(1, 3))):
        play: Play = {name: list(draw(tasks)) for name in _TASK_LISTS}
        play["hosts"] = draw(st.sampled_from(["all", "all", "all", "first"]))
        play["roles"] = ["other"] if draw(st.integers(0, 3)) == 0 else []
        play["handlers"] = [_INSTALL] if draw(st.integers(0, 3)) == 0 else []
        plays.append(play)
    home = draw(st.integers(0, len(plays) - 1))
    section = draw(st.sampled_from(_TASK_LISTS))
    position = draw(st.integers(0, len(plays[home][section])))
    form, is_sure = draw(st.sampled_from(_FORMS))
    plays[home][section].insert(position, form)
    imported = [draw(st.booleans()) for _ in plays]
    return Case(plays, imported, home, section, position, is_sure)


def _uses_dnf(entries: list[object]) -> bool:
    """Return whether any entry could run DNF.

    Returns
    -------
    bool
        True for the two installing entries and for a role.
    """
    return any(entry in _MAY_RUN_DNF for entry in entries)


def _is_safe(case: Case) -> bool:
    """State the rule for *case* without the contract's own reading of it.

    Returns
    -------
    bool
        Whether every host runs the bootstrap before any possible DNF.
    """
    home = case.plays[case.play]
    earlier_plays = [
        entry
        for play in case.plays[: case.play]
        for name in ("pre_tasks", "roles", "tasks", "post_tasks")
        for entry in play[name]
    ]
    earlier_handlers = any(
        play["handlers"] and any(play[n] for n in (*_TASK_LISTS, "roles"))
        for play in case.plays[: case.play]
    )
    order = ("pre_tasks", "roles", "tasks", "post_tasks")
    before = [
        entry for name in order[: order.index(case.section)] for entry in home[name]
    ] + home[case.section][: case.position]
    # A handler may run as soon as its play has run one task.
    home_handler = bool(before) and bool(home["handlers"])
    return (
        case.is_sure
        and home["hosts"] == "all"
        and not _uses_dnf([*earlier_plays, *before])
        and not earlier_handlers
        and not home_handler
    )


@settings(max_examples=150, deadline=None)
@given(case=_cases())
def test_only_a_sure_bootstrap_before_any_dnf_is_accepted(case: Case) -> None:
    """The contract agrees with the rule for every generated playbook."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        document: list[Play] = []
        for index, play in enumerate(case.plays):
            if case.imported[index]:
                name = f"play_{index}.yml"
                write_role_file(
                    root, f"molecule/rocky10/{name}", yaml.safe_dump([play])
                )
                document.append({"ansible.builtin.import_playbook": name})
            else:
                document.append(play)
        path = write_role_file(
            root, "molecule/rocky10/prepare.yml", yaml.safe_dump(document)
        )

        violations = bootstrap_contract_violations(path.parent)

    assert bool(violations) is not _is_safe(case), violations
