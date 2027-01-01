"""Keep ``codex_cli_env`` the only writer of Codex's environment variables.

Codex ignores a top-level ``env`` table and warns about it, so no task,
template or module may write one. The tool-shell variables have one module.
The compile-admission hand-over keeps its own write of the keys its caller
names, and its role test covers what it may restore. The checks that read
the tree are in ``codex_env_scan``.
"""

from __future__ import annotations

import tomllib
import typing as typ

import codex_env_scan as scan
import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_env
from ansible_module_runner import run_module
from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    from pathlib import Path

_CONFIG: typ.Final = "{{ ansible_env.HOME }}/.codex/config.toml"
# One planted regression for each class of writer: the task, then any role
# files it needs. Each must be caught, so the scan cannot pass vacuously.
_PLANTED: typ.Final = {
    "toml_file": (
        {"toml_file": {"path": _CONFIG, "key": "env.A", "value": "1"}},
        {},
    ),
    "policy-key": (
        {
            "df12.agent_configs.toml_file": {
                "path": _CONFIG,
                "key": "shell_environment_policy.set.A",
                "value": "1",
            }
        },
        {},
    ),
    "path-and-key-from-defaults": (
        {"toml_file": {"path": "{{ role_path }}", "key": "{{ role_key }}"}},
        {"defaults/main.yml": "role_path: /h/.codex/config.toml\nrole_key: env.A\n"},
    ),
    "key-from-a-loop": (
        {
            "toml_file": {"path": _CONFIG, "key": "{{ item.key }}"},
            "loop": [{"key": "env.A"}],
        },
        {},
    ),
    "path-and-key-from-a-loop-item": (
        {
            "toml_file": {"path": "{{ item.file }}", "key": "{{ item.setting }}"},
            "loop": [{"file": _CONFIG, "setting": "env.A"}],
        },
        {},
    ),
    "path-from-task-vars": (
        {
            "toml_file": {"path": "{{ target }}", "key": "env.A"},
            "vars": {"target": _CONFIG},
        },
        {},
    ),
    "key-that-cannot-be-told": (
        {"toml_file": {"path": _CONFIG, "key": "{{ somewhere_else }}"}},
        {},
    ),
    "lineinfile": (
        {"ansible.builtin.lineinfile": {"path": _CONFIG, "line": "[env]"}},
        {},
    ),
    "blockinfile": (
        {"blockinfile": {"path": _CONFIG, "block": "[env]\nA = '1'\n"}},
        {},
    ),
    "copy": (
        {"copy": {"dest": _CONFIG, "content": "env.A = '1'\n"}},
        {},
    ),
    "template": (
        {"ansible.builtin.template": {"src": "codex.toml.j2", "dest": _CONFIG}},
        {"templates/codex.toml.j2": "[env]\nA = '{{ a }}'\n"},
    ),
    "ini_file": (
        {"community.general.ini_file": {"path": _CONFIG, "section": "env"}},
        {},
    ),
    "shell": (
        {"ansible.builtin.shell": "printf '[env]' >> ~/.codex/config.toml"},
        {},
    ),
}


@pytest.mark.parametrize("planted", _PLANTED)
def test_the_guard_catches_each_class_of_writer(tmp_path: Path, planted: str) -> None:
    """A planted regression of every class is reported.

    Parameters
    ----------
    tmp_path : Path
        Stands in for an ``ansible`` tree holding one role.
    planted : str
        The class of writer planted.
    """
    task, files = _PLANTED[planted]
    role = tmp_path / "roles/planted"
    for name, text in {"tasks/main.yml": yaml.safe_dump([task]), **files}.items():
        path = role / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    offenders = scan.task_offenders(tmp_path)

    assert offenders, f"{planted} was not caught"


@pytest.mark.parametrize(
    "source",
    [
        'document["env"] = {}\n',
        'data.setdefault("env", {})[name] = value\n',
        'tree["env"] = {}\n',
        'settings.root.setdefault("env", {})\n',
        'BLOCK = "[env]\\n"\n',
        'document["env", "RUSTC_WRAPPER"] = value\n',
        'tree.root["env",\n    name] = value\n',
    ],
)
def test_the_guard_catches_module_code(tmp_path: Path, source: str) -> None:
    """A plugin that builds the table itself is reported.

    Parameters
    ----------
    tmp_path : Path
        Stands in for an ``ansible`` tree holding one plugin.
    source : str
        The planted code.
    """
    plugin = tmp_path / "plugins/modules/planted.py"
    plugin.parent.mkdir(parents=True)
    plugin.write_text(source, encoding="utf-8")

    offenders = scan.code_offenders(tmp_path)

    assert offenders, source


@pytest.mark.parametrize(
    "source",
    [
        'if document["env", "RUSTC_WRAPPER"] == value:\n    pass\n',
        'document["environment", "RUSTC_WRAPPER"] = value\n',
        'found = document["env", name]\n',
    ],
)
def test_the_guard_leaves_near_misses_alone(tmp_path: Path, source: str) -> None:
    """Reading the table, or writing one with a longer name, is not reported.

    Parameters
    ----------
    tmp_path : Path
        Stands in for an ``ansible`` tree holding one plugin.
    source : str
        Harmless code.
    """
    plugin = tmp_path / "plugins/modules/harmless.py"
    plugin.parent.mkdir(parents=True)
    plugin.write_text(source, encoding="utf-8")

    assert scan.code_offenders(tmp_path) == [], source


@pytest.mark.parametrize(
    "where",
    [
        "other/plugins/modules/codex_cli_env.py",
        "other/agent_configs/plugins/modules/codex_cli_env.py",
    ],
)
def test_the_exemption_is_for_one_module_not_for_its_name(
    tmp_path: Path, where: str
) -> None:
    """Another plugin called ``codex_cli_env.py`` is still reported.

    Parameters
    ----------
    tmp_path : Path
        Stands in for an ``ansible`` tree holding one plugin.
    where : str
        A path that shares the exempt module's name or its last directories.
    """
    plugin = tmp_path / where
    plugin.parent.mkdir(parents=True)
    plugin.write_text('document["env"] = {}\n', encoding="utf-8")

    assert scan.code_offenders(tmp_path) == [str(plugin)], "not the exempt module"


def test_the_text_check_catches_a_planted_writer(tmp_path: Path) -> None:
    """The check over raw text sees a writer that YAML parsing would miss.

    Parameters
    ----------
    tmp_path : Path
        Stands in for an ``ansible`` tree holding one file.
    """
    (tmp_path / "tasks.yml").write_text(
        "- name: Write\n  toml_file:\n    path: ~/.codex/config.toml\n    key: env.A\n",
        encoding="utf-8",
    )

    offenders = scan.text_offenders(tmp_path)

    assert offenders, "the planted text was not caught"


def test_nothing_else_writes_codex_variables() -> None:
    """Every role, template and plugin leaves them to ``codex_cli_env``.

    What this cannot see: a table built as part of a larger mapping literal or
    under a key held in a variable; paths or keys supplied by inventory, extra variables,
    facts or ``include_vars``; values built by Jinja expressions beyond a
    variable's own name or a literal loop; writes made by programs a task runs
    without naming the file and the table; and code that assembles the path or
    the table name at run time.
    """
    root = REPO_ROOT / "ansible"

    offenders = (
        scan.task_offenders(root)
        + scan.code_offenders(root)
        + scan.text_offenders(root)
    )

    assert scan.scanned_files(root), "the scan found nothing to read"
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
