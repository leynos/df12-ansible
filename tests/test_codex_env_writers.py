"""Keep ``codex_cli_env`` the only writer of Codex's environment variables.

Codex ignores a top-level ``env`` table and warns about it, so no task may
write one. The tool-shell variables have one module; the compile-admission
hand-over keeps its own write, which restores earlier values, and names its
keys in the caller's settings rather than in a task.
"""

from __future__ import annotations

import tomllib
import typing as typ

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_env
from ansible_module_runner import run_module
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
            legacy = key.split(".", maxsplit=1)[0] == "env" and not removes
            if legacy or key.startswith("shell_environment_policy.set"):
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

    found = _codex_env_writes([{"block": [task]}])

    assert found == [key], found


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


def test_the_users_guide_example_runs_as_published(tmp_path: Path) -> None:
    """The documented task is accepted by the module and writes its variable.

    Parameters
    ----------
    tmp_path : Path
        Stands in for the owner's Codex configuration directory.
    """
    guide = (REPO_ROOT / "docs/users-guide.md").read_text(encoding="utf-8")
    marker = "<!-- tested-example: codex-cli-env-variables -->\n```yaml\n"
    assert guide.count(marker) == 1, "the example must be marked exactly once"
    example = guide.split(marker)[1].split("\n```\n")[0]
    (task,) = yaml.safe_load(example)
    arguments = task["df12.agent_configs.codex_cli_env"]

    config = tmp_path / "config.toml"

    result = run_module(codex_cli_env, {**arguments, "path": str(config)})

    written = tomllib.loads(config.read_text(encoding="utf-8"))
    policy = written["shell_environment_policy"]["set"]
    assert policy == arguments["variables"], written

    assert result["changed"] is True, result
    assert result["names"] == sorted(arguments["variables"]), result
