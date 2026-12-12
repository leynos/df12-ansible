"""Unit tests for the DeepSeek-TUI MCP module."""

import dataclasses as dc
import fcntl
import json
import os
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_io,
    config_lock,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    deepseek_tui_mcp,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_module_fails,
    run_module,
    set_module_args,
)


def test_deepseek_tui_mcp_rejects_malformed_servers_root(tmp_path: Path) -> None:
    """Verify DeepSeek-TUI MCP rejects non-object servers data."""
    path = tmp_path / "mcp.json"
    path.write_text('{"servers": []}\n')

    assert_module_fails(
        deepseek_tui_mcp,
        {
            "path": str(path),
            "name": "repo-tools",
            "transport": "stdio",
            "command": "repo-tools-mcp",
        },
        "Expected 'servers' to be a JSON object",
    )


@dc.dataclass(frozen=True, slots=True)
class _LockedReadCase:
    """One locked-read failure and the message fragment it must surface."""

    file_content: str | None
    read_error: OSError | None
    expected_fragment: str


_READ_CASES = (
    pytest.param(
        _LockedReadCase("{not json}\n", None, "Failed to parse JSON file"),
        id="malformed",
    ),
    pytest.param(
        _LockedReadCase(
            None,
            OSError("permission denied"),
            "manage_named_json_entry failed for",
        ),
        id="unreadable",
    ),
)


@pytest.mark.parametrize("case", _READ_CASES)
def test_deepseek_tui_mcp_reports_locked_read_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _LockedReadCase,
) -> None:
    """Verify a locked read failure names the file and the underlying error."""
    path = tmp_path / "mcp.json"
    if case.file_content is not None:
        path.write_text(case.file_content)
    if case.read_error is not None:

        def fail_read_json(_path: str, *, default: dict) -> typ.NoReturn:
            """Raise the parametrized read error from the locked read."""
            del default
            raise case.read_error

        # The locked read calls config_io.load_json_file through
        # load_json_file_or_fail, so the failure is injected where the module
        # really reads the document.
        monkeypatch.setattr(config_io, "load_json_file", fail_read_json)

    set_module_args({
        "path": str(path),
        "name": "repo-tools",
        "scope": "project",
        "transport": "stdio",
        "command": "repo-tools-mcp",
    })
    with pytest.raises(AnsibleFailJsonError) as exc:
        deepseek_tui_mcp.main()

    message = exc.value.args[0]["msg"]
    assert case.expected_fragment in message, (
        f"expected message to contain {case.expected_fragment!r}, got {message!r}"
    )
    assert str(path) in message, f"expected message to name {str(path)!r}"


@pytest.mark.parametrize(
    ("existing", "state", "expected_transition"),
    [
        pytest.param("absent", "absent", "unchanged", id="absent-absent"),
        pytest.param("present", "absent", "removed", id="present-absent"),
        pytest.param("absent", "present", "created", id="absent-present"),
        pytest.param("present", "present", "updated", id="present-present"),
    ],
)
def test_deepseek_tui_mcp_reports_the_transition_from_the_locked_read(
    tmp_path: Path,
    existing: str,
    state: str,
    expected_transition: str,
) -> None:
    """The reported transition must come from the document read under the lock.

    A read taken before the lock can be overtaken by a cooperative writer, so
    the module must never derive ``state_transition`` from it. The document is
    read once under the lock, and the four combinations cover every transition
    that one locked read can decide.
    """
    path = tmp_path / "mcp.json"
    servers = (
        {"repo-tools": {"command": "repo-tools-mcp", "transport": "stdio"}}
        if existing == "present"
        else {}
    )
    path.write_text(json.dumps({"servers": servers}))

    result = run_module(
        deepseek_tui_mcp,
        {
            "path": str(path),
            "name": "repo-tools",
            "scope": "project",
            "state": state,
            "transport": "stdio",
            "command": "repo-tools-mcp",
        },
    )

    assert result["state_transition"] == expected_transition, (
        f"a {existing} entry under state={state} must report "
        f"{expected_transition!r}, got {result['state_transition']!r}"
    )
    assert result["changed"] is (expected_transition != "unchanged"), (
        "the transition and the change flag must agree"
    )


def test_deepseek_tui_mcp_reports_the_transition_from_the_locked_read_not_a_pre_lock_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A competing write between start and acquisition cannot skew the result.

    The module opens the lock, then blocks while a peer replaces the document.
    The peer adds the server the run is about to remove, so a transition taken
    from a pre-lock read would report ``unchanged`` after removing it. The
    result must instead reflect the document read under the lock.
    """
    path = tmp_path / "mcp.json"
    path.write_text('{"servers": {}}\n')
    lock_path = path.with_name(f"{path.name}.lock")
    lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    peer_write = {"done": False}

    original_flock = config_lock.fcntl.flock

    def add_server_then_lock(fd: int, operation: int) -> None:
        """Write the peer's entry, release its hold, then let the module lock.

        The peer's write happens at the module's blocking acquisition, after
        its contention probe failed. A pre-lock read has already happened by
        then, while the locked read has not.
        """
        if operation == fcntl.LOCK_EX and not peer_write["done"]:
            peer_write["done"] = True
            path.write_text(
                json.dumps({"servers": {"repo-tools": {"command": "repo-tools-mcp"}}})
            )
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        original_flock(fd, operation)

    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    monkeypatch.setattr(config_lock.fcntl, "flock", add_server_then_lock)
    try:
        result = run_module(
            deepseek_tui_mcp,
            {
                "path": str(path),
                "name": "repo-tools",
                "scope": "project",
                "state": "absent",
            },
        )
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    assert peer_write["done"], "the peer's write must land before acquisition"
    assert result["state_transition"] == "removed", (
        "the removal must be reported against the locked read, which saw the "
        f"peer's entry; got {result['state_transition']!r}"
    )
