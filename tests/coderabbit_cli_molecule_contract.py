"""Scenario facts and task-sweep helpers for the coderabbit_cli Molecule suite.

The verification play is large because it covers the happy path, the
installer's executable guard, the auth task's ``creates`` guard, the two
installer failure modes, and a rejected API key. Its contracts are split
across ``test_coderabbit_cli_role_molecule.py`` (scenario wiring and the happy
path) and ``test_coderabbit_cli_role_molecule_edges.py`` (partial state and
failures), which both read the scenario through the helpers here.

Constants
---------
MOLECULE_DIR, VERIFY_PLAYBOOK, CONVERGE_PLAYBOOK
    Paths to the scenario and its verify/converge playbooks.

FIXTURE_RELEASE_URL, FIXTURE_TOKEN, FIXTURE_VERSION_OUTPUT, REJECTED_API_KEY
    Fixture values the scenario pins. The release root is a ``file://`` tree
    built by ``prepare.yml``, so the scenario never reaches the network. The
    rejected key is the credential that tree's fixture binary refuses, which
    is the only way to provoke the role's authentication failure.

FIXTURE_ROLE_VARS, UNAUTHENTICATED_ROLE_VARS, REJECTED_KEY_ROLE_VARS,
ROLE_APPLICATION_VARS
    The overrides each role application supplies, keyed by task name. The
    suite asserts ``ROLE_APPLICATION_VARS`` exhaustively, so adding,
    removing, or re-pointing an application is a deliberate edit there.

EXPECTED_FAILURE_PLAN
    Each expected-failure release root paired with the failure its block must
    report, keyed by the play variable naming the root.

INSTALL_FAILURE_FRAGMENT, AUTH_FAILURE_FRAGMENT
    The reported-message fragments that tell an installer failure apart from
    an authentication failure. The two sentinel families share a shape, so
    these are what keep each contract reading its own blocks.
"""

from pathlib import Path

from coderabbit_cli_test_utils import REPO_ROOT
from test_yaml_task_utils import (
    YamlTask,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_tasks,
    play_tasks,
    task_module,
)

MOLECULE_DIR = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/coderabbit_cli/molecule/rocky10"
)
VERIFY_PLAYBOOK = MOLECULE_DIR / "verify.yml"
CONVERGE_PLAYBOOK = MOLECULE_DIR / "converge.yml"

# The scenario's fixture values. The release root is a file:// fixture built by
# prepare.yml, so the scenario never reaches the network.
FIXTURE_RELEASE_URL = "file:///tmp/coderabbit-releases"
# ruff: ignore[hardcoded-password-string] - scenario fixture value, not a real credential.
FIXTURE_TOKEN = "molecule-coderabbit-token"
FIXTURE_VERSION_OUTPUT = "coderabbit 0.0.0-molecule"
# The credential the fixture binary rejects with status 86. ``prepare.yml``
# embeds the same value, so a rename on either side fails the pinning test
# rather than silently turning the rejection case into a second happy path.
REJECTED_API_KEY = "molecule-rejected-token"

# The fragments the role reports when each family of sentinel fails. Both
# families wrap their cause in a single ``fail`` message, so an assertion
# matching only the shared opening would accept the other family's failure.
INSTALL_FAILURE_FRAGMENT = "CodeRabbit CLI installation failed"
AUTH_FAILURE_FRAGMENT = "CodeRabbit CLI authentication failed"
# The status the fixture binary exits with when it rejects a key. The role's
# rescue interpolates it into the reported message, which is what distinguishes
# a rejection from a login that never ran.
REJECTED_KEY_RETURN_CODE = 86

# The release roots the expected-failure blocks install from, and the failure
# each one must produce. The two roots are distinct fixtures: the broken root
# names a version whose archive does not exist, so the download fails, while the
# blank-version root publishes an empty version, so the installer rejects the
# metadata it fetched. Each fragment names the whole reason the installer
# appends after "CodeRabbit CLI installation failed: "; a shorter one would also
# match the neighbouring `download HTTP error` and `download timed out` reasons,
# so it would not identify this root. Keying the plan by the play variable keeps
# a test from asserting the wrong failure against the wrong root.
EXPECTED_FAILURE_PLAN: dict[str, str] = {
    "verify_broken_release_root": "download filesystem error",
    "verify_blank_version_release_root": "Failed to fetch version information",
}

# The role overrides each cluster of applications uses. The happy path and the
# edge cases reconverge the managed home against the release fixture; the
# expected-failure applications install into a throwaway home built from the
# deliberately broken release roots.
FIXTURE_ROLE_VARS: dict[str, object] = {
    "coderabbit_cli_user": "{{ verify_owner_user }}",
    "coderabbit_cli_home_dir": "{{ verify_home_dir }}",
    "coderabbit_cli_download_url": FIXTURE_RELEASE_URL,
    "coderabbit_cli_api_key": FIXTURE_TOKEN,
}
UNAUTHENTICATED_ROLE_VARS: dict[str, object] = {
    **FIXTURE_ROLE_VARS,
    "coderabbit_cli_api_key": "",
}
# The rejected-key application installs into its own home. Sharing the managed
# home would leave the fixture's credential file in place, and the ``creates``
# guard would then suppress the login that has to be rejected.
REJECTED_KEY_ROLE_VARS: dict[str, object] = {
    "coderabbit_cli_user": "{{ verify_owner_user }}",
    "coderabbit_cli_home_dir": "{{ verify_rejected_key_home_dir }}",
    "coderabbit_cli_download_url": FIXTURE_RELEASE_URL,
    "coderabbit_cli_api_key": "{{ verify_rejected_api_key }}",
}


def expected_failure_role_vars(release_root: str) -> dict[str, object]:
    """Return the overrides for an application expected to fail.

    Parameters
    ----------
    release_root : str
        Name of the verification play variable holding the release root the
        application must download from.

    Returns
    -------
    dict[str, object]
        Overrides installing into the throwaway failure home.
    """
    return {
        "coderabbit_cli_user": "{{ verify_owner_user }}",
        "coderabbit_cli_home_dir": "{{ verify_failure_home_dir }}",
        "coderabbit_cli_download_url": f"file://{{{{ {release_root} }}}}",
        "coderabbit_cli_api_key": "",
    }


# Every application of the role in the verification play, keyed by task name.
# The suite asserts this mapping exhaustively, so adding, removing, or
# re-pointing an application is a deliberate edit to this table.
ROLE_APPLICATION_VARS: dict[str, dict[str, object]] = {
    "Rerun CodeRabbit CLI role to capture module result": FIXTURE_ROLE_VARS,
    "Rerun CodeRabbit CLI role again to verify idempotence": FIXTURE_ROLE_VARS,
    "Reapply CodeRabbit CLI role with the binary already installed": FIXTURE_ROLE_VARS,
    "Reapply CodeRabbit CLI role over the operator credential file": FIXTURE_ROLE_VARS,
    "Reapply CodeRabbit CLI role with only the credential file present": (
        FIXTURE_ROLE_VARS
    ),
    "Reapply CodeRabbit CLI role with both artefacts present": FIXTURE_ROLE_VARS,
    "Reapply CodeRabbit CLI role without an API key": UNAUTHENTICATED_ROLE_VARS,
    "Apply CodeRabbit CLI role against a release root with no archive": (
        expected_failure_role_vars("verify_broken_release_root")
    ),
    "Apply CodeRabbit CLI role against a release root with a blank version": (
        expected_failure_role_vars("verify_blank_version_release_root")
    ),
    "Apply CodeRabbit CLI role with an API key the CLI rejects": (
        REJECTED_KEY_ROLE_VARS
    ),
}


def verify_tasks() -> list[YamlTask]:
    """Return the verification playbook's tasks.

    Returns
    -------
    list[YamlTask]
        The tasks declared by the verification play.
    """
    return play_tasks(VERIFY_PLAYBOOK)


def assert_conditions(task: YamlTask) -> list[str]:
    """Return an ``ansible.builtin.assert`` task's conditions.

    Parameters
    ----------
    task : YamlTask
        Task expected to invoke ``ansible.builtin.assert``.

    Returns
    -------
    list[str]
        The task's ``that`` conditions, with any non-string entry dropped.

    Raises
    ------
    TypeError
        If the task declares no ``that`` list.
    AssertionError
        If the task does not use ``ansible.builtin.assert``.
    """
    conditions = task_module(task, "ansible.builtin.assert").get("that")
    if not isinstance(conditions, list):
        message = f"{task.get('name')!r} must list its assertion conditions"
        raise TypeError(message)
    return [condition for condition in conditions if isinstance(condition, str)]


def role_application_tasks(tasks: list[YamlTask]) -> list[YamlTask]:
    """Return every task that applies the role under test.

    The expected-failure applications live inside ``block`` sections, so the
    sweep recurses rather than looking only at the play's top level.

    Parameters
    ----------
    tasks : list[YamlTask]
        Tasks to sweep, including any nested ``block`` sections.

    Returns
    -------
    list[YamlTask]
        Each task whose action is ``ansible.builtin.include_role``.
    """
    return [
        task
        for task in iter_yaml_tasks(tasks)
        if isinstance(task.get("ansible.builtin.include_role"), dict)
    ]


def role_application_vars(tasks: list[YamlTask]) -> dict[str, object]:
    """Return every role application's overrides, keyed by task name.

    Parameters
    ----------
    tasks : list[YamlTask]
        Tasks to sweep for role applications.

    Returns
    -------
    dict[str, object]
        Each application's ``vars`` mapping, keyed by its task name.

    Raises
    ------
    TypeError
        If an application carries no name, so two applications cannot collide
        silently.
    """
    overrides: dict[str, object] = {}
    for task in role_application_tasks(tasks):
        name = task.get("name")
        if not isinstance(name, str):
            message = "every role application must be named"
            raise TypeError(message)
        overrides[name] = task.get("vars")
    return overrides


def block_children(task: YamlTask, section: str) -> list[YamlTask]:
    """Return the task list under *section* of a block task.

    Parameters
    ----------
    task : YamlTask
        The ``block``/``rescue`` container to read.
    section : str
        Key holding the list, for example ``"block"``.

    Returns
    -------
    list[YamlTask]
        The section's task mappings.

    Raises
    ------
    TypeError
        If the task declares no list under *section*.
    """
    children = task.get(section)
    if not isinstance(children, list):
        message = f"{task.get('name')!r} must declare a {section!r} task list"
        raise TypeError(message)
    return [child for child in children if isinstance(child, dict)]


def sentinel_blocks(tasks: list[YamlTask]) -> list[YamlTask]:
    """Return the expected-failure blocks in the verification play.

    Parameters
    ----------
    tasks : list[YamlTask]
        Tasks to sweep, including nested ``block`` sections.

    Returns
    -------
    list[YamlTask]
        Each container declaring both a ``block`` and a ``rescue`` list.
    """
    return [
        task
        for task in iter_yaml_tasks(tasks)
        if isinstance(task.get("block"), list) and isinstance(task.get("rescue"), list)
    ]


def _rescue_reports(block: YamlTask, fragment: str) -> bool:
    """Return whether a sentinel block's rescue asserts *fragment*.

    Returns
    -------
    bool
        ``True`` when any condition of the first rescue task names *fragment*.
    """
    return any(
        fragment in condition
        for condition in assert_conditions(block_children(block, "rescue")[0])
    )


def failure_blocks(tasks: list[YamlTask], fragment: str) -> list[YamlTask]:
    """Return the sentinel blocks whose rescue reports *fragment*.

    Parameters
    ----------
    tasks : list[YamlTask]
        Tasks to sweep, including nested ``block`` sections.
    fragment : str
        Reported-message fragment identifying the failure family, for example
        ``INSTALL_FAILURE_FRAGMENT``.

    Returns
    -------
    list[YamlTask]
        Each ``block``/``rescue`` container asserting that the role failed for
        the reason *fragment* names.
    """
    return [
        block for block in sentinel_blocks(tasks) if _rescue_reports(block, fragment)
    ]


def failed_block_conditions(blocks: list[YamlTask]) -> list[list[str]]:
    """Return each expected-failure block's reported-message conditions.

    Parameters
    ----------
    blocks : list[YamlTask]
        The expected-failure ``block``/``rescue`` containers.

    Returns
    -------
    list[list[str]]
        One entry per block, holding that block's rescue conditions which
        inspect ``ansible_failed_result.msg``.

    Raises
    ------
    TypeError
        If a block's rescue declares no string condition list.
    """
    return [
        [
            condition
            for condition in assert_conditions(block_children(block, "rescue")[0])
            if "ansible_failed_result.msg" in condition
        ]
        for block in blocks
    ]


def playbook_strings(path: Path) -> list[str]:
    """Return every string anywhere in a parsed playbook.

    Parameters
    ----------
    path : Path
        Playbook to parse.

    Returns
    -------
    list[str]
        Every string value, at any depth, in document order.
    """
    return leaf_strings(load_yaml_tasks(path))
