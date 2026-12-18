"""Tests for shedding, the runtime journal's extent and the failure boundary.

Shedding deletes logs, so these tests pin down what it may delete, what it must
refuse to delete, and that a flush never follows a shed that did not reach the
limit. The failure boundary tests show that a state the script cannot read ends
in a ``FAILED`` line and a back-off, not a traceback.
"""

from __future__ import annotations

import importlib
import shutil
import typing as typ

import pytest
from journald_flush_recovery_support import GIB, MIB, FakeHost, Result, load_script

if typ.TYPE_CHECKING:
    from pathlib import Path

SCRIPT = load_script()
SHED = SCRIPT.Policy(max_runtime=512 * MIB, oversize="shed", backoff=3600.0)
INFO, NOTICE, ERROR = 6, 5, 3


@pytest.fixture
def host(tmp_path: Path) -> FakeHost:
    """Build a host in the memory-only state with room that has settled.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.

    Returns
    -------
    FakeHost
        The host.
    """
    fake = FakeHost(root=tmp_path)
    fake.stick()
    fake.settle()
    return fake


def _run(host: FakeHost, policy: object = SHED) -> int:
    """Run the script against *host*, shedding by default.

    Returns
    -------
    int
        The script's exit status.
    """
    return SCRIPT.run(host.environment(SCRIPT), policy)


def _archive(host: FakeHost, count: int = 4, size: int = 256 * MIB) -> None:
    """Give *host* archived runtime files and a small active one."""
    host.stick(runtime_bytes=64 * MIB)
    for index in range(count):
        host.add_archived(f"system@0000-{index:016x}-0000.journal", size)


class TestShedding:
    """Shedding deletes the oldest archived files, and only when it can help."""

    def test_it_vacuums_only_the_runtime_journal_and_logs_the_loss(
        self, host: FakeHost
    ) -> None:
        """Shed drops the oldest archived runtime files, scoped to /run, then flushes.

        Parameters
        ----------
        host : FakeHost
            A host with archived files above the limit.
        """
        _archive(host)

        assert _run(host) == 0, "shedding then flushing succeeds"

        vacuum = host.calls_to("journalctl", "--vacuum-size")
        assert len(vacuum) == 1, f"one vacuum expected, got {vacuum}"
        assert f"--directory={host.machine}" in vacuum[0], (
            "the vacuum is scoped to the default runtime journal"
        )
        notes = host.messages(NOTICE)
        assert any("discarded" in n and "within the limit" in n for n in notes), (
            f"the loss and the limit it reached are logged: {notes}"
        )
        assert host.messages(INFO), "the flush that followed is logged too"

    def test_a_failed_vacuum_is_not_followed_by_a_flush(self, host: FakeHost) -> None:
        """A vacuum that fails leaves the journal over the limit; flushing it is unsafe.

        Parameters
        ----------
        host : FakeHost
            A host with archived files and a failing vacuum.
        """
        _archive(host)
        host.vacuum = lambda _host, _argv: Result(
            returncode=1, stderr="Permission denied"
        )

        assert _run(host) == 1, "a failed vacuum is a failure"
        errors = host.messages(ERROR)
        assert len(errors) == 1, f"one error expected, got {errors}"
        assert "Permission denied" in errors[0], "the tool's complaint is kept"
        assert host.calls_to("journalctl", "--flush") == [], "it must not flush"
        assert (host.state / "failed").exists(), "the failure starts the back-off"

    def test_a_vacuum_that_does_not_reach_the_limit_is_not_followed_by_a_flush(
        self, host: FakeHost
    ) -> None:
        """Success from the tool is not proof; the journal is measured again.

        Parameters
        ----------
        host : FakeHost
            A host whose vacuum reports success and deletes nothing.
        """
        _archive(host)
        host.vacuum = lambda _host, _argv: Result()

        assert _run(host) == 1, "a vacuum that changed nothing is a failure"
        assert "over the limit" in host.messages(ERROR)[0], "the error says why"
        assert host.calls_to("journalctl", "--flush") == [], "it must not flush"

    def test_a_partial_vacuum_is_logged_truthfully_and_not_followed_by_a_flush(
        self, host: FakeHost
    ) -> None:
        """What was deleted is logged, and the limit is not claimed to be met.

        Parameters
        ----------
        host : FakeHost
            A host whose vacuum deletes one archived file and stops.
        """
        _archive(host)

        def one_file(fake: FakeHost, _argv: list[str]) -> Result:
            """Delete the oldest archived file only."""
            next(iter(sorted(fake.machine.glob("system@*.journal")))).unlink()
            return Result()

        host.vacuum = one_file

        assert _run(host) == 1, "a shed that stops short fails"
        notes = host.messages(NOTICE)
        assert len(notes) == 1, f"the deletion is logged: {notes}"
        assert "still over the limit" in notes[0], "the limit is not claimed met"
        assert host.calls_to("journalctl", "--flush") == [], "it must not flush"

    def test_an_active_journal_over_the_limit_deletes_nothing(
        self, host: FakeHost
    ) -> None:
        """Shedding removes archived files only, so it cannot help; it must not try.

        Parameters
        ----------
        host : FakeHost
            A host whose active journal alone exceeds the limit.
        """
        host.stick(runtime_bytes=600 * MIB)
        host.add_archived("system@0000-0000000000000001-0000.journal", 64 * MIB)

        assert _run(host) == 1, "a journal that cannot be shed to size is refused"
        assert "nothing was deleted" in host.messages(ERROR)[0], "the error says so"
        assert host.calls_to("journalctl", "--vacuum-size") == [], "no deletion"
        assert host.calls_to("journalctl", "--flush") == [], "no flush"
        assert (host.machine / "system@0000-0000000000000001-0000.journal").exists(), (
            "the archived file must survive"
        )


class TestNamespaces:
    """Only the default journal's directory counts; namespaces are left alone."""

    def test_namespace_files_do_not_count_towards_the_limit(
        self, host: FakeHost
    ) -> None:
        """A small default journal is flushed however large a namespace's is.

        Parameters
        ----------
        host : FakeHost
            A host with a small default journal and a large namespace journal.
        """
        host.add_namespace("app", 2 * GIB)

        assert _run(host, SCRIPT.Policy(512 * MIB, "refuse", 3600.0)) == 0, (
            "a namespace's size must not cause a refusal"
        )
        assert host.calls_to("journalctl", "--flush"), "the default journal is flushed"

    def test_a_namespace_file_left_after_the_flush_is_not_a_failure(
        self, host: FakeHost
    ) -> None:
        """The default flush does not move namespace journals, so their files stay.

        Parameters
        ----------
        host : FakeHost
            A host with a namespace journal.
        """
        namespace = host.add_namespace("app", MIB)

        assert _run(host) == 0, "the flush of the default journal worked"
        assert namespace.exists(), "the namespace journal is untouched"
        assert host.messages(ERROR) == [], "and is not reported as a failure"

    def test_shedding_never_vacuums_a_namespace(self, host: FakeHost) -> None:
        """The vacuum is scoped to the default journal's directory by machine ID.

        Parameters
        ----------
        host : FakeHost
            A host with archived files and a namespace journal.
        """
        _archive(host)
        host.add_namespace("app", 3 * GIB)

        assert _run(host) == 0, "shedding then flushing succeeds"
        for call in host.calls_to("journalctl", "--vacuum-size"):
            assert f"--directory={host.machine}" in call, f"{call} strays"


class TestFailureBoundary:
    """What the script cannot read or parse ends as a logged failure."""

    def test_a_corrupt_failure_stamp_is_reported_and_replaced(
        self, host: FakeHost
    ) -> None:
        """An unreadable stamp must not silently switch the back-off off.

        Parameters
        ----------
        host : FakeHost
            A host whose failure stamp holds rubbish.
        """
        host.state.mkdir(exist_ok=True)
        (host.state / "failed").write_text("garbage\n", encoding="utf-8")

        assert _run(host) == 1, "a corrupt stamp is a failure"
        assert "stamp" in host.messages(ERROR)[0], "the error names the stamp"
        assert host.calls_to("journalctl", "--flush") == [], "no flush on a guess"
        host.lines.clear()
        assert _run(host) == 0, "the rewritten stamp now backs the next run off"
        assert host.lines == [], "quietly"

    def test_a_missing_machine_id_is_a_failure_not_a_traceback(
        self, host: FakeHost
    ) -> None:
        """A file that vanished is an expected operational failure.

        Parameters
        ----------
        host : FakeHost
            A host without a machine ID file.
        """
        host.machine_id_file.unlink()

        assert _run(host) == 1, "the unreadable ID is a failure"
        assert "FileNotFoundError" in host.messages(ERROR)[0], "the cause is named"
        assert (host.state / "failed").exists(), "and starts the back-off"

    def test_a_setting_that_is_not_a_size_names_the_directive(
        self, host: FakeHost
    ) -> None:
        """A size the parser rejects is reported with the setting it came from.

        Parameters
        ----------
        host : FakeHost
            A host whose configuration holds a bad size.
        """
        host.config = "[Journal]\nStorage=persistent\nSystemKeepFree=plenty\n"

        assert _run(host) == 1, "a bad setting is a failure"
        assert "SystemKeepFree=plenty" in host.messages(ERROR)[0], (
            "the setting is named"
        )

    def test_an_unwritable_state_directory_does_not_hide_the_failure(
        self, host: FakeHost
    ) -> None:
        """The failure is logged even when there is nowhere to stamp it.

        Parameters
        ----------
        host : FakeHost
            A host whose state directory cannot be created.
        """
        actions = importlib.import_module("journald_flush_actions")
        shutil.rmtree(host.state)
        host.state.write_text("a file", encoding="utf-8")

        status = actions.fail(host.environment(SCRIPT), "the flush broke")

        assert status == 1, "a failure is a failure"
        errors = host.messages(ERROR)
        assert "the flush broke" in errors[0], "the failure is logged first"
        assert "back-off" in errors[1], "and the missing back-off is reported"


def test_observing_changes_nothing_and_runs_no_command(host: FakeHost) -> None:
    """The query side reads files and writes none, and runs no tool.

    Parameters
    ----------
    host : FakeHost
        A host in the memory-only state.
    """
    actions = importlib.import_module("journald_flush_actions")
    settings = SCRIPT.effective_settings(host.config, host.total)
    before = sorted(p for p in host.root.rglob("*") if p.is_file())
    sizes = [p.stat().st_size for p in before]

    observation = actions.observe(host.environment(SCRIPT), settings, "active")

    after = sorted(p for p in host.root.rglob("*") if p.is_file())
    assert after == before, "observing must create or remove no file"
    assert [p.stat().st_size for p in after] == sizes, "and change none"
    assert host.calls == [], "observing runs no command"
    assert observation.runtime_bytes == 4 * MIB, "it measured the default journal"
