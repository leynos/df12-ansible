"""Stateful property tests for CodeRabbit installer directory preparation."""

from __future__ import annotations

import collections.abc as cabc
import enum
import typing as typ

import pytest
from coderabbit_installer_test_utils import load_installer_module
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule


class _PathState(enum.StrEnum):
    """Fixed filesystem states for directory-preparation examples."""

    ABSENT = "absent"
    DIRECTORY = "directory"
    CONCURRENT = "concurrent"
    FILE_COLLISION = "file_collision"
    OS_ERROR = "os_error"


class _InstallerModule(typ.Protocol):
    """Typed test seam for the dynamically loaded installer module."""

    InstallerError: type[Exception]
    emit_preparation_events: cabc.Callable[[str, float | None], None]
    log_event: cabc.Callable[..., None]
    print_status: cabc.Callable[[str], None]

    def _prepare_install_dir(self, bin_dir: FakeInstallPath) -> None:
        """Prepare an install directory through the checked-in installer."""


class FakeInstallPath:
    """Deterministically model directory states without filesystem access."""

    def __init__(self) -> None:
        """Initialise the fake as an absent install path."""
        self.configure(_PathState.ABSENT)

    def configure(self, path_state: _PathState) -> None:
        """Configure the path state observed by directory preparation."""
        self.path_state = path_state
        self.is_directory = path_state is _PathState.DIRECTORY
        self.mkdir_calls: list[tuple[bool, bool]] = []
        self.error: OSError | None = None
        match path_state:
            case _PathState.FILE_COLLISION:
                self.error = FileExistsError("simulated file collision")
            case _PathState.OS_ERROR:
                self.error = OSError("simulated operating-system error")

    def is_dir(self) -> bool:
        """Return whether the fake path currently models a directory."""
        return self.is_directory is True

    def mkdir(self, parents: bool, exist_ok: bool) -> None:
        """Apply the configured directory-creation transition."""
        self.mkdir_calls.append((parents, exist_ok))
        assert parents is True, "directory preparation must create parent directories"
        if not exist_ok:
            msg = "simulated concurrent directory creation"
            raise FileExistsError(msg)
        assert exist_ok is True, (
            "directory preparation must tolerate concurrent creation"
        )
        if self.path_state is _PathState.CONCURRENT:
            self.is_directory = True
            return
        if self.error is not None:
            raise self.error
        self.is_directory = True

    def __str__(self) -> str:
        """Return a stable path solely for user-facing installer output."""
        return "/simulated/install-dir"


class PrepareInstallDirStateMachine(RuleBasedStateMachine):
    """Model `_prepare_install_dir` path transitions and postconditions."""

    def __init__(self) -> None:
        """Create an isolated installer and deterministic path model."""
        super().__init__()
        self.installer: _InstallerModule = typ.cast(
            "_InstallerModule", load_installer_module()
        )
        self.path = FakeInstallPath()
        self.expected_directory = False
        self.last_outcome: str | None = None
        self.events: list[tuple[str, bool]] = []
        self.installer.emit_preparation_events = self._record_preparation_event
        self.installer.log_event = self._discard_log_event
        self.installer.print_status = self._discard_status

    def _record_preparation_event(
        self,
        outcome: str,
        started_at: float | None = None,
    ) -> None:
        """Record bounded preparation events without writing generated output."""
        del started_at
        self.events.append((outcome, outcome != "start"))

    def _discard_log_event(self, *args: object, **kwargs: object) -> None:
        """Suppress structured logs while generated examples exercise state."""
        del args, kwargs

    def _discard_status(self, message: str) -> None:
        """Suppress user-facing status while generated examples exercise state."""
        del message

    @rule(path_state=st.sampled_from(_PathState))
    def configure_path(self, path_state: _PathState) -> None:
        """Transition the model to one of the directory-preparation states."""
        self.path.configure(path_state)
        self.expected_directory = path_state == "directory"
        self.last_outcome = None
        self.events.clear()

    @rule()
    def prepare_path(self) -> None:
        """Prepare the configured path and preserve its modelled contract."""
        self.events.clear()
        initial_state = self.path.path_state
        expected_error = self.path.error
        calls_before = len(self.path.mkdir_calls)

        if initial_state in {_PathState.FILE_COLLISION, _PathState.OS_ERROR}:
            with pytest.raises(self.installer.InstallerError) as exc_info:
                self.installer._prepare_install_dir(self.path)
            assert exc_info.value.__cause__ is expected_error, (
                "installer preparation must retain the original operating-system cause"
            )
            self.last_outcome = (
                "conflict" if initial_state is _PathState.FILE_COLLISION else "failure"
            )
        else:
            self.installer._prepare_install_dir(self.path)
            self.expected_directory = True
            self.path.path_state = _PathState.DIRECTORY
            self.last_outcome = "success"

        should_create = initial_state is not _PathState.DIRECTORY
        expected_calls = calls_before + int(should_create)
        assert len(self.path.mkdir_calls) == expected_calls, (
            "directory preparation must create only paths initially observed as absent"
        )
        if initial_state is _PathState.CONCURRENT:
            assert self.path.mkdir_calls[-1] == (True, True), (
                "concurrent directory creation must use parents=True and exist_ok=True"
            )
        assert self.events == [("start", False), (self.last_outcome, True)], (
            "directory preparation must emit bounded start and completion events"
        )

    @invariant()
    def postcondition_holds(self) -> None:
        """Verify the fake path stays aligned with the reference model."""
        assert self.path.is_dir() is self.expected_directory, (
            "directory preparation must preserve the modelled directory state"
        )
        if self.last_outcome in {"conflict", "failure"}:
            assert not self.path.is_dir(), (
                "failed directory preparation must not treat the path as a directory"
            )


def test_concurrent_fake_path_rejects_unsafe_mkdir_arguments() -> None:
    """The concurrent path model enforces the installer mkdir contract."""
    path = FakeInstallPath()
    path.configure(_PathState.CONCURRENT)

    with pytest.raises(FileExistsError):
        path.mkdir(parents=True, exist_ok=False)
    with pytest.raises(AssertionError):
        path.mkdir(parents=False, exist_ok=True)


TestPrepareInstallDirStateMachine = PrepareInstallDirStateMachine.TestCase
TestPrepareInstallDirStateMachine.settings = settings(
    derandomize=True,
    max_examples=20,
    stateful_step_count=12,
)
