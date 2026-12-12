"""Behaviour tests for the handover role's user-manager reload.

The user manager reads environment.d only when it reloads, so a reload that
fails must still be owed on the next run, even though that run writes no
file. A recorder stands in for ``systemctl`` throughout.
"""

from __future__ import annotations

import os
import typing as typ

import pytest
import yaml
from conftest import REPO_ROOT
from handover_role_support import (
    handover_vars,
    make_harness,
    recorded_reloads,
    seed_home,
    write_systemctl,
)
from role_harness import FailedRoleResult, RoleHarness, SuccessfulRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def harness(tmp_path: Path) -> RoleHarness:
    """Run the handover role from the repository's collections."""
    return make_harness(tmp_path)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Give a home the settings that the sccache role leaves behind."""
    return seed_home(tmp_path)


def _marker(home: Path) -> Path:
    """Return the default reload marker beside the test's handover record."""
    return home / ".local/state/handover-reload-pending"


def test_the_default_systemctl_is_used_for_the_reload(
    harness: RoleHarness, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset ``handover_systemctl`` reaches the reload through ``PATH``."""
    variables = handover_vars(home)
    del variables["handover_systemctl"]
    monkeypatch.setenv("PATH", f"{home / 'bin'}{os.pathsep}{os.environ['PATH']}")
    result = harness.converge(variables)
    assert isinstance(result, SuccessfulRoleResult), result
    expected = f"--user daemon-reload /run/user/{os.getuid()}"
    assert recorded_reloads(home) == [expected], (
        "the default systemctl performed the reload"
    )
    assert not _marker(home).exists(), "a successful reload clears the marker"


def test_a_failed_reload_is_retried_by_the_next_run(
    harness: RoleHarness, home: Path
) -> None:
    """A reload that fails stays owed until a later run's reload succeeds."""
    write_systemctl(home, exit_status=1)
    failed = harness.converge(handover_vars(home))
    assert isinstance(failed, FailedRoleResult), failed
    assert len(recorded_reloads(home)) == 1, "the first run attempted the reload"

    write_systemctl(home, exit_status=0)
    retried = harness.converge(handover_vars(home))
    assert isinstance(retried, SuccessfulRoleResult), retried
    assert len(recorded_reloads(home)) == 2, "the next run retried the reload"
    assert not _marker(home).exists(), "the successful retry cleared the marker"

    settled = harness.idempotence(handover_vars(home))
    assert isinstance(settled, SuccessfulRoleResult), settled
    assert len(recorded_reloads(home)) == 2, "nothing owed means no further reload"


def test_the_reload_is_owed_before_any_environment_d_change() -> None:
    """The marker is written before the files change, so a failed write keeps it."""
    tasks_file = (
        REPO_ROOT
        / "ansible/ansible_collections/df12/buildlimits/roles/handover/tasks/main.yml"
    )
    names = [task["name"] for task in yaml.safe_load(tasks_file.read_text("utf-8"))]
    marker = names.index("Record that the user manager needs a reload")
    for mutation in (
        "Write the role-owned environment files",
        "Remove the role-owned environment files",
    ):
        assert marker < names.index(mutation), f"the marker precedes {mutation!r}"
    assert names.index("Clear the reload marker once the reload has succeeded") > (
        names.index("Reload the user manager after an environment.d change")
    ), "only a completed reload clears the marker"
