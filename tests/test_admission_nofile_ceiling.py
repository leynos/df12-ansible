"""Execute the production ceiling assertion with controlled, isolated inputs.

The existing role harness runs the exact assertion task copied from the role.
Only the slurp results are synthetic; no host sysctl or manager is changed.
"""

from __future__ import annotations

import base64
import typing as typ

import pytest
import yaml
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

LIMIT_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/tasks/limits.yml"
)


@pytest.fixture
def ceiling_harness(tmp_path: Path) -> RoleHarness:
    """Run the real reachability assertion inside a temporary collection role."""
    tasks = typ.cast("list[dict[str, object]]", yaml.safe_load(LIMIT_TASKS.read_text()))
    assertion = next(
        task
        for task in tasks
        if task["name"] == "Require the requested limit to be reachable"
    )
    collections = tmp_path / "ansible_collections"
    task_dir = collections / "ceiling_tests/contracts/roles/nofile/tasks"
    task_dir.mkdir(parents=True)
    wrapper = [
        {
            "name": "Start without a refusal",
            "ansible.builtin.set_fact": {"ceiling_test_refused": False},
        },
        {
            "name": "Exercise the production ceiling assertion",
            "block": [assertion],
            "rescue": [
                {
                    "name": "Require a clear capacity diagnostic",
                    "ansible.builtin.assert": {
                        "that": [
                            "'Cannot grant admission_nofile_limit=' in ansible_failed_result.msg",
                            "ceiling_test_diagnostic in ansible_failed_result.msg",
                            "ceiling_test_assertion in ansible_failed_result.assertion",
                        ]
                    },
                },
                {
                    "name": "Record the refusal",
                    "ansible.builtin.set_fact": {"ceiling_test_refused": True},
                },
            ],
        },
        {
            "name": "Require the expected reachability outcome",
            "ansible.builtin.assert": {
                "that": ["ceiling_test_refused == ceiling_test_expect_refusal"]
            },
        },
    ]
    (task_dir / "main.yml").write_text(yaml.safe_dump(wrapper))
    return RoleHarness(
        tmp_path / "runner",
        "ceiling_tests.contracts.nofile",
        config=RoleHarnessConfig(repo_root=tmp_path, collections_path=collections),
    )


@pytest.mark.parametrize(
    "case",
    [
        (32768, 8192, 16384, True, "kernel ceiling is 8192"),
        (8192, 32768, 16384, True, "effective soft:hard limits 4096:8192"),
        (32768, 8192, 8192, False, ""),
        (8192, 32768, 8192, False, ""),
        ("unlimited", 8192, 16384, True, "kernel ceiling is 8192"),
    ],
    ids=[
        "kernel-refusal",
        "manager-refusal",
        "kernel-boundary",
        "manager-boundary",
        "unlimited-manager",
    ],
)
def test_each_descriptor_ceiling_is_enforced_independently(
    ceiling_harness: RoleHarness,
    case: tuple[int | str, int, int, bool, str],
) -> None:
    """Each ceiling refuses excess even when the other ceiling permits it."""
    manager_hard, kernel, requested, is_refused, diagnostic = case
    manager = f"Max open files            4096                 {manager_hard}                 files\n"
    result = ceiling_harness.converge({
        "admission_nofile_limit": requested,
        "admission_uid": {"stdout": "1000"},
        "admission_manager_limits": {
            "content": base64.b64encode(manager.encode()).decode()
        },
        "admission_kernel_nofile": {
            "content": base64.b64encode(str(kernel).encode()).decode()
        },
        "ceiling_test_expect_refusal": is_refused,
        "ceiling_test_diagnostic": diagnostic,
        "ceiling_test_assertion": (
            "admission_manager_nofile[1]"
            if diagnostic.startswith("effective")
            else "admission_kernel_nofile"
        ),
    })
    assert result.is_successful(), result
