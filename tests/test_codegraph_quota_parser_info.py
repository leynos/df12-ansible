"""Tests for the scenario-owned systemd parser observation module.

The module under test is not importable package code: it is a fixture interface
that lives beside the Molecule scenario that runs it, and Ansible executes it
only on the disposable container. These tests load it by path and drive it
through the repository's in-process module harness, replacing the one process
boundary it reaches outside itself with a scripted recorder.

No test here may start the host's ``systemd-analyze``. The recorder is a table,
so the only parser a test can reach is the one it scripts. The final test feeds
the module's own argument vector to the session audit guard, proving that the
exact command shape the module builds is the one the host refuses.

Run with::

    uv run pytest tests/test_codegraph_quota_parser_info.py
"""

from __future__ import annotations

import dataclasses as dc
import shutil
import types
import typing as typ
from pathlib import Path

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from conftest import REPO_ROOT
from systemd_parser_probe import (
    BINARY,
    C_LOCALE,
    ProbeRecorder,
    load_parser_module,
)
from systemd_verifier_guard import reject_host_verifier

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon"
)
MODULE_PATH = SCENARIO / "library/codegraph_quota_parser_info.py"


def _case(case_id: str, *directives: tuple[str, str]) -> dict[str, object]:
    """Build one raw case in the shape a playbook submits it."""
    return {
        "id": case_id,
        "directives": [{"name": name, "value": value} for name, value in directives],
    }


QUOTA = _case("default", ("CPUQuota", "400%"))
MEMORY = _case("gigabytes", ("MemoryHigh", "8G"), ("MemoryMax", "8G"))
UNSAFE_ID = _case("Bad", ("CPUQuota", "400%"))
UNKNOWN = _case("ok", ("Nice", "1"))
EMPTY_VALUE = _case("ok", ("CPUQuota", ""))
MULTILINE = _case("ok", ("CPUQuota", "1%\nX=1"))
PADDED = _case("ok", ("CPUQuota", " 400%"))
CONTINUED = _case("ok", ("CPUQuota", "400%\\"))
MIXED = _case("mixed", ("CPUQuota", "1%"), ("MemoryHigh", "1G"))
REVERSED = _case("reversed", ("MemoryMax", "1G"), ("MemoryHigh", "1G"))


@pytest.fixture(name="parser")
def parser_fixture() -> types.ModuleType:
    """Return a freshly loaded copy of the module."""
    return load_parser_module()


def _params(*cases: dict[str, object], check_mode: bool = False) -> dict[str, object]:
    """Return one module argument mapping."""
    args: dict[str, object] = {"cases": list(cases), "required_parser_version": "257"}
    if check_mode:
        args["_ansible_check_mode"] = True
    return args


@dc.dataclass(frozen=True, slots=True)
class Driver:
    """Drive the module entrypoint through one scripted process boundary."""

    parser: types.ModuleType
    patch: pytest.MonkeyPatch
    recorder: ProbeRecorder

    def run(
        self, args: dict[str, object], binary: str | None = BINARY
    ) -> dict[str, object]:
        """Run the entrypoint and return the success payload it raised."""
        return self._payload(args, binary, module_test_utils.AnsibleExitJsonError)

    def failure(
        self, args: dict[str, object], binary: str | None = BINARY
    ) -> dict[str, object]:
        """Run the entrypoint and return the failure payload it raised."""
        return self._payload(args, binary, module_test_utils.AnsibleFailJsonError)

    def _payload(
        self,
        args: dict[str, object],
        binary: str | None,
        raised: type[BaseException],
    ) -> dict[str, object]:
        """Return the payload of the error the entrypoint raised."""
        self.patch.setattr(
            basic.AnsibleModule, "get_bin_path", lambda *_a, **_k: binary
        )
        self.patch.setattr(basic.AnsibleModule, "run_command", self.recorder)
        module_test_utils.set_module_args(args)
        with pytest.raises(raised) as error:
            self.parser.main()
        return typ.cast("dict[str, object]", error.value.args[0])


def _observations(payload: dict[str, object]) -> list[dict[str, object]]:
    """Return the payload's observations, asserting its shape."""
    observations = payload.get("observations")
    assert isinstance(observations, list), payload
    return typ.cast("list[dict[str, object]]", observations)


def _ids(observations: list[dict[str, object]]) -> list[object]:
    """Return the case identity of every observation."""
    return [observation["id"] for observation in observations]


@pytest.mark.parametrize(
    ("cases", "expected"),
    [
        pytest.param(None, "must be a non-empty list", id="not-a-list"),
        pytest.param([], "must be a non-empty list", id="empty"),
        pytest.param([{"id": "ok"}], "keys must be", id="missing-directives"),
        pytest.param([UNSAFE_ID], "id: must match", id="unsafe-id"),
        pytest.param([QUOTA, QUOTA], r"already used at cases\[0\]", id="repeated-id"),
        pytest.param([_case("ok")], "non-empty list", id="no-directives"),
        pytest.param([UNKNOWN], "name: must be one of", id="unknown-directive"),
        pytest.param([EMPTY_VALUE], "must be 1-256 characters", id="empty-value"),
        pytest.param(
            [MULTILINE], "must not contain control characters", id="multi-line-value"
        ),
        pytest.param([PADDED], "surrounding whitespace", id="padded-value"),
        pytest.param([CONTINUED], "end with a continuation", id="continued-value"),
        pytest.param([QUOTA, MEMORY, UNSAFE_ID], "id: must match", id="rejected-last"),
        pytest.param([MIXED], "one family", id="mixed-family"),
        pytest.param([REVERSED], "appear once each", id="out-of-order"),
    ],
)
def test_validation_rejects_malformed_requests(
    parser: types.ModuleType, cases: object, expected: str
) -> None:
    """Reject a malformed vector before any module side effect."""
    with pytest.raises(parser.ProbeError, match=expected):
        parser.validate_cases(cases)


def test_validation_runs_before_the_module_touches_anything(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejected request must not probe, create or reclaim anything."""
    recorder = ProbeRecorder()

    payload = Driver(parser, monkeypatch, recorder).failure(_params(UNSAFE_ID))

    assert "id: must match" in str(payload["msg"]), payload
    assert _observations(payload) == [], payload
    assert not recorder.calls, "validation must precede the process boundary"


def test_validation_keeps_request_order_and_identity(
    parser: types.ModuleType, snapshot: SnapshotAssertion
) -> None:
    """Return validated cases in request order with exact unit text."""
    cases = parser.validate_cases([QUOTA, MEMORY])

    assert [case.case_id for case in cases] == ["default", "gigabytes"], cases
    assert [case.family for case in cases] == ["quota", "memory"], cases
    assert cases[0].unit_name == "quota-default.service", cases[0]
    assert cases[0].unit_content() == snapshot(name="quota-unit"), (
        "the unit carries one directive per requested line"
    )
    assert cases[1].unit_content() == snapshot(name="memory-unit"), (
        "memory directives keep their canonical order"
    )


def test_observation_writes_private_units_and_correlates_results(
    parser: types.ModuleType,
) -> None:
    """Every requested case has one observation and one private probe unit."""
    cases = parser.validate_cases([QUOTA, MEMORY])
    recorder = ProbeRecorder([(0, "", ""), (1, "out", "rejected")])

    observations, directory = parser._observe_cases(recorder, BINARY, cases)

    assert _ids(observations) == ["default", "gigabytes"], (
        "observations must correlate with identities in request order"
    )
    assert [item["returncode"] for item in observations] == [0, 1], observations
    assert observations[1]["stderr"] == "rejected", observations
    assert [unit.name for unit in recorder.evidence] == [
        "quota-default.service",
        "memory-gigabytes.service",
    ], recorder.evidence
    assert [unit.content for unit in recorder.evidence] == [
        case.unit_content() for case in cases
    ], "the parser must see exactly the validated unit text"
    assert {unit.mode for unit in recorder.evidence} == {0o600}, (
        "a probe unit is readable only by its owner"
    )
    assert {unit.directory_mode for unit in recorder.evidence} == {0o700}, (
        "the probe directory is private to the managed account"
    )
    assert recorder.evidence[0].argv == [
        BINARY,
        "--system",
        "verify",
        str(directory / "quota-default.service"),
    ], "the parser runs against the system scope, never a user manager"
    assert not directory.exists(), "the probe directory must be reclaimed"


def test_a_zero_exit_with_a_rejected_directive_is_an_observation(
    parser: types.ModuleType,
) -> None:
    """Keep a rejected directive that exits zero as evidence, not a verdict."""
    stderr = "quota-default.service:3: Invalid CPUQuota=400%: Invalid argument\n"

    observations, _ = parser._observe_cases(
        ProbeRecorder([(0, "", stderr)]), BINARY, parser.validate_cases([QUOTA])
    )

    assert observations[0]["returncode"] == 0, observations[0]
    assert observations[0]["stderr"] == stderr, "stderr is the rejection evidence"


def test_a_partial_failure_reclaims_the_directory_and_keeps_evidence(
    parser: types.ModuleType,
) -> None:
    """Fail after the first case, reclaim the probe state and keep what ran."""
    recorder = ProbeRecorder(fail_on=1)

    with pytest.raises(parser.ProbeError) as raised:
        parser._observe_cases(recorder, BINARY, parser.validate_cases([QUOTA, MEMORY]))

    assert "after 1 of 2 cases" in str(raised.value), raised.value
    assert _ids(raised.value.observations) == ["default"], (
        "a failure must still report the cases that completed"
    )
    assert not Path(recorder.calls[0][-1]).parent.exists(), (
        "the probe directory is reclaimed on failure"
    )


def test_a_cleanup_failure_is_reported_without_losing_observations(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report an unreclaimed probe directory rather than a silent success."""

    def stubborn_rmtree(path: str | Path) -> None:
        """Remove the directory, then report a simulated cleanup failure."""
        shutil.rmtree(path)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(parser, "shutil", types.SimpleNamespace(rmtree=stubborn_rmtree))

    with pytest.raises(parser.ProbeError) as raised:
        parser._observe_cases(ProbeRecorder(), BINARY, parser.validate_cases([QUOTA]))

    assert "could not remove" in str(raised.value), raised.value
    assert _ids(raised.value.observations) == ["default"], (
        "an unclean exit still carries the evidence it collected"
    )


def test_main_reports_observations_without_a_change(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal run reports evidence, no change and a reclaimed directory."""
    recorder = ProbeRecorder()

    payload = Driver(parser, monkeypatch, recorder).run(_params(QUOTA, MEMORY))

    assert payload["changed"] is False, payload
    assert payload["check_mode"] is False, payload
    assert payload["parser"] == {"path": BINARY, "version": "257"}, payload
    assert _ids(_observations(payload)) == ["default", "gigabytes"], payload
    assert recorder.calls[0] == [BINARY, "--version"], recorder.calls
    assert all(option["environ_update"] == C_LOCALE for option in recorder.options), (
        "parser diagnostics must be read in a stable locale"
    )
    assert not Path(typ.cast("str", payload["probe_directory"])).exists(), (
        "every run reclaims its probe directory"
    )


def test_check_mode_observes_without_reporting_a_change(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check mode returns complete observations and an unchanged result."""
    payload = Driver(parser, monkeypatch, ProbeRecorder()).run(
        _params(QUOTA, check_mode=True)
    )

    assert payload["changed"] is False, payload
    assert payload["check_mode"] is True, payload
    assert _ids(_observations(payload)) == ["default"], (
        "a skipped case must never read as silent success"
    )


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        pytest.param((0, "systemd 258 (258.1)\n", ""), "requires 257", id="mismatch"),
        pytest.param(
            (0, "not a version\n", ""), "reported no version", id="unreadable"
        ),
        pytest.param((1, "", "boom"), "exited 1", id="failed"),
    ],
)
def test_the_version_guard_fails_before_any_probe(
    parser: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    version: tuple[int, str, str],
    expected: str,
) -> None:
    """Refuse an unexpected or unreadable parser before creating probe state."""
    recorder = ProbeRecorder(version=version)

    payload = Driver(parser, monkeypatch, recorder).failure(_params(QUOTA))

    assert expected in str(payload["msg"]), payload
    assert recorder.calls == [[BINARY, "--version"]], (
        "the version guard runs before any probe unit exists"
    )
    assert _observations(payload) == [], payload


def test_a_missing_parser_fails_the_task(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Name the missing executable instead of probing with a blank path."""
    payload = Driver(parser, monkeypatch, ProbeRecorder()).failure(
        _params(QUOTA), binary=None
    )

    assert "systemd-analyze is not available" in str(payload["msg"]), payload


def test_a_parser_that_cannot_start_fails_the_task(
    parser: types.ModuleType,
) -> None:
    """A launch failure is a task failure, unlike a non-zero return code."""
    recorder = ProbeRecorder(fail_on=0, error=FileNotFoundError(2, "No such file"))

    with pytest.raises(parser.ProbeError) as raised:
        parser._observe_cases(recorder, BINARY, parser.validate_cases([QUOTA]))

    assert "probe failed after 0 of 1 cases" in str(raised.value), raised.value
    assert raised.value.observations == [], raised.value.observations
    assert not Path(recorder.calls[0][-1]).parent.exists(), (
        "a launch failure also reclaims the probe directory"
    )


def test_the_module_command_is_refused_by_the_host_guard(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prove the module's own argv shape is what the session guard rejects."""
    recorder = ProbeRecorder()

    Driver(parser, monkeypatch, recorder).run(_params(QUOTA))

    argv = next(call for call in recorder.calls if call[1] == "--system")
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        reject_host_verifier("subprocess.Popen", (None, argv, None, None))
