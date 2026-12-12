"""Read-only guarantees for the CodeGraph fixture's observation paths.

``verify_engine_owner`` and ``read_outcome`` only observe. These run each of
them end to end, through the real systemd and journal wrappers, over a process
boundary that records every command and rejects anything that could change
systemd or journal state. A mutating call would fail the test, not just be
noticed.

Run with::

    uv run pytest tests/test_codegraph_fixture_read_only.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess

import pytest
from codegraph_fixture_world import (
    CODEGRAPH_UID,
    CONTROL_GROUP,
    ENGINE_PID,
    INVOCATION,
    START_TICKS,
    Script,
    fake_timing,
    load_scenario_module,
)

JOURNAL_MUTATIONS = ("--rotate", "--flush", "--sync", "--vacuum", "--setup-keys")


class MutationRejectedError(AssertionError):
    """A command that could change system state reached the process boundary."""


class GuardedBoundary:
    """A ``subprocess.run`` stand-in that records and polices every command."""

    def __init__(self, answers: dict[str, str]) -> None:
        """Remember the canned stdout per tool name."""
        self.answers = answers
        self.argvs: list[list[str]] = []

    def __call__(
        self, argv: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Record *argv*, reject mutations, and answer from the canned output.

        Returns
        -------
        subprocess.CompletedProcess[bytes]
            A successful result carrying the canned stdout.
        """
        self.argvs.append(list(argv))
        self._reject_mutation(argv)
        indexed = any(arg.startswith("_SYSTEMD_INVOCATION_ID=") for arg in argv)
        # The indexed query comes back empty, as in the CI flake, so the
        # structured fallback is exercised too.
        out = "" if indexed else self.answers.get(pathlib.Path(argv[0]).name, "")
        return subprocess.CompletedProcess(argv, 0, out.encode(), b"")

    @staticmethod
    def _reject_mutation(argv: list[str]) -> None:
        """Allow only the ``systemctl show`` verb and non-mutating ``journalctl``.

        Raises
        ------
        MutationRejectedError
            For any other tool, any other systemctl verb, or a journal flag
            that rotates, flushes, syncs or vacuums.
        """
        tool = pathlib.Path(argv[0]).name
        # The verb is the first argument that is not an option; `show` must be
        # it, so a mutating verb ahead of a later `show` token is refused.
        verb = next((arg for arg in argv[1:] if not arg.startswith("-")), None)
        if tool == "systemctl" and verb == "show":
            return
        if tool == "journalctl" and not any(
            arg.startswith(JOURNAL_MUTATIONS) for arg in argv
        ):
            return
        message = f"state-changing or unexpected command: {argv!r}"
        raise MutationRejectedError(message)


def test_the_guard_rejects_state_changing_commands() -> None:
    """The boundary is only worth trusting if it actually refuses mutations."""
    guard = GuardedBoundary({})

    for argv in (
        ["systemctl", "--system", "restart", "codegraph-engine.service"],
        ["systemctl", "--system", "stop", "codegraph-engine.service"],
        # A mutating verb ahead of a later ``show`` token is still a mutation.
        ["systemctl", "--system", "restart", "show", "codegraph-engine.service"],
        ["systemctl", "--system"],
        ["journalctl", "--rotate"],
        ["kill", "-9", "1"],
    ):
        with pytest.raises(MutationRejectedError):
            guard(argv)


def test_verify_engine_owner_only_reads_through_the_real_wrappers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A full verification issues only ``systemctl show`` and leaves no write."""
    observation = load_scenario_module("codegraph_fixture_observation")
    queries = load_scenario_module("codegraph_fixture_queries")
    support = load_scenario_module("codegraph_fixture_support")
    properties = (
        f"ActiveState=active\nMainPID={ENGINE_PID}\nControlGroup={CONTROL_GROUP}\n"
    )
    guard = GuardedBoundary({"systemctl": properties})
    events = tmp_path / "events.jsonl"
    events.write_text(json.dumps({"event": "start", "pid": ENGINE_PID}) + "\n")
    monkeypatch.setattr(subprocess, "run", guard)
    monkeypatch.setattr(support, "EVENTS", events)
    monkeypatch.setattr(queries, "engine_processes", Script({ENGINE_PID}))
    monkeypatch.setattr(queries, "process_start_ticks", Script(START_TICKS))
    monkeypatch.setattr(queries, "cgroup_for", Script(CONTROL_GROUP))
    monkeypatch.setattr(queries, "engine_uids", Script(frozenset({CODEGRAPH_UID})))

    verified = observation.verify_engine_owner(
        CODEGRAPH_UID, timing=fake_timing().timing
    )

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"
    assert guard.argvs, "the unit must have been read through the boundary"
    assert events.read_text().count("\n") == 1, "the event log must not be written"


def test_read_outcome_only_reads_through_the_real_journal_wrapper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A full read, including the fallback query, issues only ``journalctl`` reads."""
    liveness = load_scenario_module("codegraph_fixture_liveness")
    record = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_SYSTEMD_INVOCATION_ID": INVOCATION,
    })
    guard = GuardedBoundary({"journalctl": record})
    monkeypatch.setattr(subprocess, "run", guard)
    environment = liveness.Environment(liveness.query_journal, fake_timing().timing)

    outcome = liveness.read_outcome(INVOCATION, 100, environment)

    assert outcome == ["outcome=healthy attempt=1"], f"got {outcome!r}"
    assert {argv[0] for argv in guard.argvs} == {"journalctl"}, guard.argvs
