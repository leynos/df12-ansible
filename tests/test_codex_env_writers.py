"""Keep ``codex_cli_env`` the only writer of Codex's environment variables.

Codex ignores a top-level ``env`` table and warns about it, so no task may
write one. The tool-shell variables have one module; the compile-admission
hand-over keeps its own write, which restores earlier values, and names its
keys in the caller's settings rather than in a task.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

_ANSIBLE: typ.Final = REPO_ROOT / "ansible"
_WRITERS: typ.Final = ("df12.agent_configs.toml_file", "toml_file")


def _tasks(node: object) -> cabc.Iterator[dict[str, typ.Any]]:
    """Yield every mapping in a parsed YAML document."""
    if isinstance(node, dict):
        yield typ.cast("dict[str, typ.Any]", node)
        node = list(node.values())
    if isinstance(node, list):
        for item in node:
            yield from _tasks(item)


def _yaml_files() -> list[Path]:
    """Return the task and playbook files that can change a managed host."""
    return sorted(
        path
        for pattern in ("*.yml", "*.yaml")
        for path in _ANSIBLE.rglob(pattern)
        if not {"molecule", "tests", "vault"} & set(path.parts)
        and "vault" not in path.name
    )


def _codex_env_writes(document: object) -> list[str]:
    """Return the keys that ``toml_file`` tasks write for Codex's variables."""
    found = []
    for task in _tasks(document):
        for module in _WRITERS:
            arguments = task.get(module)
            if not isinstance(arguments, dict):
                continue
            if ".codex/config.toml" not in str(arguments.get("path")):
                continue
            key = str(arguments.get("key"))
            removes = arguments.get("state") == "absent"
            if key.startswith("shell_environment_policy.set") or (
                (key == "env" or key.startswith("env.")) and not removes
            ):
                found.append(key)
    return found


@pytest.mark.parametrize(
    "key",
    ["env", "env.{{ item.key }}", "shell_environment_policy.set.A"],
)
def test_the_guard_recognizes_a_writer(key: str) -> None:
    """The scan itself finds the shapes it exists to refuse.

    Parameters
    ----------
    key : str
        A key a regressing task might write.
    """
    task = {
        "df12.agent_configs.toml_file": {
            "path": "{{ ansible_env.HOME }}/.codex/config.toml",
            "key": key,
            "value": "1",
        }
    }

    assert _codex_env_writes([{"block": [task]}]) == [key]


def test_no_task_writes_codex_variables_with_toml_file() -> None:
    """Every role and playbook leaves Codex's variables to ``codex_cli_env``."""
    files = _yaml_files()
    offenders = {
        str(path.relative_to(REPO_ROOT)): keys
        for path in files
        if (keys := _codex_env_writes(yaml.safe_load(path.read_text("utf-8"))))
    }

    assert files, "the scan found nothing to read"
    assert not offenders, offenders
