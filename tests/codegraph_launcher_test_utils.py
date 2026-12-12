"""Fixtures for exercising the managed CodeGraph launcher as a process.

Run the launcher contract suite with::

    uv run pytest tests/test_codegraph_launcher_*.py
"""

from __future__ import annotations

import atexit
import dataclasses as dc
import json
import os
import pathlib
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed fixture executables use argv.
import tempfile
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

from agent_tools_fake_systemctl import (
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_RUNTIME_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeSystemctlOptions,
)
from agent_tools_fake_systemctl_factory import write_fake_systemctl
from codegraph_launcher_test_installation import (
    TEST_CGROUP_ENV,
    TEST_CONTROL_GROUP,
    LauncherHarness,
    install_engine_marker,
    install_test_launcher,
    install_tripwires,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
LAUNCHER_PATH = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-mcp"
)
STAND_IN_ENGINE = (
    REPO_ROOT
    / (
        "ansible/ansible_collections/df12/workstation/roles/agent_tools"
        "/molecule/rocky10-codegraph-daemon"
    )
    / "files/codegraph_engine.py"
)
ENGINE_START_EVENT = "start"
ENGINE_CONNECTION_EVENT = "connection"
ENGINE_ATTACH_EVENT = "attach"
MODE_ARGUMENTS = ("--mcp", "--connect", "--stdio")
EMPTY_WORKSPACE_ARGUMENTS = (
    ("--workspace",),
    ("--workspace=",),
    ("-w",),
    ("--workspace", "--mcp"),
    ("-w", "--connect"),
)
JSON_RPC_INPUT = (
    b'{"jsonrpc":"2.0","method":"ping","id":1}\n'
    b'{"jsonrpc":"2.0","method":"ping","id":2}\n'
)
JSON_RPC_OUTPUT = (
    b'{"jsonrpc":"2.0","id":1,"result":{"fixture":true}}\n'
    b'{"jsonrpc":"2.0","id":2,"result":{"fixture":true}}\n'
)


@dc.dataclass(frozen=True, slots=True)
class LauncherInvocation:
    """Arguments and stdio for one real launcher process.

    Parameters
    ----------
    cwd : pathlib.Path
        Directory from which the agent invokes the client.
    arguments : tuple[str, ...], default=()
        Exact arguments supplied by an MCP client.
    stdin : bytes, default=b""
        MCP bytes sent before stdin EOF.
    timeout : float, default=10
        Maximum process duration before the test fails.
    """

    cwd: pathlib.Path
    arguments: tuple[str, ...] = ()
    stdin: bytes = b""
    timeout: float = 10


def _short_runtime_directory() -> pathlib.Path:
    """Return a short private ``codegraph`` runtime directory for the socket.

    The socket cannot live under the fixture root: a pytest ``tmp_path`` grows
    with the user name, ``TMPDIR`` and the xdist worker segment, and an
    over-long AF_UNIX path fails the engine's bind. The directory is removed
    when the worker exits.

    Returns
    -------
    pathlib.Path
        The runtime directory path, not yet created.
    """
    short_root = pathlib.Path(tempfile.mkdtemp(prefix="cgl-"))
    atexit.register(shutil.rmtree, short_root, ignore_errors=True)
    return short_root / "codegraph"


def create_launcher_harness(root: pathlib.Path) -> LauncherHarness:
    """Create isolated launcher paths and tripwire executables.

    Parameters
    ----------
    root : pathlib.Path
        Temporary directory owned by the current test.

    Returns
    -------
    LauncherHarness
        The isolated runtime paths and child environment.
    """
    home = root / "synthetic home"
    install_dir = root / "opt" / "codegraph" / "bin"
    # The engine owns its runtime directory and the socket inside it, with mode
    # 0750 and the shared group, exactly as ``RuntimeDirectory=codegraph`` and
    # ``RuntimeDirectoryMode=0750`` provision it on a real host.
    runtime = _short_runtime_directory()
    runtime.mkdir(parents=True, exist_ok=True)
    runtime.chmod(0o750)
    socket = runtime / "engine.sock"
    fake_bin = root / "fake-bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    systemctl_log = root / "systemctl.jsonl"
    event_log = root / "engine-events.jsonl"
    tripwire_log = root / "tripwire.jsonl"

    write_fake_systemctl(
        fake_bin,
        systemctl_log,
        options=FakeSystemctlOptions(),
    )
    launcher_path = install_test_launcher(
        root, fake_bin / "systemctl", install_dir, socket
    )
    install_engine_marker(install_dir)
    install_tripwires(home)

    base_environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_")
        and key not in {"BASH_ENV", "PYTHONPATH", TEST_CGROUP_ENV}
    }
    base_environment.update({
        "PATH": os.pathsep.join((
            str(fake_bin),
            str(home / ".bun/bin"),
            "/usr/bin",
            "/bin",
        )),
        "HOME": str(home),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "CODEGRAPH_ENGINE": "1",
        # The fixture's default marker lives in the dedicated engine user's
        # 0700 state directory, so an ordinary test user cannot stat it.
        # Keep the stand-in's marker inside this harness instead.
        "CODEGRAPH_FIXTURE_UNRESPONSIVE": str(root / "fixture-unresponsive"),
        "CODEGRAPH_TRIPWIRE_LOG": str(tripwire_log),
        FAKE_SYSTEMCTL_LOG_ENV: str(systemctl_log),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
        FAKE_SYSTEMCTL_RUNTIME_ENV: str(root / "runtime"),
    })
    if (test_cgroup := _root_cgroup_override()) is not None:
        base_environment[TEST_CGROUP_ENV] = test_cgroup
    return LauncherHarness(
        root=root,
        home=home,
        install_dir=install_dir,
        runtime=runtime,
        socket=socket,
        fake_bin=fake_bin,
        launcher_path=launcher_path,
        systemctl_log=systemctl_log,
        event_log=event_log,
        tripwire_log=tripwire_log,
        environment=base_environment,
    )


def _root_cgroup_override() -> str | None:
    """Select a synthetic service cgroup for workers that report only `/`.

    Returns
    -------
    str | None
        Synthetic non-root cgroup for root-only workers; otherwise ``None``.
    """
    try:
        lines = (
            pathlib.Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines()
        )
    except OSError:
        return TEST_CONTROL_GROUP
    unified = next((line[3:] for line in lines if line.startswith("0::")), None)
    return TEST_CONTROL_GROUP if not unified or unified == "/" else None


def launcher_environment(
    harness: LauncherHarness,
    overrides: cabc.Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a child environment with explicit test overrides applied.

    Parameters
    ----------
    harness : LauncherHarness
        Base paths and environment for the current test.
    overrides : Mapping[str, str] | None, default=None
        Environment variables applied after Git overrides have been removed.

    Returns
    -------
    dict[str, str]
        A new environment mapping suitable for a real launcher subprocess.
    """
    environment = dict(harness.environment)
    environment.update(overrides or {})
    return environment


def lody_repositories_root(harness: LauncherHarness) -> pathlib.Path:
    """Return the managed repository tree the launcher accepts.

    The engine runs as its own UID and reads only the shared Lody storage root,
    so the launcher refuses a workspace root outside ``<home>/.lody/repos``.

    Parameters
    ----------
    harness : LauncherHarness
        Harness whose synthetic home stands in for the owner's home.

    Returns
    -------
    pathlib.Path
        Directory beneath which fixture repositories must be created.
    """
    root = harness.home / ".lody" / "repos"
    root.mkdir(parents=True, exist_ok=True)
    return root


def lody_workspace_path(harness: LauncherHarness, name: str) -> pathlib.Path:
    """Return the path of one managed repository beneath the Lody tree.

    Parameters
    ----------
    harness : LauncherHarness
        Harness whose synthetic home stands in for the owner's home.
    name : str
        Repository directory name, which may contain spaces.

    Returns
    -------
    pathlib.Path
        Uncreated path beneath the managed repository tree.
    """
    return lody_repositories_root(harness) / name


def run_launcher(
    harness: LauncherHarness,
    invocation: LauncherInvocation,
    *,
    environment: cabc.Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run the installed guard as an executable and capture its byte streams.

    Parameters
    ----------
    harness : LauncherHarness
        Isolated runtime fixture.
    invocation : LauncherInvocation
        Working directory, argv and raw stdio for this process.
    environment : Mapping[str, str] | None, default=None
        Optional full environment override for adversarial environment tests.

    Returns
    -------
    subprocess.CompletedProcess[bytes]
        Exit status, stdout protocol bytes and stderr diagnostics.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed launcher argv.
        [str(harness.launcher_path), *invocation.arguments],
        cwd=invocation.cwd,
        env=dict(environment or harness.environment),
        input=invocation.stdin,
        capture_output=True,
        check=False,
        timeout=invocation.timeout,
    )


def read_engine_events(harness: LauncherHarness) -> list[dict[str, object]]:
    """Return parsed fixture events in append order.

    Returns
    -------
    list[dict[str, object]]
        Recorded engine start and attach events.
    """
    if not harness.event_log.exists():
        return []
    return [
        typ.cast("dict[str, object]", json.loads(line))
        for line in harness.event_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def wait_until(predicate: cabc.Callable[[], bool], *, timeout: float = 3) -> bool:
    """Poll a cheap process or event predicate for a bounded interval.

    Returns
    -------
    bool
        Whether the predicate became true before the timeout.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()
