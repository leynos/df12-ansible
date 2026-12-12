"""Contracts for the isolation proof's owner-side observations.

``codegraph_fixture_owner`` reports the owner's half of the inotify-isolation
proof: whether the manager answers, whether the owner can still add a watch,
and how long the transient scopes took to be collected. It creates those
scopes too, which is why every function with a durable effect is named
``create_`` and the evidence query takes the watch answer as data instead of
spending a watch to read one.

The owner's watch probe is run as a child process, so one contract here is not
about this module's own logic but about what it names: the child must be a
program that answers ``probe`` with a document. That is a real regression on
record, and a unit test of the parsing alone cannot see it -- the split that
introduced it printed nothing and exited zero, which reads as success.

Run with::

    uv run pytest tests/test_codegraph_fixture_owner.py
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import types

import pytest
from conftest import REPO_ROOT

SCENARIO_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files"
)
OWNER_PATH = SCENARIO_FILES / "codegraph_fixture_owner.py"
PROBE_TIMEOUT_SECONDS = 30


def _load() -> types.ModuleType:
    """Load the owner helper with its sibling modules importable.

    Returns
    -------
    types.ModuleType
        The executed scenario module.
    """
    if str(SCENARIO_FILES) not in sys.path:
        sys.path.insert(0, str(SCENARIO_FILES))
    spec = importlib.util.spec_from_file_location(
        "codegraph_fixture_owner_under_test", OWNER_PATH
    )
    assert spec is not None and spec.loader is not None, f"cannot load {OWNER_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name="owner", scope="module")
def owner_fixture() -> types.ModuleType:
    """Return the loaded owner helper."""
    return _load()


class Recorder:
    """A process boundary that records what would have run."""

    def __init__(self, answer: subprocess.CompletedProcess[str]) -> None:
        """Answer every invocation with the same finished process."""
        self._answer = answer
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: list[str], *, as_owner: bool = False
    ) -> subprocess.CompletedProcess[str]:
        """Record one invocation and answer it."""
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(
            list(argv),
            self._answer.returncode,
            self._answer.stdout,
            self._answer.stderr,
        )


def test_the_owner_probe_names_a_module_that_answers_probe(
    owner: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child the owner probe names must be a program, not a library.

    ``codegraph_fixture_watches`` owns the inotify primitives and has no
    ``__main__``; ``codegraph_fixture_inotify`` is the dispatcher that exposes
    them as subcommands. Naming the library ran an empty script that exited
    zero, so the recorded document was ``''`` and the playbook reported
    ``owner probe printed ''`` instead of the owner's watch answer. The
    parsing path cannot catch that on its own, so this asserts the target's
    behaviour rather than this module's reading of it.
    """
    recorder = Recorder(subprocess.CompletedProcess([], 0, '{"errno": 0}', ""))
    monkeypatch.setattr(owner, "run_bounded", recorder)

    document, is_ok = owner.create_owner_watch()

    assert is_ok is True, f"a quiet document must be reported as ok; got {document!r}"
    assert recorder.calls == [["/usr/bin/python3", str(owner.INOTIFY_PATH), "probe"]], (
        "the owner's watch must be added by the module that dispatches `probe`"
    )
    answered = subprocess.run(
        [sys.executable, str(owner.INOTIFY_PATH), "probe"],
        capture_output=True,
        check=False,
        text=True,
        timeout=PROBE_TIMEOUT_SECONDS,
        shell=False,
    )
    parsed = json.loads(answered.stdout)
    assert isinstance(parsed, dict) and "errno" in parsed, (
        f"the named child must answer `probe` with a document; got {answered.stdout!r}"
    )


def test_a_child_that_prints_nothing_is_reported_rather_than_assumed(
    owner: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unanswerable probe must be an error field, not a silent zero.

    The exit status cannot carry the verdict here: the library that used to be
    named exits zero without printing, so a helper that trusted the status
    would report a failed probe as a successful one. The empty document is
    what makes it visible, and it stays the reported failure.
    """
    recorder = Recorder(subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(owner, "run_bounded", recorder)

    document, is_ok = owner.create_owner_watch()

    assert is_ok is False, "an empty answer is not an accepted watch"
    assert "printed" in str(document.get("error")), (
        f"the report must name what came back; got {document!r}"
    )


def test_the_evidence_entry_point_creates_before_it_observes(
    owner: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the evidence must not be what spends a watch or creates a scope.

    ``create_owner_evidence`` is the composing entry point and ``observe_owner``
    is a query, so a caller that only wants the observation passes the answers
    it already holds. The order is the contract: adding the watch and creating
    the scopes first is what makes the observation reachable at all.
    """
    created: dict[str, dict[str, object]] = {
        "generic": {"returncode": 0},
        "build_limits": {"unit": "buildlimits-1-g1.scope", "ActiveState": "active"},
    }
    watch: dict[str, object] = {"errno": 0}
    order: list[str] = []

    def _watch() -> tuple[dict[str, object], bool]:
        """Record the watch step and answer with the kernel's reply."""
        order.append("create_owner_watch")
        return watch, True

    def _make() -> dict[str, dict[str, object]]:
        """Record the scope step and answer with the scopes."""
        order.append("create_owner_scopes")
        return created

    def _observe(
        scopes: dict[str, dict[str, object]], answered: dict[str, object]
    ) -> dict[str, object]:
        """Record the observation step and assert what it was handed."""
        order.append("observe_owner")
        assert scopes is created, "the observation must read the scopes it was given"
        assert answered is watch, "the observation must report the watch it was given"
        return {"manager_state": "running"}

    monkeypatch.setattr(owner, "create_owner_watch", _watch)
    monkeypatch.setattr(owner, "create_owner_scopes", _make)
    monkeypatch.setattr(owner, "observe_owner", _observe)

    assert owner.create_owner_evidence() == {"manager_state": "running"}, (
        "the composing entry point must report the observation it made"
    )
    assert order == ["create_owner_watch", "create_owner_scopes", "observe_owner"], (
        "the composing entry point must add the watch and scopes before reading them"
    )


def test_the_evidence_query_cannot_add_a_watch(
    owner: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read-only observation must not reach the probe that adds a watch.

    ``observe_owner`` is documented as a query, so a run that spent one of the
    owner's watches to answer it would make a second reading of the same
    evidence cost another watch -- and would hide a mutation inside the one
    path the playbook calls read-only. The child process is the only place a
    watch is added, so it is replaced with one that fails the test if run.
    """
    recorder = Recorder(subprocess.CompletedProcess([], 0, '{"errno": 0}', ""))
    monkeypatch.setattr(owner, "run_bounded", recorder)
    monkeypatch.setattr(owner, "manager_state", lambda: ({"state": "running"}, True))
    monkeypatch.setattr(
        owner, "wait_for_collection", lambda _unit: {"collected_after_seconds": 0.1}
    )

    observed = owner.observe_owner(
        {
            "generic": {"returncode": 0},
            "build_limits": {"unit": "buildlimits-1-g1.scope", "ActiveState": "active"},
        },
        {"errno": 0},
    )

    assert observed["owner_watch"] == {"errno": 0}, (
        f"the query must report the watch it was given; got {observed!r}"
    )
    assert not recorder.calls, (
        f"the query must not run the child that adds a watch; got {recorder.calls!r}"
    )


def test_the_dispatch_table_names_its_mutations(owner: types.ModuleType) -> None:
    """Every subcommand the playbook runs directly must be reachable by name.

    The names are the interface the scenario calls, so a rename that leaves
    the mapping behind is a broken invocation the unit tests would otherwise
    not exercise. The two that add something say ``create``; the rest only
    read, which is what lets a reader tell them apart without the source.
    """
    assert set(owner.COMMANDS) == {
        "manager-state",
        "owner-watch",
        "create-scope",
        "scope-collected",
    }, f"the dispatch table and the scenario disagree: {sorted(owner.COMMANDS)}"
    assert owner.COMMANDS["owner-watch"] is owner.create_owner_watch, (
        "the owner-watch subcommand must be the function that adds the watch"
    )


def test_the_probe_target_is_a_sibling_of_the_module_that_names_it(
    owner: types.ModuleType,
) -> None:
    """The child runs from the installed directory, not the source tree.

    ``prepare.yml`` copies the fixture modules side by side, so a path resolved
    from ``__file__`` reaches the installed copy at run time. Resolving from
    the working directory instead would find the source tree in a test run and
    nothing in the container.
    """
    assert owner.INOTIFY_PATH.parent == OWNER_PATH.parent, (
        "the probe target must be resolved beside the module that names it"
    )
