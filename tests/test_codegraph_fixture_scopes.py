"""Unit tests for the inotify proof's owner-manager scope helpers.

``codegraph_fixture_scopes`` creates the one transient scope the isolation proof
uses as evidence, and waits for the owner's manager to collect it. Both the
process boundary and the clock are parameters, so these tests drive the helpers
with a scripted runner and a clock they advance themselves: no user manager, no
``systemd-run`` and no real waiting.

The helpers are fixture scripts, not an importable package, so the module is
loaded by path from the scenario's ``files`` directory after its siblings are
made importable.

Run with::

    uv run pytest tests/test_codegraph_fixture_scopes.py
"""

from __future__ import annotations

import collections.abc as cabc
import importlib.util
import subprocess
import sys
import types
import typing as typ

import pytest
from conftest import REPO_ROOT

SCENARIO_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files"
)
SCOPE_PATH = SCENARIO_FILES / "codegraph_fixture_scopes.py"
UNIT = "buildlimits-42-g1.scope"


def _load() -> types.ModuleType:
    """Load the scope helper with its sibling modules importable.

    Returns
    -------
    types.ModuleType
        The executed scenario module.
    """
    if str(SCENARIO_FILES) not in sys.path:
        sys.path.insert(0, str(SCENARIO_FILES))
    spec = importlib.util.spec_from_file_location(
        "codegraph_fixture_scopes_under_test", SCOPE_PATH
    )
    assert spec is not None and spec.loader is not None, f"cannot load {SCOPE_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name="scopes", scope="module")
def scopes_fixture() -> types.ModuleType:
    """Return the loaded scope helper."""
    return _load()


def _completed(
    argv: list[str], status: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """Return a finished process the way the real runner would."""
    return subprocess.CompletedProcess(argv, status, stdout, stderr)


class Recorder:
    """A process boundary that answers each invocation from a table."""

    def __init__(
        self,
        answers: cabc.Iterable[tuple[int, str, str]] = (),
        *,
        raises: OSError | None = None,
    ) -> None:
        """Queue one answer per call, optionally raising instead."""
        self._answers = list(answers)
        self._raises = raises
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer one invocation, recording it for later assertions."""
        self.calls.append(list(argv))
        if self._raises is not None:
            raise self._raises
        # Repeat the final answer, so a table states the steady state rather
        # than counting the polls a bounded loop happens to make.
        index = min(len(self.calls), len(self._answers)) - 1
        status, stdout, stderr = self._answers[index]
        return _completed(list(argv), status, stdout, stderr)


class Clock:
    """A monotonic clock that advances by a fixed step on every read.

    It carries the sleeper as well, because the wait under test takes one clock
    collaborator: reading time from a scripted object while sleeping for real
    would make the bounded loop's budget depend on wall time.
    """

    def __init__(self, step: float = 1.0) -> None:
        """Start at zero and advance by *step* per read."""
        self._now = 0.0
        self._step = step

    def now(self) -> float:
        """Return the current time and advance past the next interval."""
        current = self._now
        self._now += self._step
        return current

    def sleep(self, _seconds: float) -> None:
        """Spend no time at all, so the bound is decided by the scripted clock.

        The requested interval is not recorded: every poll asks for the same
        fixed step, so a list of them would restate the loop's arithmetic
        without adding evidence about it.
        """


def test_a_created_scope_reports_the_properties_its_payload_read(
    scopes: types.ModuleType,
) -> None:
    """The scope's own ``systemctl show`` output is the evidence, not its name.

    The unit's name only says which scope was asked for. What the proof asserts
    -- the slice, the active state and the control group -- comes from the
    query the scope's payload ran, so a successful creation must parse it.
    """
    document = f"ActiveState=active\nSlice={scopes.BUILD_LIMITS_SLICE}\n"
    recorder = Recorder([(0, document, "")])

    reported = scopes.create_manager_scope(42, 1, runner=recorder)

    assert reported == {
        "unit": UNIT,
        "ActiveState": "active",
        "Slice": scopes.BUILD_LIMITS_SLICE,
    }, reported
    assert len(recorder.calls) == 1, "one creation, no extra query"
    assert recorder.calls[0][0] == "systemd-run", recorder.calls


def test_a_refused_creation_reports_the_status_and_the_manager_diagnostic(
    scopes: types.ModuleType,
) -> None:
    """A scope the manager refused must not read as one that simply was not read.

    Leaving ``ActiveState`` absent would make the playbook's assertion fail with
    no reason; the return code and the manager's own complaint are what an
    operator needs to see why the manager refused.
    """
    recorder = Recorder([(1, "", "Failed to start transient scope")])

    reported = scopes.create_manager_scope(42, 1, runner=recorder)

    assert reported == {
        "unit": UNIT,
        "returncode": 1,
        "stderr": "Failed to start transient scope",
    }, reported


def test_a_creation_that_cannot_start_is_reported_not_raised(
    scopes: types.ModuleType,
) -> None:
    """A missing ``systemd-run`` is a field the playbook can name.

    Raising out of the helper would end the run before the evidence was printed,
    leaving an operator with a traceback instead of the proof's own document.
    """
    recorder = Recorder(raises=FileNotFoundError(2, "No such file or directory"))

    reported = scopes.create_manager_scope(42, 1, runner=recorder)

    assert str(reported.get("error", "")).startswith("scope creation failed:"), reported
    assert reported["unit"] == UNIT, reported


# Spans two clock reads of the scripted one-second step, so the "still listed"
# cases are decided by their answer tables rather than by real elapsed time.
TIMEOUT_SECONDS = 2.5


class VerdictCase(typ.NamedTuple):
    """One listing's exit status and output, and the verdict it must carry."""

    status: int
    stdout: str
    stderr: str
    expected: tuple[bool, str | None]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            VerdictCase(0, "other.service loaded active\n", "", (True, None)),
            id="gone",
        ),
        pytest.param(
            VerdictCase(0, f"{UNIT} loaded active\n", "", (False, None)),
            id="still-listed",
        ),
        pytest.param(
            VerdictCase(0, "", "", (True, None)),
            id="empty-listing",
        ),
        pytest.param(
            VerdictCase(
                1,
                "",
                "Failed to connect to bus",
                (False, "scope query failed: status 1: Failed to connect to bus"),
            ),
            id="unreadable",
        ),
    ],
)
def test_a_listing_is_classified_by_whether_it_names_the_unit(
    scopes: types.ModuleType,
    case: VerdictCase,
) -> None:
    """A listing answers two questions, and the wait asks both in one place.

    The classification is the whole decision the bounded loop makes: an
    unreadable listing keeps its diagnostic and says nothing about the unit, an
    empty or unit-free listing proves collection, and a listing that still names
    the unit is a reading that clears an earlier failure. Asserting it directly
    keeps the loop's behaviour and the helper's contract from drifting apart.

    Parameters
    ----------
    scopes : types.ModuleType
        The loaded scope helper.
    case : VerdictCase
        The listing's status and streams, and the verdict it must produce.
    """
    listing = _completed(scopes.UNIT_LISTING, case.status, case.stdout, case.stderr)

    assert scopes.listing_verdict(listing, UNIT) == case.expected, (
        f"listing {case!r} must classify as {case.expected!r}"
    )


class CollectionCase(typ.NamedTuple):
    """One scripted listing history and the outcome the wait must report."""

    answers: list[tuple[int, str, str]]
    expected: dict[str, object]
    calls: int


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            CollectionCase(
                [(0, "other.service loaded active\n", "")],
                {"collected": True},
                1,
            ),
            id="gone",
        ),
        pytest.param(
            CollectionCase(
                [(0, f"{UNIT} loaded active\n", "")],
                {"timeout": True},
                2,
            ),
            id="still-listed",
        ),
        pytest.param(
            CollectionCase(
                [(1, "", "Failed to connect to bus")],
                {"timeout": True, "error": "status 1: Failed to connect to bus"},
                2,
            ),
            id="listing-failed",
        ),
        pytest.param(
            CollectionCase(
                [(1, "", "Failed to connect to bus"), (0, f"{UNIT} loaded\n", "")],
                {"timeout": True},
                2,
            ),
            id="last-listing-was-read",
        ),
    ],
)
def test_collection_waits_only_on_a_successful_listing(
    scopes: types.ModuleType,
    case: CollectionCase,
) -> None:
    """Only a readable listing that omits the unit proves collection.

    A failing listing says nothing about the unit, so it is a timeout carrying
    the manager's own diagnostic; a listing that still carries the unit is
    retried until the bound and is *not* an error, because the unit's presence
    is itself a reading. The clock advances one second per read, so the bounded
    run is decided by the parameters rather than by real time.

    Parameters
    ----------
    scopes : types.ModuleType
        The loaded scope helper.
    case : CollectionCase
        The scripted answers, the expected verdict, and how many listings the
        bounded wait may spend finding it.
    """
    recorder = Recorder(case.answers)
    clock = Clock()

    reported = scopes.wait_for_collection(
        UNIT, TIMEOUT_SECONDS, runner=recorder, clock=clock
    )

    expected = case.expected
    if expected.get("collected"):
        assert "collected_after_seconds" in reported, reported
        assert "timeout" not in reported, reported
    else:
        assert reported.get("timeout") is True, reported
        want = expected.get("error")
        if want is None:
            assert "error" not in reported, (
                "a scope still listed after a readable query is a timeout, not a "
                f"query failure: {reported}"
            )
        else:
            assert str(want) in str(reported.get("error", "")), reported
    assert len(recorder.calls) == case.calls, recorder.calls
    assert recorder.calls[0] == scopes.UNIT_LISTING, recorder.calls[0]


def test_a_listing_that_cannot_run_is_a_timeout_with_its_error(
    scopes: types.ModuleType,
) -> None:
    """An unreachable manager must not look like a collected scope.

    The loop reads the manager; if the query cannot start at all, the proof has
    no evidence that the unit was collected, so it reports the timeout and the
    error rather than an elapsed time it never measured.
    """
    recorder = Recorder(raises=OSError(2, "No such file or directory"))
    clock = Clock()

    reported = scopes.wait_for_collection(
        UNIT, TIMEOUT_SECONDS, runner=recorder, clock=clock
    )

    assert reported.get("timeout") is True, reported
    assert "scope query failed" in str(reported.get("error", "")), reported
    assert len(recorder.calls) == 1, recorder.calls
