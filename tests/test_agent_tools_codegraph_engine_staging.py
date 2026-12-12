"""Contract tests for staging the CodeGraph engine out of the owner's tree.

The engine package is installed by the owner, so any process running as the
owner can rewrite the binary, or swap it for a symlink, at any moment. These
tests pin the guards that keep that from becoming root reading a root-only
file, code execution as root, or an unverified engine: a symlinked or missing
binary is refused, the binary is verified against its published checksum in a
root-only staging directory and only then installed, the version marker is
rendered rather than copied, the embedding cache is seeded without following
links, and the probes that execute the binary run under the engine's own UID.
The dedicated account is gated on engine management, while the shared group it
belongs to is not.

Run with::

    uv run pytest tests/test_agent_tools_codegraph_engine_staging.py
"""

import typing as typ

from conftest import REPO_ROOT
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
ENGINE_TASKS = ROLE_DIR / "tasks/codegraph_engine.yml"
IDENTITY_TASKS = ROLE_DIR / "tasks/service_identities.yml"
LINK_CHECK_TASK = "Inspect the packaged engine binary without following links"
REGULAR_FILE_TASK = "Require the packaged engine binary to be a regular file"
DISCARD_TASK = "Discard any previous staged engine"
STAGING_COPY_TASK = "Copy the packaged engine into the private staging directory"
VERIFY_BLOCK = "Verify the staged engine before promoting it"
CHECKSUM_TASK = "Require the staged engine to match the published checksum"
INSTALL_TASK = "Install the verified engine binary"
MARKER_TASK = "Install the engine version marker"
STAGING_DIR_TASK = "Ensure the private CodeGraph engine staging directory exists"
SEED_TASK = "Seed the engine's embedding cache from the owner's copy"
# The owner's cache is archived with the owner's privileges, unpacked with the
# engine's, and a failure on either side of the pipe fails the task.
SEED_PRIVILEGE_FRAGMENTS = (
    'runuser -u "$1" -- tar -C "$2" -cf -',
    'runuser -u "$3" --',
    "pipefail",
)
STAGED_PATH = (
    "{{ agent_tools_codegraph_engine_staging_dir }}/"
    "{{ agent_tools_codegraph_binary_name }}"
)
PROBE_TASKS = (
    "Inspect the installed engine's shared libraries",
    "Run the installed engine's argument parser",
)
PINNED_CHECKSUM = (
    "agent_tools_codegraph_engine_sha256[agent_tools_codegraph_daemon_binary_arch]"
)
SHA256_HEX_LENGTH = 64


def _names() -> list[str]:
    """Return every engine task name in document order, nested ones included."""
    return [
        str(task.get("name")) for task in iter_yaml_tasks(load_yaml_tasks(ENGINE_TASKS))
    ]


def _engine_task(name: str) -> YamlTask:
    """Return one task from the engine entry point."""
    return find_yaml_task(load_yaml_tasks(ENGINE_TASKS), name)


def test_every_supported_architecture_has_a_pinned_checksum() -> None:
    """Each binary the role can select must have a published SHA-256 pinned."""
    defaults = load_yaml_mapping(ROLE_DIR / "defaults/main.yml")
    pins = typ.cast(
        "dict[str, str]",
        load_yaml_mapping(ROLE_DIR / "vars/main.yml")[
            "agent_tools_codegraph_engine_sha256"
        ],
    )
    architectures = typ.cast(
        "dict[str, str]", defaults["agent_tools_codegraph_daemon_binary_arch_map"]
    )
    assert set(pins) == set(architectures.values()), (
        f"every selectable binary needs a pinned checksum; got {sorted(pins)!r}"
    )
    for suffix, checksum in pins.items():
        assert len(checksum) == SHA256_HEX_LENGTH, f"{suffix} pin is not a SHA-256"
        assert set(checksum) <= set("0123456789abcdef"), (
            f"{suffix} pin must be lower-case hexadecimal"
        )


def test_a_linked_or_missing_package_binary_is_refused() -> None:
    """The root play must not read through a symlink the owner planted.

    ``follow: false`` makes a link report as a link, so the regular-file gate
    refuses it before any root-privileged read of the package.
    """
    names = _names()
    probe = task_module(_engine_task(LINK_CHECK_TASK), "ansible.builtin.stat")
    gate = task_module(_engine_task(REGULAR_FILE_TASK), "ansible.builtin.assert")
    assert probe["follow"] is False, "the probe must not follow a planted link"
    conditions = typ.cast("list[str]", gate["that"])
    assert (
        "agent_tools_codegraph_package_binary.stat.isreg | default(false)" in conditions
    ), "only a regular file may be staged"
    assert names.index(REGULAR_FILE_TASK) < names.index(STAGING_COPY_TASK), (
        "the file type must be checked before the first copy"
    )


def test_the_binary_is_verified_privately_before_it_is_installed() -> None:
    """Verification happens where no other user can read or run the file.

    The staging directory is root-only, so a swapped package can never be
    installed, executed or read by another user; only the verified staging
    copy is promoted to the world-readable install directory.
    """
    names = _names()
    staging = task_module(_engine_task(STAGING_DIR_TASK), "ansible.builtin.file")
    staged = typ.cast(
        "list[str]",
        task_module(_engine_task(STAGING_COPY_TASK), "ansible.builtin.command")["argv"],
    )
    gate = task_module(_engine_task(CHECKSUM_TASK), "ansible.builtin.assert")
    install = task_module(_engine_task(INSTALL_TASK), "ansible.builtin.copy")
    assert (staging["owner"], staging["mode"]) == ("root", "0700"), (
        "the staging directory must be private to root"
    )
    assert staged[0] == "rsync", "the staging copy must be able to refuse links"
    assert "--no-links" in staged, "a source that became a symlink must be skipped"
    assert staged[-1] == STAGED_PATH, "the package must land in staging first"
    assert "--chmod=F0700" in staged, "an unverified copy must not be executable"
    assert PINNED_CHECKSUM in str(gate["that"]), "the gate must compare the pin"
    assert install["src"] == STAGED_PATH, "only the verified staging copy is installed"
    assert (
        names.index(STAGING_COPY_TASK)
        < names.index(CHECKSUM_TASK)
        < names.index(INSTALL_TASK)
    ), "the copy must be verified between staging and installation"
    for probe in PROBE_TASKS:
        assert names.index(INSTALL_TASK) < names.index(probe), (
            f"{probe!r} must run only the verified installation"
        )


def test_a_failed_verification_leaves_nothing_behind() -> None:
    """The unverified staging copy is removed and the run still fails."""
    rescue = typ.cast("list[YamlTask]", _engine_task(VERIFY_BLOCK)["rescue"])
    assert task_module(rescue[0], "ansible.builtin.file") == {
        "path": STAGED_PATH,
        "state": "absent",
    }, "the rescue must delete the unverified staging copy"
    assert "ansible.builtin.fail" in rescue[-1], "the rescue must still fail the run"


def test_a_dry_run_verifies_the_current_package() -> None:
    """Check mode must hash a fresh staging copy, not the previous run's.

    ``command`` is skipped in check mode, so without an override a dry run
    would compare the newly pinned checksum against whatever binary the last
    real run staged and report a false mismatch before every upgrade. The copy
    and its cleanup write only to the root-only scratch directory.
    """
    rescue = typ.cast("list[YamlTask]", _engine_task(VERIFY_BLOCK)["rescue"])
    for task in (
        _engine_task(DISCARD_TASK),
        _engine_task(STAGING_COPY_TASK),
        rescue[0],
    ):
        assert task.get("check_mode") is False, (
            f"{task['name']!r} must also run during a dry run"
        )


def test_a_skipped_copy_never_leaves_the_previous_staged_binary() -> None:
    """The staged path is cleared before the copy, so a skip leaves it absent.

    ``--no-links`` makes rsync skip a source that became a symlink, and the
    checksum gate can then only fail if no earlier run's binary is still
    staged for it to hash. Without the discard, a successful run would leave a
    verified copy behind, and a swapped source would silently re-verify the
    previous package.
    """
    names = _names()
    discard = _engine_task(DISCARD_TASK)
    assert task_module(discard, "ansible.builtin.file") == {
        "path": STAGED_PATH,
        "state": "absent",
    }, "the previous staged engine must be deleted, not kept"
    assert names.index(DISCARD_TASK) < names.index(STAGING_COPY_TASK), (
        "the staged path must be cleared before rsync runs"
    )


def test_the_version_marker_is_rendered_not_copied() -> None:
    """The marker must be rendered from the pinned version, never copied.

    It carries nothing beyond the pinned version, and reading it from the
    owner's tree would let a planted link expose a root-only file.
    """
    marker = task_module(_engine_task(MARKER_TASK), "ansible.builtin.copy")
    assert marker["content"] == "{{ agent_tools_codegraph_engine_version }}\n", (
        "the marker must be rendered from the pinned version"
    )
    assert "src" not in marker, "the marker must not be copied from the package"


def test_probes_never_execute_the_engine_as_root() -> None:
    """Both probes execute engine code, so they must drop to the engine UID."""
    for probe in PROBE_TASKS:
        argv = typ.cast(
            "list[str]",
            task_module(_engine_task(probe), "ansible.builtin.command")["argv"],
        )
        assert argv[:4] == [
            "runuser",
            "-u",
            "{{ agent_tools_codegraph_engine_user }}",
            "--",
        ], f"{probe!r} must run as the engine user; got {argv!r}"


def test_root_never_reads_the_owners_cache_or_writes_the_engines() -> None:
    """The seed reads as the owner and writes as the engine, never as root.

    Either side can swap a path for a symlink at any moment, so a root read or
    write would be redirected; with each side's own privileges, a planted link
    reaches nothing that UID could not already reach.
    """
    seed = _engine_task(SEED_TASK)
    argv = typ.cast("list[str]", task_module(seed, "ansible.builtin.command")["argv"])
    missing = tuple(
        fragment for fragment in SEED_PRIVILEGE_FRAGMENTS if fragment not in argv[2]
    )
    assert not missing, (
        "the seed must read as the owner, write as the engine and fail on "
        f"either side; missing {missing!r}"
    )
    assert argv[4:] == [
        "{{ agent_tools_user }}",
        "{{ agent_tools_home }}/.codegraph/fastembed_cache",
        "{{ agent_tools_codegraph_engine_user }}",
        "{{ agent_tools_codegraph_engine_home }}/.codegraph/fastembed_cache",
    ], "the sides must be the owner's cache and the engine's"
    probe = _engine_task("Look for CodeGraph embedding caches")
    assert task_module(probe, "ansible.builtin.stat")["follow"] is False, (
        "a linked cache directory must not count as a cache"
    )


def test_the_engine_state_directory_is_made_as_the_engine() -> None:
    """Root must not create paths inside the engine-writable home."""
    task = _engine_task("Ensure the engine's CodeGraph state directory exists")
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv[:4] == [
        "runuser",
        "-u",
        "{{ agent_tools_codegraph_engine_user }}",
        "--",
    ], "the state directory must be created with the engine's privileges"


def test_the_shared_group_outlives_engine_management() -> None:
    """The ``lody`` group must exist even when the engine is handed off.

    The owner's supplementary groups and the shared storage both name it, so
    gating it on engine management would break a fresh host that hands the
    engine to another supervisor.
    """
    tasks = load_yaml_tasks(IDENTITY_TASKS)
    group = find_yaml_task(tasks, "Create the shared Lody group")
    account = find_yaml_task(tasks, "Create the dedicated CodeGraph engine account")
    assert "when" not in group, "the shared group must be created unconditionally"
    assert account["when"] == "agent_tools_manage_codegraph_daemon | bool", (
        "only the engine's own account may follow the management switch"
    )


def test_a_dry_run_ends_cleanly_while_the_engine_user_is_pending() -> None:
    """Check mode must stop, not fail, before tasks owned by a missing user."""
    block = _engine_task("End the dry run while the CodeGraph engine user is pending")
    assert block["when"] == [
        "agent_tools_manage_codegraph_daemon | bool",
        "ansible_check_mode",
        "ansible_facts.getent_passwd[agent_tools_codegraph_engine_user] is none",
    ], "only a managed dry run without the engine user may end early"
    tasks = typ.cast("list[YamlTask]", block["block"])
    assert tasks[-1]["ansible.builtin.meta"] == "end_host", (
        "the dry run must end for the host rather than fail"
    )
    names = _names()
    assert names.index("End the dry run for this host") < names.index(
        "Install the CodeGraph engine staging tools"
    ), "the dry run must end before any task names the engine user"
