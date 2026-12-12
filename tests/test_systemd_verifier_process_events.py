"""Process-creation audit events cannot bypass ordinary-test verifier isolation."""

import os
import sys

import pytest
from systemd_verifier_guard import reject_host_verifier

_NAME = "systemd" + "-analyze"
_EXECUTABLE = "/never-executed/" + _NAME
_ARGV = (_EXECUTABLE, "--user", "verify", "probe.service")
_MESSAGE = "Host systemd verification is prohibited"


@pytest.mark.parametrize(
    "event", ["os.system", "os.exec", "os.posix_spawn", "os.spawn"]
)
def test_os_process_audit_events_reject_verification(event: str) -> None:
    """Recognize each documented event shape without creating a process."""
    match event:
        case "os.system":
            arguments = (" ".join(_ARGV).encode(),)
        case "os.spawn":
            arguments = (os.P_NOWAIT, _EXECUTABLE, _ARGV, {})
        case _:
            arguments = (_EXECUTABLE, _ARGV, {})
    with pytest.raises(RuntimeError, match=_MESSAGE):
        reject_host_verifier(event, arguments)


@pytest.mark.parametrize("prefix", ["true&&", "false||", "echo|", "(", "$("])
def test_shell_operators_cannot_hide_the_verifier(prefix: str) -> None:
    """Split shell control characters before matching the verifier basename."""
    command = f"{prefix}{_NAME} --user verify probe.service"
    with pytest.raises(RuntimeError, match=_MESSAGE):
        reject_host_verifier("subprocess.Popen", ("/bin/sh", ("sh", "-c", command)))


@pytest.mark.parametrize("event", ["os.system", "os.exec", "os.posix_spawn"])
def test_installed_guard_rejects_other_process_events(event: str) -> None:
    """Exercise hook registration without creating any host subprocess."""
    arguments = (" ".join(_ARGV),) if event == "os.system" else (_EXECUTABLE, _ARGV, {})
    with pytest.raises(RuntimeError, match=_MESSAGE):
        sys.audit(event, *arguments)
