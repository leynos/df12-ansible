"""Exercise the system role's vm.swappiness contract through real Ansible.

The role writes ``/etc/sysctl.d`` and calls ``ansible.posix.sysctl``, which
reads and may write the running kernel. An unprivileged harness can do neither
on the developer's host, so this suite deep-copies the production validation,
directory and persistence tasks into a disposable collection role and redirects
the two paths that leave ``tmp_path``: the drop-in directory and its file. The
production defaults and argument specification are copied verbatim.

What this proves is what Molecule cannot: the argument-spec boundary, the
role's own first-task gate, the exact bytes written for the default and both
inclusive bounds, and a zero-change second converge. The Rocky 10 scenario
proves the same drop-in inside a container and owns the root-owned path.

Live application is disabled for every run. With ``sysctl_set`` and ``reload``
false the module still reads the current value through ``sysctl -e -n``, but
neither this suite nor the rootless scenario proves that a managed host's
running kernel changes, or that the drop-in survives a reboot. Those are
operator checks documented in ``docs/users-guide.md``.

Run with::

    make test
"""

from __future__ import annotations

import copy
import shutil
import typing as typ
from pathlib import Path

import pytest
import yaml
from role_harness import (
    ArgumentErrorKind,
    FailedRoleResult,
    RoleHarness,
    RoleHarnessConfig,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
ROLE_TASKS = ROLE_DIR / "tasks/main.yml"
ROLE_DEFAULTS = ROLE_DIR / "defaults/main.yml"
ROLE_SPECS = ROLE_DIR / "meta/argument_specs.yml"

PRODUCTION_TASK_NAMES = (
    "Validate the vm.swappiness setting",
    "Create the sysctl drop-in directory",
    "Persist the vm.swappiness policy",
)
DEFAULT_SWAPPINESS = typ.cast(
    "int",
    yaml.safe_load(ROLE_DEFAULTS.read_text(encoding="utf-8"))["system_vm_swappiness"],
)
APPLY_DISABLED = {"system_vm_swappiness_apply": False}
# Every value a managed host may persist: the default plus both inclusive
# bounds. Zero is not "never swap", but it is the lowest accepted setting.
PERSISTED_VALUES = (0, DEFAULT_SWAPPINESS, 200)
# The expected argument-spec kind, or None when the role's own gate must fail.
REFUSED_VALUES = (
    pytest.param(-1, None, id="below-range"),
    pytest.param(201, None, id="above-range"),
    pytest.param(True, None, id="boolean"),
    pytest.param(1.5, "type", id="float"),
    pytest.param("10", None, id="string"),
)


def _sysctl_is_available() -> bool:
    """Return whether the persistence tasks can run on this host.

    Returns
    -------
    bool
        True when the ``sysctl`` executable exists and ``ansible.posix`` is
        installed in one of the roots the harness searches after its own.
    """
    roots = (
        Path.home() / ".ansible/collections",
        Path("/usr/share/ansible/collections"),
    )
    return shutil.which("sysctl") is not None and any(
        (root / "ansible_collections/ansible/posix/plugins/modules/sysctl.py").is_file()
        for root in roots
    )


requires_sysctl = pytest.mark.skipif(
    not _sysctl_is_available(),
    reason="the persistence tasks need sysctl and the ansible.posix collection",
)


def _production_tasks(
    dropin_directory: Path, sysctl_file: Path
) -> list[dict[str, object]]:
    """Return the production tasks with both absolute paths redirected.

    Returns
    -------
    list[dict[str, object]]
        Deep copies of the validation, directory and persistence tasks, in
        their production order, with the directory and ``sysctl_file`` pointed
        inside the test's temporary directory.

    Raises
    ------
    AssertionError
        If a production task the fixture depends on has been renamed or
        removed, which would let the fixture silently test nothing.
    """
    source = yaml.safe_load(ROLE_TASKS.read_text(encoding="utf-8"))
    tasks = [
        copy.deepcopy(task)
        for task in source
        if task.get("name") in PRODUCTION_TASK_NAMES
    ]
    if [task["name"] for task in tasks] != list(PRODUCTION_TASK_NAMES):
        msg = (
            "the fixture must execute every production task it claims to "
            f"exercise, in production order; got {[task['name'] for task in tasks]}"
        )
        raise AssertionError(msg)
    directory, sysctl = tasks[1], tasks[2]
    directory["ansible.builtin.file"]["path"] = str(dropin_directory)
    # The production task asks for root ownership, which an unprivileged run
    # cannot satisfy. Molecule covers the root-owned path; this suite proves
    # the content contract.
    directory["ansible.builtin.file"].pop("owner")
    directory["ansible.builtin.file"].pop("group")
    sysctl["ansible.posix.sysctl"]["sysctl_file"] = str(sysctl_file)
    return tasks


def _harness(tmp_path: Path) -> tuple[RoleHarness, Path]:
    """Write the disposable role and return it with the expected drop-in path.

    Returns
    -------
    tuple[RoleHarness, Path]
        The harness and the drop-in file the redirected tasks write.

    Notes
    -----
    Only the role name and the two redirected paths differ from production, so
    the contract under test is the one a managed host sees.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/system_fixture"
    (role / "tasks").mkdir(parents=True)
    (role / "defaults").mkdir()
    (role / "meta").mkdir()
    dropin_directory = tmp_path / "sysctl.d"
    sysctl_file = dropin_directory / "90-dev-env-swappiness.conf"
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump(_production_tasks(dropin_directory, sysctl_file)),
        encoding="utf-8",
    )
    for source, destination in (
        (ROLE_DEFAULTS, role / "defaults/main.yml"),
        (ROLE_SPECS, role / "meta/argument_specs.yml"),
    ):
        destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.system_fixture",
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )
    return harness, sysctl_file


@requires_sysctl
@pytest.mark.parametrize("swappiness", PERSISTED_VALUES)
def test_an_in_range_value_is_persisted_alone(tmp_path: Path, swappiness: int) -> None:
    """The default and both inclusive bounds each write exactly one line.

    Parameters
    ----------
    tmp_path : Path
        Isolated role, drop-in directory and runner state.
    swappiness : int
        The value to persist: the default, the lower bound or the upper bound.
    """
    harness, sysctl_file = _harness(tmp_path)

    result = harness.converge({"system_vm_swappiness": swappiness, **APPLY_DISABLED})

    assert result.is_successful(), result
    assert sysctl_file.read_text(encoding="utf-8").splitlines() == [
        f"vm.swappiness={swappiness}"
    ], "the drop-in must hold only the configured value, as systemd-sysctl reads it"


@requires_sysctl
def test_a_second_converge_changes_nothing(tmp_path: Path) -> None:
    """Re-applying the same value is idempotent, so repeated runs stay quiet."""
    harness, sysctl_file = _harness(tmp_path)
    # `bool` is an `int` subtype, so the literal infers `dict[str, int]`; the
    # harness takes the wider mapping of role variables.
    variables: dict[str, object] = {
        "system_vm_swappiness": DEFAULT_SWAPPINESS,
        **APPLY_DISABLED,
    }
    first = harness.converge(variables)
    assert first.is_successful(), first
    before = sysctl_file.read_bytes()

    harness.idempotence(variables)

    assert sysctl_file.read_bytes() == before, "the persisted bytes must not change"


@pytest.mark.parametrize(("swappiness", "spec_kind"), REFUSED_VALUES)
def test_a_refused_value_never_reaches_the_host(
    tmp_path: Path, swappiness: object, spec_kind: ArgumentErrorKind | None
) -> None:
    """A refused value fails before the role creates or writes anything.

    Parameters
    ----------
    tmp_path : Path
        Isolated role, drop-in directory and runner state.
    swappiness : object
        A value no managed host may persist. The integer, boolean and string
        cases pass the ``int`` option's own validation and then fail the role's
        gate; the float case fails that validation first.
    spec_kind : ArgumentErrorKind | None
        The argument-spec error the run must classify, or ``None`` when the
        role's own assertion must be the failing task.
    """
    harness, sysctl_file = _harness(tmp_path)
    variables = {"system_vm_swappiness": swappiness, **APPLY_DISABLED}

    if spec_kind is None:
        result = harness.converge(variables)
        assert isinstance(result, FailedRoleResult), result
        assert not result.argument_errors, (
            "this value must pass the argument spec so the role's gate is what "
            f"refuses it; got {result.argument_errors}"
        )
        assert result.failed_count > 0, "the validation task must fail the run"
    else:
        result = harness.expect_arg_spec_error(
            variables, variable="system_vm_swappiness", kind=spec_kind
        )

    assert not sysctl_file.parent.exists(), (
        "a refused run must not create the drop-in directory"
    )
    assert not sysctl_file.exists(), "a refused run must not write the drop-in"
