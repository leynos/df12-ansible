"""Helpers for exercising the fake Bun executable used by Molecule tests.

The fixture prepares a runnable fake Bun command from the Molecule playbook.
Query helpers read the generated JSONL log without side effects, while helpers
whose names start with ``run_`` execute the fake command before querying it.
"""

import collections.abc as cabc
import json
import os
import pathlib
import subprocess
import sys
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake_bun(
    tmp_path: pathlib.Path,
) -> tuple[cabc.Callable[..., subprocess.CompletedProcess[str]], pathlib.Path]:
    """Extract and install the fake Bun script; return (invoker, log_path)."""
    script_content = fake_bun_script_content()
    script_path = tmp_path / "bun"
    log_path = tmp_path / "bun-commands.jsonl"
    global_dir = tmp_path / "global"
    bin_dir = tmp_path / "bin"
    try:
        script_path.write_text(script_content, encoding="utf-8")
        script_path.chmod(0o755)
        global_dir.mkdir()
        bin_dir.mkdir()
    except OSError as exc:
        msg = f"expected fake Bun fixture files under {tmp_path} to be writable"
        raise AssertionError(msg) from exc
    env = {
        **os.environ,
        "BUN_FAKE_LOG": str(log_path),
        "BUN_INSTALL_GLOBAL_DIR": str(global_dir),
        "BUN_INSTALL_BIN": str(bin_dir),
    }

    def invoke(*args: str) -> subprocess.CompletedProcess[str]:
        """Invoke the fake Bun executable with structured arguments."""
        return subprocess.run(
            [sys.executable, str(script_path), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    return invoke, log_path


def fake_bun_script_content() -> str:
    """Return the fake Bun script embedded in the Molecule converge playbook."""
    converge = (
        REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/converge.yml"
    )
    with converge.open() as f:
        play = yaml.safe_load(f)
    script_content = next(
        (
            t["ansible.builtin.copy"]["content"]
            for t in play[0]["pre_tasks"]
            if t.get("name") == "Install fake Bun executable"
        ),
        None,
    )
    if script_content is None:
        msg = (
            "converge.yml pre_tasks must contain a task named "
            "'Install fake Bun executable' with ansible.builtin.copy content"
        )
        raise RuntimeError(msg)
    return script_content


def find_bun_jsonl_entry(
    log_path: pathlib.Path,
    argv_predicate: cabc.Callable[[list[str]], bool],
) -> dict[str, object] | None:
    """Return the matching fake Bun JSONL entry without running a command."""
    entries = [json.loads(line) for line in log_path.read_text().splitlines()]
    return next((e for e in entries if argv_predicate(e["argv"])), None)


def run_fake_bun_and_get_jsonl_entry(
    invoke: cabc.Callable[..., subprocess.CompletedProcess[str]],
    log_path: pathlib.Path,
    cmd_args: cabc.Sequence[str],
    argv_predicate: cabc.Callable[[list[str]], bool],
) -> dict[str, object]:
    """Run fake Bun, parse the JSONL log, strip volatile keys, and return the matching entry."""
    result = invoke(*cmd_args)
    if result.returncode != 0:
        msg = (
            f"fake Bun command {tuple(cmd_args)!r} failed with return code "
            f"{result.returncode}: stdout={result.stdout!r} stderr={result.stderr!r}"
        )
        raise RuntimeError(msg)
    entry = find_bun_jsonl_entry(log_path, argv_predicate)
    if entry is None:
        msg = (
            f"fake Bun JSONL log {log_path} did not contain an entry matching "
            f"{tuple(cmd_args)!r}; entries={log_path.read_text().splitlines()!r}"
        )
        raise RuntimeError(msg)
    for key in ("PATH", "BUN_INSTALL_BIN", "BUN_INSTALL_GLOBAL_DIR"):
        entry.pop(key, None)
    return entry
