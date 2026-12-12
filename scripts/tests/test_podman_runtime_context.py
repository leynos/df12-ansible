"""Unit tests for the Podman runtime record and its published decision.

The policy itself is pinned in ``test_podman_mount_detection.py``; what is
pinned here is the measurement it is taken from and the two files that carry
it. The record is retained as a CI artefact, so its redaction is asserted too:
a field that identifies the runner must not reach it because it was convenient
to record.
"""

from __future__ import annotations

import json

# Imported so the timeout case can raise the exception the module catches when
# a runtime stops answering; `subprocess.run` is substituted rather than called.
import subprocess
import typing as typ
from pathlib import Path

import pytest
from podman_mount_detection import MOUNT_DETECTION_VARIABLE, UBICLOUD_RUNNER
from podman_namespace_state import NamespaceState
from podman_runtime_context import RUNTIME_RECORD_NAME, main, record

MOUNTABLE_DRIVER: typ.Final = "overlay"

# The measured CI arrangement: outside the namespace, and `podman unshare`
# would change it. Every case that does not vary the namespace starts here, so
# the disabling outcome is reached only where a case intends it.
OUTSIDE_NAMESPACE = NamespaceState(user_namespace_entered=False, unshare_differs=True)
# The arrangement that keeps the plugin's default: already inside a container
# user namespace, where the mount fast path is permitted.
ENTERED_NAMESPACE = NamespaceState(user_namespace_entered=True, unshare_differs=False)
# The exact field set the retained record may carry. It is written out rather
# than snapshotted on purpose: this is a redaction contract, so a field that
# leaked into the artefact must fail the test rather than be blessed by a
# regenerated snapshot.
RECORD_FIELDS: typ.Final = frozenset({
    "version",
    "rootless",
    "graph_driver",
    "service_is_remote",
    "user_namespace_entered",
    "unshare_differs",
    "configured_driver",
    "runner",
})


def _refuse_podman(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make `podman info` fail, standing in for a runtime that will not answer."""

    def _explode(*args: object, **kwargs: object) -> object:
        """Raise in place of a subprocess call, whatever arguments it is given."""
        message = "no podman here"
        raise OSError(message)

    monkeypatch.setattr("subprocess.run", _explode)


def _hang_podman(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Make `podman info` never answer, and record what it was called with.

    Returns
    -------
    list[dict[str, object]]
        The keyword arguments of the call, captured so a test can assert the
        read was bounded rather than trusting that it was.
    """
    calls: list[dict[str, object]] = []

    def _never_answers(*args: object, **kwargs: object) -> object:
        """Time out in place of a subprocess call, as a hung runtime would."""
        calls.append(dict(kwargs))
        raise subprocess.TimeoutExpired(cmd="podman info", timeout=1)

    monkeypatch.setattr("subprocess.run", _never_answers)
    return calls


class PublishCase(typ.NamedTuple):
    """One way the entry point can be asked to publish its decision.

    The cases differ only in the runtime the probe is given and in what the
    caller already set, so they are named here rather than repeated as a wide
    argument list at each call site.
    """

    document: dict[str, object] | None = None
    # The default keeps the plugin's default, so a case that means to disable
    # detection says so by naming `OUTSIDE_NAMESPACE` itself.
    namespaces: NamespaceState = ENTERED_NAMESPACE
    report: bool = False
    caller: str | None = None
    # A case that names no target at all, which is what a reporting run outside
    # the workflow looks like: neither the flag nor the environment variable
    # supplies a path.
    target: bool = True


def _info_document(
    *,
    version: str = "5.8.2",
    rootless: object = True,
    graph_driver: object = MOUNTABLE_DRIVER,
    service_is_remote: object = False,
) -> dict[str, object]:
    """Build a `podman info` document with the fields the record reads."""
    return {
        "version": {"Version": version},
        "host": {
            "security": {"rootless": rootless},
            "serviceIsRemote": service_is_remote,
        },
        "store": {"graphDriverName": graph_driver},
    }


class TestRecord:
    """Building the redacted record from the runtime itself."""

    def test_reads_the_fields_the_plugin_reads(self) -> None:
        """The record's values are the ones the plugin's own options consume."""
        recorded = record(_info_document(), namespaces=OUTSIDE_NAMESPACE)
        assert (recorded.version, recorded.rootless) == ("5.8.2", True), (
            "the record must carry the runtime's own version and rootless state"
        )
        assert recorded.graph_driver == MOUNTABLE_DRIVER, (
            "the storage driver the plugin reads must reach the record"
        )
        assert recorded.service_is_remote is False, (
            "a local service must be recorded as local"
        )

    def test_unstated_booleans_are_distinct_from_false(self) -> None:
        """A silent runtime is not a rootful one, and must not decide as one."""
        recorded = record(_info_document(rootless="yes"), namespaces=OUTSIDE_NAMESPACE)
        assert recorded.rootless is None, (
            "a non-boolean rootless value must be recorded as unstated"
        )

    @pytest.mark.parametrize(
        "stated",
        [None, "", "   ", 7, ["vfs"], {"name": "vfs"}],
        ids=["absent", "empty", "blank", "number", "list", "mapping"],
    )
    def test_an_unnamed_driver_is_not_read_as_a_known_one(self, stated: object) -> None:
        """A driver the runtime did not name cannot be shown to be non-VFS.

        A malformed value is the dangerous case rather than the absent one: an
        empty string or a number would otherwise be carried through as a name
        the policy compares against `vfs`, rejects, and reports as "known to be
        some other driver" — the one claim this field must not support on the
        strength of a field the runtime never properly filled in.
        """
        recorded = record(
            _info_document(graph_driver=stated), namespaces=OUTSIDE_NAMESPACE
        )

        assert recorded.graph_driver is None, (
            f"a driver stated as {stated!r} must be recorded as unknown"
        )

    def test_configured_driver_comes_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The driver the run was asked for decides whether this policy applies."""
        monkeypatch.setenv("MOLECULE_DRIVER", "podman")
        assert record(
            _info_document(), namespaces=OUTSIDE_NAMESPACE
        ).configured_driver == ("podman"), (
            "the configured driver must come from MOLECULE_DRIVER"
        )
        monkeypatch.setenv("MOLECULE_DRIVER", "  ")
        assert (
            record(_info_document(), namespaces=OUTSIDE_NAMESPACE).configured_driver
            is None
        ), "a blank configured driver must be recorded as unset"

    def test_document_records_no_paths_or_namespace_identifiers(self) -> None:
        """The retained artefact must not identify the runner's host."""
        rendered = json.loads(
            record(_info_document(), namespaces=OUTSIDE_NAMESPACE).as_json()
        )
        assert set(rendered) == RECORD_FIELDS, (
            "the record must carry exactly the measured fields"
        )
        assert "/" not in json.dumps(rendered), "no path may reach the record"

    def test_podman_info_failure_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A runtime that will not answer is a failure, not an empty record."""
        _refuse_podman(monkeypatch)
        with pytest.raises(RuntimeError):
            record()

    def test_podman_info_read_is_bounded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A hung runtime fails the probe rather than waiting out the job.

        The read is the whole record's source, so it cannot be reported as an
        unstated fact the way the namespace probe next door reports its own
        silence. It still has to be bounded: without a timeout a runtime that
        stops answering turns this step into a wait for the job's ceiling, and
        the failure arrives with no evidence about why.
        """
        calls = _hang_podman(monkeypatch)
        with pytest.raises(RuntimeError):
            record()
        assert len(calls) == 1, "the read must be attempted exactly once"
        assert calls[0].get("timeout") is not None, (
            "the podman info read must carry a timeout, or it can hang"
        )


class TestPublishing:
    """The command line: recording, reporting, and the one published value."""

    def _run(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        case: PublishCase | None = None,
    ) -> int:
        """Run the entry point against a supplied document, without real Podman."""
        case = case if case is not None else PublishCase()
        # The environment is set first: `record` reads the configured driver
        # from it, so a later `setenv` would leave the record describing a
        # different run from the one the entry point is given.
        monkeypatch.setenv("MOLECULE_DRIVER", "podman")
        if case.caller is None:
            monkeypatch.delenv(MOUNT_DETECTION_VARIABLE, raising=False)
        else:
            monkeypatch.setenv(MOUNT_DETECTION_VARIABLE, case.caller)
        recorded = record(
            case.document if case.document is not None else _info_document(),
            runner=UBICLOUD_RUNNER,
            namespaces=case.namespaces,
        )
        monkeypatch.setattr("podman_runtime_context.record", lambda **_: recorded)
        # A real CI run exports `GITHUB_ENV`, so the variable is cleared for
        # every case: a case that means to name no target must reach the
        # fallback with nothing in either place, as a local run would.
        monkeypatch.delenv("GITHUB_ENV", raising=False)
        arguments = ["--directory", str(tmp_path)]
        if case.target:
            arguments += ["--environment-file", str(tmp_path / "env")]
        if case.report:
            arguments.append("--report-environment")
        return main(arguments)

    def test_record_is_written_with_its_decision(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The retained record carries the reason as well as the value."""
        assert (
            self._run(tmp_path, monkeypatch, PublishCase(namespaces=OUTSIDE_NAMESPACE))
            == 0
        ), "a recordable runtime must succeed"
        written = json.loads(
            (tmp_path / RUNTIME_RECORD_NAME).read_text(encoding="utf-8")
        )
        assert written["decision"] == {
            "reason": "rootless-non-vfs-outside-userns",
            "value": "false",
        }, "the record must carry the decision's value and reason"

    def test_environment_is_untouched_without_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Recording is a separate job from publishing the decision."""
        assert (
            self._run(tmp_path, monkeypatch, PublishCase(namespaces=OUTSIDE_NAMESPACE))
            == 0
        ), "a recordable runtime must succeed"
        assert not (tmp_path / "env").exists(), (
            "no environment file may be written without the flag"
        )

    def test_environment_receives_the_exact_value(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A later step reads the variable, so the line must be exact."""
        environment = tmp_path / "env"
        environment.write_text("", encoding="utf-8")
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                PublishCase(namespaces=OUTSIDE_NAMESPACE, report=True),
            )
            == 0
        ), "a recordable runtime must succeed"
        assert environment.read_text(encoding="utf-8") == (
            f"{MOUNT_DETECTION_VARIABLE}=false\n"
        ), "the environment file must carry the exact assignment"

    def test_nothing_is_published_when_the_default_stands(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No value at all is written: an empty one would break the default."""
        environment = tmp_path / "env"
        environment.write_text("", encoding="utf-8")
        assert self._run(tmp_path, monkeypatch, PublishCase(report=True)) == 0, (
            "a recordable runtime must succeed"
        )
        assert not environment.read_text(encoding="utf-8"), (
            "no value may be written while the default stands"
        )

    def test_caller_value_is_never_overwritten(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An operator's own value survives the probe."""
        environment = tmp_path / "env"
        environment.write_text("", encoding="utf-8")
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                PublishCase(namespaces=OUTSIDE_NAMESPACE, report=True, caller="true"),
            )
            == 0
        ), "a caller's own value must not fail the probe"
        assert not environment.read_text(encoding="utf-8"), (
            "a caller's own value must survive the probe"
        )

    def test_missing_environment_file_is_reported(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A run outside a workflow has no file to publish to, and says so."""
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                PublishCase(namespaces=OUTSIDE_NAMESPACE, report=True),
            )
            == 0
        ), "a recordable runtime must succeed"
        assert "no environment file" in capsys.readouterr().err, (
            "a run with no environment file must say so"
        )

    def test_no_target_at_all_is_reported_rather_than_opened(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A reporting run with no target names nothing, so nothing is opened.

        Neither the flag nor `GITHUB_ENV` supplies a path here, so the target
        is the empty string. Treated as a path it resolves to the working
        directory, which exists, so a publish that only checked existence would
        try to open a directory for append and abort the step. The absence is
        what must be reported instead.
        """
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                PublishCase(namespaces=OUTSIDE_NAMESPACE, report=True, target=False),
            )
            == 0
        ), "a recordable runtime must succeed"
        assert "no environment file" in capsys.readouterr().err, (
            "a run with no target must report its absence, not open the cwd"
        )

    def test_unreadable_runtime_fails_the_step(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The decision depends on the measurement, so a failed probe fails."""
        _refuse_podman(monkeypatch)
        assert main(["--directory", str(tmp_path)]) == 1, (
            "an unreadable runtime must fail the step"
        )
        assert "podman runtime:" in capsys.readouterr().err, (
            "the failure must be reported on stderr"
        )
