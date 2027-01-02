"""Shared set-up for the ``df12.buildlimits.handover`` role tests.

The role runs locally through the repository's role harness against files in
a temporary home, which is everything it touches. A recorder stands in for
``systemctl`` so no test reloads a real user manager; each call appends its
arguments and ``XDG_RUNTIME_DIR`` to a log beside it.
"""

from __future__ import annotations

import json
import typing as typ

from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

ROLE = "df12.buildlimits.handover"
NOTDEADYET = "/home/dev/.local/bin/notdeadyet"


def make_harness(tmp_path: Path, tasks_from: str | None = None) -> RoleHarness:
    """Run the handover role, or one of its task files, from the collections.

    Returns
    -------
    RoleHarness
        A harness rooted in the test's temporary directory.
    """
    config = RoleHarnessConfig(
        collections_path=REPO_ROOT / "ansible/ansible_collections",
        # As ``ansible/ansible.cfg`` sets it for every deployment. Without it
        # a templated value stays text and the typed writes go untested.
        extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
        tasks_from=tasks_from,
    )
    return RoleHarness(tmp_path / "runner", ROLE, config=config)


def seed_home(tmp_path: Path) -> Path:
    """Give a home the settings that the sccache role leaves behind.

    Returns
    -------
    Path
        The home, with Cargo and Claude settings and a ``systemctl`` recorder.
    """
    home = tmp_path / "home"
    (home / ".cargo").mkdir(parents=True)
    (home / ".cargo/config.toml").write_text(
        f'[build]\nrustc-wrapper = "{NOTDEADYET}"\njobs = 4\n', encoding="utf-8"
    )
    (home / ".claude").mkdir()
    (home / ".claude/settings.json").write_text(
        json.dumps({"env": {"RUSTC_WRAPPER": NOTDEADYET, "SCCACHE_DIR": "/c"}}),
        encoding="utf-8",
    )
    write_systemctl(home, exit_status=0)
    return home


def write_systemctl(home: Path, *, exit_status: int) -> None:
    """Install a ``systemctl`` recorder that logs each call and exits as told.

    Parameters
    ----------
    home : Path
        The test home; the recorder is written to ``bin/systemctl`` in it.
    exit_status : int
        The status every call exits with: ``0`` makes the reload succeed and
        any other value makes it fail.
    """
    recorder = home / "bin/systemctl"
    recorder.parent.mkdir(exist_ok=True)
    recorder.write_text(
        "#!/bin/sh\n"
        'printf \'%s %s\\n\' "$*" "$XDG_RUNTIME_DIR" >> "$0.log"\n'
        f"exit {exit_status}\n",
        encoding="utf-8",
    )
    recorder.chmod(0o755)


def recorded_reloads(home: Path) -> list[str]:
    """Return the recorded user-manager reloads, oldest first.

    Returns
    -------
    list[str]
        One ``arguments XDG_RUNTIME_DIR`` line per call.
    """
    log = home / "bin/systemctl.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def handover_vars(home: Path, state: str = "present") -> dict[str, object]:
    """Build role variables for a Cargo configuration and Claude settings.

    Returns
    -------
    dict[str, object]
        The role variables.
    """
    adapter = str(home / ".local/bin/build-limits-rustc")
    rustdoc = str(home / ".local/bin/build-limits-rustdoc")
    return {
        "handover_state": state,
        "handover_systemctl": str(home / "bin/systemctl"),
        "handover_record": str(home / ".local/state/handover.json"),
        "handover_settings": [
            {
                "path": str(home / ".cargo/config.toml"),
                "format": "toml",
                "key": "build.rustc-wrapper",
                "value": adapter,
                "replaceable": [NOTDEADYET],
            },
            {
                "path": str(home / ".cargo/config.toml"),
                "format": "toml",
                "key": "build.rustdoc",
                "value": rustdoc,
            },
            {
                "path": str(home / ".claude/settings.json"),
                "format": "json",
                "key": "env.RUSTC_WRAPPER",
                "value": adapter,
                "replaceable": [NOTDEADYET],
            },
        ],
        "handover_environment": {"RUSTC_WRAPPER": adapter},
        "handover_environment_files": [
            {
                "path": str(home / ".config/environment.d/60-x.conf"),
                "format": "environment_d",
            },
            {"path": str(home / ".bashrc.d/60-x"), "format": "shell"},
        ],
    }
