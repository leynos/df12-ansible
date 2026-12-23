"""Helpers for the Rust Glancer qualification suite.

The suite applies the role to a throwaway home directory, then runs a real
Claude Code process against that home. Every helper here keeps the run away
from the operator's own configuration: the home directory, the Ansible
temporary directories and the Cargo home all live under a caller-supplied
directory, and the only credential in the environment is a placeholder that no
service accepts.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - the qualification runs real commands
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = REPO_ROOT / "ansible/ansible_collections"
AGENT_CONFIGS = COLLECTIONS / "df12/agent_configs"
PACKAGING = COLLECTIONS / "df12/packaging"

# Never a credential: the stub accepts anything, and a real service would
# reject this value.
PLACEHOLDER_API_KEY = "sk-ant-placeholder-not-a-credential"

# What the language server says while it is still resolving a document's
# analysis route, and while it has not yet bound the document to an engine. Both
# are transient after a cold start.
TRANSIENT_MARKERS = ("still being resolved", "could not be associated")

LIB_RS = """\
/// Build a greeting.
pub fn greet(name: &str) -> String {
    format!("Hello, {name}!")
}
"""
MAIN_RS = """\
use qualification_fixture::greet;

fn main() {
    let message = greet("world");
    println!("{message}");
}
"""
CARGO_TOML = """\
[package]
name = "qualification_fixture"
version = "0.1.0"
edition = "2021"
"""

PLAYBOOK = """\
- hosts: localhost
  connection: local
  gather_facts: true
  gather_subset:
    - env
  roles:
    - role: df12.workstation.rust_glancer
"""


@dataclasses.dataclass(frozen=True, slots=True)
class ServerProcess:
    """A running Rust Glancer language server found in the process table.

    Attributes
    ----------
    pid : int
        The server's process ID.
    parent_command : str
        The command line of the process that started it.
    """

    pid: int
    parent_command: str


@dataclasses.dataclass(frozen=True, slots=True)
class RoleRun:
    """The outcome of one ansible-playbook run of the role.

    Attributes
    ----------
    returncode : int
        The exit status of ``ansible-playbook``.
    output : str
        Its standard output followed by its standard error.
    """

    returncode: int
    output: str

    @property
    def changed(self) -> int:
        """The recap's ``changed`` count, or -1 when there is no recap."""
        found = re.search(r"changed=(\d+)", self.output)
        return int(found.group(1)) if found else -1


def tool_path(name: str) -> str | None:
    """Find *name* on ``PATH``.

    Parameters
    ----------
    name : str
        The command to look for.

    Returns
    -------
    str | None
        The absolute path, or ``None`` when it is not installed.
    """
    return shutil.which(name)


def _require_tool(name: str) -> str:
    """Resolve *name* on ``PATH``, or raise ``FileNotFoundError``.

    Returns
    -------
    str
        The absolute path of the tool.

    Raises
    ------
    FileNotFoundError
        If the tool is not installed.
    """
    found = tool_path(name)
    if found is None:
        message = f"{name} is not on PATH"
        raise FileNotFoundError(message)
    return found


def _ansible_environment(home: Path) -> dict[str, str]:
    """Build the environment for ansible-playbook with all scratch under *home*.

    Returns
    -------
    dict[str, str]
        The environment.
    """
    return {
        **os.environ,
        "HOME": str(home),
        "ANSIBLE_COLLECTIONS_PATH": str(COLLECTIONS),
        "ANSIBLE_LIBRARY": (
            f"{AGENT_CONFIGS}/plugins/modules:{PACKAGING}/plugins/modules"
        ),
        "ANSIBLE_MODULE_UTILS": f"{AGENT_CONFIGS}/plugins/module_utils",
        "ANSIBLE_LOCAL_TEMP": str(home / ".ansible/tmp"),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_HOME": str(home / ".ansible"),
    }


def apply_role(
    home: Path, provider: str, extra_vars: cabc.Mapping[str, object] | None = None
) -> RoleRun:
    """Apply the role to *home* with the pinned release and real download.

    Parameters
    ----------
    home : Path
        The throwaway home directory the role manages.
    provider : str
        The ``rust_glancer_provider`` value.
    extra_vars : Mapping[str, object] | None
        Further role variables to set.

    Returns
    -------
    RoleRun
        The exit status and Ansible's own output.
    """
    playbook = home / "apply-role.yml"
    playbook.write_text(PLAYBOOK, encoding="utf-8")
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        [
            _require_tool("ansible-playbook"),
            "-i",
            "localhost,",
            "-e",
            json.dumps({**(extra_vars or {}), "rust_glancer_provider": provider}),
            str(playbook),
        ],
        env=_ansible_environment(home),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    return RoleRun(completed.returncode, completed.stdout + completed.stderr)


def write_workspace(directory: Path) -> Path:
    """Write the two-file Cargo package the lookups run against.

    Parameters
    ----------
    directory : Path
        Where to create the package.

    Returns
    -------
    Path
        The workspace root.
    """
    (directory / "src").mkdir(parents=True)
    (directory / "Cargo.toml").write_text(CARGO_TOML, encoding="utf-8")
    (directory / "src/lib.rs").write_text(LIB_RS, encoding="utf-8")
    (directory / "src/main.rs").write_text(MAIN_RS, encoding="utf-8")
    return directory


def claude_environment(home: Path, base_url: str) -> dict[str, str]:
    """Build the environment for a Claude Code process that cannot reach the real API.

    The operator's environment is not inherited: it could carry credentials, a
    configuration directory or a plugin directory that would change what the run
    proves.

    Parameters
    ----------
    home : Path
        The throwaway home directory.
    base_url : str
        The address of the stand-in model API.

    Returns
    -------
    dict[str, str]
        The environment, with the model API redirected to *base_url*.
    """
    path_dirs = [
        str(Path(found).parent)
        for name in ("claude", "cargo", "rustup")
        if (found := tool_path(name))
    ]
    return {
        "PATH": ":".join([*dict.fromkeys(path_dirs), "/usr/bin", "/bin"]),
        "HOME": str(home),
        "CARGO_HOME": str(home / ".cargo"),
        "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup")),
        "RUSTUP_TOOLCHAIN": os.environ.get("RUSTUP_TOOLCHAIN", "stable"),
        "ANTHROPIC_BASE_URL": base_url,
        "ANTHROPIC_API_KEY": PLACEHOLDER_API_KEY,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    }


def prepare_claude_home(home: Path) -> None:
    """Mark onboarding done, so a headless run starts without a dialogue.

    Parameters
    ----------
    home : Path
        The throwaway home directory.
    """
    (home / ".claude.json").write_text(
        json.dumps({"hasCompletedOnboarding": True, "theme": "dark"}),
        encoding="utf-8",
    )


def run_claude(
    workspace: Path, environment: cabc.Mapping[str, str], prompt: str
) -> subprocess.CompletedProcess[str]:
    """Run one fresh headless Claude Code process in *workspace*.

    No plugin-directory flag and no settings flag is passed: the process must
    find the language server only through the home directory's own settings.

    Parameters
    ----------
    workspace : Path
        The directory the lookups run in.
    environment : cabc.Mapping[str, str]
        The whole environment of the process.
    prompt : str
        The prompt passed to ``claude -p``.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished process.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        [
            _require_tool("claude"),
            "-p",
            prompt,
            "--permission-mode",
            "bypassPermissions",
            "--output-format",
            "json",
        ],
        cwd=workspace,
        env=dict(environment),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def _parent_pid(pid: int) -> int | None:
    """Read a process's parent from ``/proc/<pid>/stat``.

    The command name is the second field and may hold spaces, so the fields are
    counted from the closing parenthesis that ends it.

    Returns
    -------
    int | None
        The parent's process ID, or None when the record is gone or malformed.
    """
    record = _read_proc(pid, "stat").decode(errors="replace")
    fields = record.rpartition(")")[2].split()
    return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else None


def _read_proc(pid: int, name: str) -> bytes:
    """Read one ``/proc`` file, or nothing when the process has gone.

    Returns
    -------
    bytes
        The contents, empty when the process has gone.
    """
    try:
        return (Path("/proc") / str(pid) / name).read_bytes()
    except OSError:
        return b""


def _server_process(entry: Path, wanted: Path) -> ServerProcess | None:
    """Describe the ``/proc`` entry when it is a running ``wanted lsp``.

    Returns
    -------
    ServerProcess | None
        The server, or None for any other process.
    """
    pid = int(entry.name)
    try:
        exe = (entry / "exe").resolve()
    except OSError:
        return None
    if exe != wanted or _read_proc(pid, "cmdline").split(b"\0")[1:-1] != [b"lsp"]:
        return None
    parent = _parent_pid(pid)
    if parent is None:
        return None  # The process exited after its command line was read.
    command = _read_proc(parent, "cmdline").replace(b"\0", b" ")
    return ServerProcess(pid, command.decode(errors="replace"))


def server_processes(executable: Path) -> list[ServerProcess]:
    """List the live ``<executable> lsp`` processes, with their parents' commands.

    A process counts only when its executable, resolved through ``/proc``, is
    the installed file and its arguments are exactly ``lsp``, so a different
    binary, or this binary run for another purpose, is not mistaken for the
    server Claude Code started.

    Parameters
    ----------
    executable : Path
        The installed Rust Glancer executable.

    Returns
    -------
    list[ServerProcess]
        The matching processes.
    """
    wanted = executable.resolve()
    matches = (
        _server_process(entry, wanted)
        for entry in Path("/proc").iterdir()
        if entry.name.isdigit()
    )
    return [server for server in matches if server is not None]
