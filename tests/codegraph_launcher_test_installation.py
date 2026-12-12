"""Install isolated managed-launcher test fixtures and race gates.

Run the launcher contract suite with::

    uv run pytest tests/test_codegraph_launcher_*.py
"""

from __future__ import annotations

import dataclasses as dc
import grp
import os
import pathlib
import pwd
import shutil

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
LAUNCHER_PATH = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-mcp"
)
ENGINE_MARKER_NAME = ".engine-version"
ENGINE_VERSION = "0.21.0"
FAKE_CODEGRAPH_COMMAND = pathlib.Path(".bun/bin/codegraph-mcp")
FAKE_CODEGRAPH_BINARY = pathlib.Path(
    ".bun/install/global/node_modules/@astudioplus/codegraph-mcp/bin/codegraph-server-linux-x64"
)
SYSTEMCTL_GATE_STARTED_ENV = "CODEGRAPH_LAUNCHER_TEST_SYSTEMCTL_STARTED"
SYSTEMCTL_GATE_RELEASE_ENV = "CODEGRAPH_LAUNCHER_TEST_SYSTEMCTL_RELEASE"
SYSTEMCTL_GATE_DELEGATE_ENV = "CODEGRAPH_LAUNCHER_TEST_SYSTEMCTL_DELEGATE"
SYSTEMCTL_GATE_SNAPSHOT_ENV = "CODEGRAPH_LAUNCHER_TEST_SYSTEMCTL_SNAPSHOT"
TEST_CGROUP_ENV = "CODEGRAPH_LAUNCHER_TEST_CGROUP"
TEST_CONTROL_GROUP = "/agent-tools-test.slice/codegraph-daemon.service"
TRIPWIRE_SCRIPT = """#!/bin/sh
printf '%s\\n' "$0 $*" >> "$CODEGRAPH_TRIPWIRE_LOG"
exit 97
"""


@dc.dataclass(frozen=True, slots=True)
class FakeSystemctlGate:
    """Paths coordinating a paused fake systemd property query.

    Parameters
    ----------
    entered : pathlib.Path
        Marker created when the fake manager reaches its service query.
    release : pathlib.Path
        Marker that allows the fake manager to delegate and return.
    delegate : pathlib.Path
        Saved fake systemctl script that returns the configured unit data.
    snapshot : pathlib.Path
        Captured stdout, stderr and status returned after the query is released.
    """

    entered: pathlib.Path
    release: pathlib.Path
    delegate: pathlib.Path
    snapshot: pathlib.Path


@dc.dataclass(frozen=True, slots=True)
class LauncherHarness:
    """Paths and base environment for one isolated launcher invocation.

    Parameters
    ----------
    root : pathlib.Path
        Temporary test root containing the isolated home, runtime directory,
        socket and process logs.
    home : pathlib.Path
        Synthetic HOME used for upstream tripwires.
    install_dir : pathlib.Path
        Stand-in for the root-owned staged engine directory that holds the
        version marker the launcher verifies.
    runtime : pathlib.Path
        XDG runtime directory whose codegraph child is private and mode 0700.
    socket : pathlib.Path
        Managed Unix socket path selected by the launcher.
    fake_bin : pathlib.Path
        Directory containing the shared test fake systemctl executable.
    launcher_path : pathlib.Path
        Isolated launcher copy using the fixture's fixed systemctl executable.
    systemctl_log : pathlib.Path
        JSON-lines log of fake systemctl calls.
    event_log : pathlib.Path
        JSON-lines log written by the stand-in engine.
    tripwire_log : pathlib.Path
        File that records any accidental upstream launcher or native binary run.
    environment : dict[str, str]
        Clean base environment for child launcher and engine processes.
    """

    root: pathlib.Path
    home: pathlib.Path
    install_dir: pathlib.Path
    runtime: pathlib.Path
    socket: pathlib.Path
    fake_bin: pathlib.Path
    launcher_path: pathlib.Path
    systemctl_log: pathlib.Path
    event_log: pathlib.Path
    tripwire_log: pathlib.Path
    environment: dict[str, str]


def install_engine_marker(install_dir: pathlib.Path) -> None:
    """Install the staged version marker required by the managed client.

    The marker sits beside the staged engine under the install directory, not
    in a user's home, because the engine runs as a different UID.

    Parameters
    ----------
    install_dir : pathlib.Path
        Stand-in staged engine directory.
    """
    marker = install_dir / ENGINE_MARKER_NAME
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{ENGINE_VERSION}\n", encoding="ascii")


def install_test_launcher(
    root: pathlib.Path,
    systemctl: pathlib.Path,
    install_dir: pathlib.Path,
    socket: pathlib.Path,
) -> pathlib.Path:
    """Copy the launcher with the fixture's fixed systemctl path.

    The copy fails with ``AssertionError`` if the production modules no longer
    declare the fixed values this fixture substitutes.

    Parameters
    ----------
    root : pathlib.Path
        Temporary test directory for the isolated installation.
    systemctl : pathlib.Path
        Absolute path to the deterministic fake systemctl executable.
    install_dir : pathlib.Path
        Staged engine directory the copied launcher must verify.
    socket : pathlib.Path
        Fixed socket path the copied launcher must connect to.

    Returns
    -------
    pathlib.Path
        Executable path to the isolated launcher copy.
    """
    launcher_directory = root / "managed-launcher"
    launcher_directory.mkdir()
    launcher_path = launcher_directory / "codegraph-mcp"
    shutil.copy2(LAUNCHER_PATH, launcher_path)
    shutil.copytree(
        LAUNCHER_PATH.parent / "codegraph_mcp",
        launcher_directory / "codegraph_mcp",
    )
    _substitute_constants(launcher_directory, systemctl, install_dir, socket)
    return launcher_path


def _substitutions(
    systemctl: pathlib.Path, install_dir: pathlib.Path, socket: pathlib.Path
) -> dict[str, dict[str, str]]:
    """Return each module's production text and the fixture stand-in.

    Returns
    -------
    dict[str, dict[str, str]]
        Module file name to ``{production text: fixture text}``.
    """
    return {
        "managed_engine.py": {
            'SYSTEMCTL_PATH = pathlib.Path("/usr/bin/systemctl")': (
                f"SYSTEMCTL_PATH = pathlib.Path({str(systemctl)!r})"
            ),
            # The fixed query environment would also drop the variables that
            # tell the fake systemctl where to log, what to report, and when to
            # pause; only those fixture variables are passed through.
            'return {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}': (
                'return {"PATH": "/usr/bin:/bin", "LC_ALL": "C", **{key: value '
                "for key, value in os.environ.items() "
                "if key.startswith(('AGENT_TOOLS_FAKE_', "
                "'CODEGRAPH_LAUNCHER_TEST_'))}}"
            ),
            # A container worker can expose only cgroup `/`; the test copy can
            # model a private service cgroup, while production must continue to
            # reject that root.
            (
                "    try:\n"
                "        lines = (\n"
                "            pathlib.Path("
                'f"/proc/{pid}/cgroup").read_text('
                'encoding="ascii").splitlines()\n'
                "        )"
            ): (
                f"    test_cgroup = os.environ.get({TEST_CGROUP_ENV!r})\n"
                "    if test_cgroup is not None:\n"
                "        return test_cgroup\n"
                "    try:\n"
                "        lines = (\n"
                "            pathlib.Path("
                'f"/proc/{pid}/cgroup").read_text('
                'encoding="ascii").splitlines()\n'
                "        )"
            ),
        },
        # The production launcher reads the owner's home from the password
        # database so a caller cannot redirect it through ``HOME``. The fixture
        # home is synthetic, so the copy reads ``HOME`` instead.
        "lody_tree.py": {
            "return pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)": (
                'return pathlib.Path(os.environ["HOME"])'
            ),
        },
        "common.py": {
            'ENGINE_USER = "codegraph"': f"ENGINE_USER = {_current_user()!r}",
            'ENGINE_GROUP = "lody"': f"ENGINE_GROUP = {_current_group()!r}",
            'ENGINE_SOCKET = "/run/codegraph/cg-engine.sock"': (
                f"ENGINE_SOCKET = {str(socket)!r}"
            ),
            'ENGINE_INSTALL_DIR = "/opt/codegraph/bin"': (
                f"ENGINE_INSTALL_DIR = {str(install_dir)!r}"
            ),
        },
    }


def _substitute_constants(
    launcher_directory: pathlib.Path,
    systemctl: pathlib.Path,
    install_dir: pathlib.Path,
    socket: pathlib.Path,
) -> None:
    """Point the copied launcher at fixture-local fixed values.

    The production launcher deliberately hard-codes one system user, one socket
    and one staged directory. A test process cannot create those, so the copy
    keeps the code identical but substitutes the fixed values with paths, a
    home and an identity the test user already owns. Substituting the identity
    as well keeps ``pwd``/``grp`` lookups real, so the ownership checks still
    run.

    Raises
    ------
    AssertionError
        If a production constant is missing from the module that declares it.
    """
    for module_name, module_replacements in _substitutions(
        systemctl, install_dir, socket
    ).items():
        module = launcher_directory / "codegraph_mcp" / module_name
        source = module.read_text(encoding="utf-8")
        for production_text, fixture_text in module_replacements.items():
            if production_text not in source:
                message = f"launcher must declare its fixed value {production_text!r}"
                raise AssertionError(message)
            source = source.replace(production_text, fixture_text, 1)
        module.write_text(source, encoding="utf-8")


def _current_user() -> str:
    """Return the account name the fixture launcher should treat as the engine.

    Returns
    -------
    str
        Name of the account running the test process.
    """
    return pwd.getpwuid(os.getuid()).pw_name


def _current_group() -> str:
    """Return a group the test account belongs to, usable as the shared group.

    Returns
    -------
    str
        Name of the test account's primary group.
    """
    return grp.getgrgid(os.getgid()).gr_name


def install_tripwires(home: pathlib.Path) -> None:
    """Install recording stand-ins at both upstream execution paths."""
    for relative_path in (FAKE_CODEGRAPH_COMMAND, FAKE_CODEGRAPH_BINARY):
        tripwire = home / relative_path
        tripwire.parent.mkdir(parents=True, exist_ok=True)
        tripwire.write_text(TRIPWIRE_SCRIPT, encoding="utf-8")
        tripwire.chmod(0o755)


def pause_fake_systemctl(harness: LauncherHarness) -> FakeSystemctlGate:
    """Pause the fake unit-property query until its release marker appears.

    Returns
    -------
    FakeSystemctlGate
        The entry and release markers and the saved configured delegate.
    """
    systemctl = harness.fake_bin / "systemctl"
    delegate = harness.fake_bin / "systemctl-delegate.py"
    delegate.write_text(systemctl.read_text(encoding="utf-8"), encoding="utf-8")
    entered = harness.root / "systemctl-entered"
    release = harness.root / "systemctl-release"
    snapshot = harness.root / "systemctl-snapshot.json"
    release_environment = SYSTEMCTL_GATE_RELEASE_ENV
    systemctl.write_text(
        "#!/usr/bin/python3\n"
        "import json\n"
        "import os\n"
        "import pathlib\n"
        "import subprocess\n"
        "import sys\n"
        "import time\n"
        "captured = subprocess.run([sys.executable, "
        f"os.environ[{SYSTEMCTL_GATE_DELEGATE_ENV!r}], *sys.argv[1:]], "
        "capture_output=True, check=False)\n"
        "payload = {'returncode': captured.returncode, "
        "'stdout': captured.stdout.hex(), 'stderr': captured.stderr.hex()}\n"
        f"pathlib.Path(os.environ[{SYSTEMCTL_GATE_SNAPSHOT_ENV!r}]).write_text("
        "json.dumps(payload), encoding='ascii')\n"
        f"pathlib.Path(os.environ[{SYSTEMCTL_GATE_STARTED_ENV!r}]).touch()\n"
        f"while not pathlib.Path(os.environ[{release_environment!r}]).exists():\n"
        "    time.sleep(0.01)\n"
        "sys.stdout.buffer.write(bytes.fromhex(payload['stdout']))\n"
        "sys.stderr.buffer.write(bytes.fromhex(payload['stderr']))\n"
        "raise SystemExit(payload['returncode'])\n",
        encoding="utf-8",
    )
    systemctl.chmod(0o755)
    return FakeSystemctlGate(
        entered=entered, release=release, delegate=delegate, snapshot=snapshot
    )
