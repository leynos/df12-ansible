"""Entry-point tests for the scenario-owned parser observation module.

The request-validation and probing contract lives in
:mod:`test_codegraph_quota_parser_info`; this module covers the paths that only
appear when the module runs as an Ansible task: the full fourteen-case vector,
a cleanup failure racing an unhandled exit, and the module's own command
reaching the installed host audit hook through the real process boundary.

The shared driver and case helpers are imported rather than restated, so the
scripted boundary stays in one place.
"""

from __future__ import annotations

import shutil
import types
import typing as typ
from pathlib import Path

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from systemd_parser_probe import BINARY, ProbeRecorder, load_parser_module

if typ.TYPE_CHECKING:
    import collections.abc as cabc

from test_codegraph_quota_parser_info import (
    QUOTA,
    UNSAFE_ID,
    Driver,
    _case,
    _ids,
    _observations,
    _params,
)


@pytest.fixture(name="parser")
def parser_fixture() -> types.ModuleType:
    """Return a freshly loaded copy of the module."""
    return load_parser_module()


def test_a_cleanup_failure_during_an_unhandled_exit_keeps_both_failures(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chain a cleanup failure onto an exception already leaving the probe."""

    def stubborn_rmtree(path: str | Path) -> None:
        """Remove the directory, then report a simulated cleanup failure."""
        shutil.rmtree(path)
        raise OSError(5, "Input/output error")

    def aborting_runner(argv: list[str]) -> tuple[int, str, str]:
        """Abort the probe with an exception the module does not handle."""
        message = f"aborted before {argv[-1]}"
        raise SystemExit(message)

    monkeypatch.setattr(parser, "shutil", types.SimpleNamespace(rmtree=stubborn_rmtree))

    with pytest.raises(parser.ProbeError) as raised:
        parser._observe_cases(aborting_runner, BINARY, parser.validate_cases([QUOTA]))

    assert "could not remove" in str(raised.value), raised.value
    assert isinstance(raised.value.__cause__, SystemExit), raised.value.__cause__
    assert _ids(raised.value.observations) == [], (
        "an aborted probe carries whatever evidence it collected"
    )


def test_the_entrypoint_observes_the_full_fourteen_case_vector(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drive the whole vector through the entrypoint in one invocation."""
    recorder = ProbeRecorder()
    quotas = ["banana%", "400%", "21474836%", "21474837%", "999999999999999999%"]
    memories = [
        "8G",
        "1.5G",
        "80%",
        "infinity",
        "12884901888",
        "512MiB",
        "8GB",
        "0",
        "0G",
    ]
    vector = [
        _case(f"quota-{index}", ("CPUQuota", value))
        for index, value in enumerate(quotas)
    ] + [
        _case(f"memory-{index}", ("MemoryHigh", value), ("MemoryMax", value))
        for index, value in enumerate(memories)
    ]

    payload = Driver(parser, monkeypatch, recorder).run(_params(*vector))

    assert _ids(_observations(payload)) == [case["id"] for case in vector], payload
    assert len(recorder.calls) == len(vector) + 1, (
        "one version query precedes one parser process per case"
    )


def test_the_installed_hook_refuses_the_module_command(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Send the module's argv through the real process boundary and audit hook."""
    recorder = ProbeRecorder()

    Driver(parser, monkeypatch, recorder).run(_params(QUOTA))

    captured = next(call for call in recorder.calls if call[1] == "--system")
    argv = ["/never-executed/systemd-analyze", *captured[1:]]
    # Restore the real process boundary before driving it.
    monkeypatch.undo()
    module_test_utils.set_module_args({})
    module = basic.AnsibleModule(argument_spec={})
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        module.run_command(argv, check_rc=False, handle_exceptions=False)


def test_a_failed_unit_write_reclaims_the_probe_directory(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fail the task when a probe unit cannot be written, and still reclaim it."""
    probe = tmp_path / "probe"
    (probe / "quota-ok.service").mkdir(parents=True)
    monkeypatch.setattr(parser.tempfile, "mkdtemp", lambda **_kwargs: str(probe))

    with pytest.raises(parser.ProbeError) as raised:
        parser._observe_cases(
            ProbeRecorder(),
            BINARY,
            parser.validate_cases([_case("ok", ("CPUQuota", "400%"))]),
        )

    assert "probe failed after 0 of 1 cases" in str(raised.value), raised.value
    assert not probe.exists(), "a write failure also reclaims the probe directory"


def test_a_cleanup_failure_fails_the_task_with_its_evidence(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report an unreclaimed directory through the module's fail_json path."""

    def stubborn_rmtree(path: str | Path) -> None:
        """Remove the directory, then report a simulated cleanup failure."""
        shutil.rmtree(path)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(parser, "shutil", types.SimpleNamespace(rmtree=stubborn_rmtree))

    payload = Driver(parser, monkeypatch, ProbeRecorder()).failure(_params(QUOTA))

    assert "could not remove" in str(payload["msg"]), payload
    assert _ids(_observations(payload)) == ["default"], payload


class AbortingProbe(ProbeRecorder):
    """Answer the version query, then abort the first probe invocation."""

    def __call__(
        self, argv: cabc.Sequence[str], **options: object
    ) -> tuple[int, str, str]:
        """Answer the version query, then abort with an unhandled exception."""
        words = [str(word) for word in argv]
        if words[1:] == ["--version"]:
            return super().__call__(words, **options)
        message = f"probe aborted before {words[-1]}"
        raise SystemExit(message)


def test_the_entrypoint_rejects_an_invalid_final_case(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed last case fails the task before any parser process."""
    recorder = ProbeRecorder()

    payload = Driver(parser, monkeypatch, recorder).failure(_params(QUOTA, UNSAFE_ID))

    assert "id: must match" in str(payload["msg"]), payload
    assert not recorder.calls, "validation must precede the process boundary"


def test_a_failed_unit_write_fails_the_task(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A unit that cannot be written fails the task and reclaims the probe."""
    probe = tmp_path / "probe"
    (probe / "quota-ok.service").mkdir(parents=True)
    monkeypatch.setattr(parser.tempfile, "mkdtemp", lambda **_kwargs: str(probe))

    payload = Driver(parser, monkeypatch, ProbeRecorder()).failure(
        _params(_case("ok", ("CPUQuota", "400%")))
    )

    assert "probe failed after 0 of 1 cases" in str(payload["msg"]), payload
    assert not probe.exists(), "a write failure also reclaims the probe directory"


def test_the_entrypoint_reports_an_abort_and_its_cleanup_failure(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One fail_json result names the abort, the cleanup and the evidence."""

    def stubborn_rmtree(path: str | Path) -> None:
        """Remove the directory, then report a simulated cleanup failure."""
        shutil.rmtree(path)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(parser, "shutil", types.SimpleNamespace(rmtree=stubborn_rmtree))

    payload = Driver(parser, monkeypatch, AbortingProbe()).failure(_params(QUOTA))

    message = str(payload["msg"])
    assert "could not remove" in message, payload
    assert "probe aborted" in message, payload
    assert _observations(payload) == [], payload


def test_main_sends_its_command_to_the_installed_hook(
    parser: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Drive the entrypoint through the real boundary the audit hook guards."""
    binary = tmp_path / "systemd-analyze"
    # The hook permits the version query; the probe invocation is the one it
    # must refuse, so the stand-in answers the query and would otherwise exit 0.
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "systemd 257 (257.4-1)"; fi\n',
        encoding="utf-8",
    )
    binary.chmod(0o700)
    probe = tmp_path / "probe"

    def make_probe(**_kwargs: object) -> str:
        """Create the probe directory and return its path."""
        probe.mkdir()
        return str(probe)

    monkeypatch.setattr(parser.tempfile, "mkdtemp", make_probe)
    monkeypatch.setattr(
        basic.AnsibleModule, "get_bin_path", lambda *_args, **_kwargs: str(binary)
    )
    module_test_utils.set_module_args(_params(QUOTA))

    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        parser.main()

    assert not probe.exists(), "a refused probe still reclaims its directory"
