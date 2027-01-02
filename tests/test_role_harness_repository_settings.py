"""The harness runs a role with the settings a host runs it with."""

from __future__ import annotations

import typing as typ

import yaml
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path


def test_a_role_runs_with_native_jinja_types(tmp_path: Path) -> None:
    """``ansible/ansible.cfg`` sets them, so an empty template is ``None``."""
    role = (
        tmp_path / "ansible_collections/dev_env_rocky_tests/role_harness/roles/native"
    )
    (role / "tasks").mkdir(parents=True)
    tasks = [
        {
            "ansible.builtin.assert": {"that": "value | type_debug == 'NoneType'"},
            "vars": {"value": "{% if false %}never{% endif %}"},
        }
    ]
    (role / "tasks/main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.native",
        config=RoleHarnessConfig(collections_path=tmp_path, repo_root=tmp_path),
    )

    result = harness.converge({})

    assert result.is_successful(), result
