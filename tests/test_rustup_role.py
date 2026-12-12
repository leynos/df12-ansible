"""Regression tests for the rustup Ansible role.

Issue #79: the role used to detect cargo with ``command -v cargo``, a shell
PATH lookup that fails in a non-login shell (where ``~/.cargo/env`` has not
extended ``PATH``), so rustup was re-installed on every run. The role now stats
``~/.cargo/bin/cargo`` directly and only bootstraps when it is absent.

These tests parse the role's task and defaults YAML structurally to assert that
detection stays stat-based (not a PATH probe), that the bootstrap is guarded by
the stat result, and that rustup-init is installed from a pinned,
checksum-verified release and cleaned up afterwards. They complement the
Rocky 10 Molecule scenario, whose idempotence step is the behavioural proof of
the #79 fix.
"""

import re
import typing as typ
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import extract_make_target
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RUSTUP_ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rustup"
RUSTUP_TASKS = RUSTUP_ROLE / "tasks/main.yml"
RUSTUP_DEFAULTS = RUSTUP_ROLE / "defaults/main.yml"
RUSTUP_MOLECULE = RUSTUP_ROLE / "molecule/rocky10"
MAKEFILE = REPO_ROOT / "Makefile"

CARGO_STAT_PATH = "{{ rustup_cargo_home }}/.cargo/bin/cargo"
STAT_GUARD = (
    "not (rustup_cargo_exists.stat.exists | default(false) and "
    "rustup_cargo_exists.stat.isreg | default(false) and "
    "rustup_cargo_exists.stat.executable | default(false))"
)
INSTALL_WHEN = ["not ansible_check_mode", STAT_GUARD]
DETECTION_TASK = "Check whether the user-scoped cargo binary exists"
INSTALL_BLOCK = "Install rustup from a pinned, checksummed rustup-init"
SHELL_PROBE_MODULES = (
    "ansible.builtin.command",
    "ansible.builtin.shell",
    "command",
    "shell",
)


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Return the parsed rustup role task list."""
    return load_yaml_tasks(RUSTUP_TASKS)


def test_cargo_home_default_tracks_ansible_env_home() -> None:
    """rustup_cargo_home defaults to ansible_env.HOME, making it overridable."""
    defaults = load_yaml_mapping(RUSTUP_DEFAULTS)
    cargo_home = str(defaults.get("rustup_cargo_home") or "")
    assert cargo_home == "{{ ansible_env.HOME }}", (
        "rustup_cargo_home must default to {{ ansible_env.HOME }} so the role "
        "works for the managed user without explicit configuration, whilst "
        "remaining overridable for become/non-standard deployments"
    )


def test_cargo_detection_uses_stat_not_path_probe(tasks: list[YamlTask]) -> None:
    """Detection stats the cargo binary instead of a login-shell PATH probe (#79)."""
    task = find_yaml_task(tasks, DETECTION_TASK)
    stat_config = task_module(task, "ansible.builtin.stat")

    assert stat_config.get("path") == CARGO_STAT_PATH, (
        "cargo detection must stat ~/.cargo/bin/cargo so it does not depend on a "
        "login shell extending PATH"
    )
    assert stat_config.get("follow") is True, (
        "cargo detection must follow symlinks so a linked cargo binary is still "
        "validated as the target executable"
    )
    assert task.get("register") == "rustup_cargo_exists", (
        "the stat result must register as rustup_cargo_exists for the install "
        "guard to reference"
    )
    for shell_module in SHELL_PROBE_MODULES:
        assert shell_module not in task, (
            f"cargo detection must not use {shell_module!r}; a PATH-based probe "
            "reintroduces the non-login-shell bug from issue #79"
        )


def test_bootstrap_is_guarded_by_stat_result(tasks: list[YamlTask]) -> None:
    """The bootstrap block runs only when cargo is absent, keeping runs idempotent."""
    block = find_yaml_task(tasks, INSTALL_BLOCK)

    assert block.get("when") == INSTALL_WHEN, (
        f"the install block must be guarded by {INSTALL_WHEN!r} so a host that "
        "already has cargo does no work on re-runs (issue #79) and check mode "
        "does not dereference a skipped tempfile result"
    )
    assert isinstance(block.get("block"), list), (
        "the install steps must live in a block gated by the stat result"
    )


def test_rustup_init_is_pinned_and_checksum_verified(tasks: list[YamlTask]) -> None:
    """rustup-init is downloaded from a pinned URL with a verified checksum."""
    download = find_yaml_task(tasks, "Download and verify the pinned rustup-init")
    get_url = task_module(download, "ansible.builtin.get_url")

    assert get_url.get("url") == "{{ rustup_init_download_url }}", (
        "the download must use the pinned rustup_init_download_url"
    )
    assert get_url.get("checksum") == "{{ rustup_init_checksum }}", (
        "the download must verify the pinned rustup_init_checksum"
    )


def test_rustup_init_installs_into_configured_cargo_home(
    tasks: list[YamlTask],
) -> None:
    """Pin the installer's HOME/CARGO_HOME/RUSTUP_HOME to the configured home.

    The install must land where detection stats for it even when
    rustup_cargo_home is overridden, otherwise the role is not idempotent.
    """
    run = find_yaml_task(tasks, "Run rustup-init")
    environment = run.get("environment")
    assert isinstance(environment, dict), (
        "Run rustup-init must set an environment so the install honours "
        "rustup_cargo_home rather than the process $HOME"
    )
    env = typ.cast("dict[str, object]", environment)
    assert env.get("HOME") == "{{ rustup_cargo_home }}", (
        "HOME must be the configured cargo home"
    )
    assert env.get("CARGO_HOME") == "{{ rustup_cargo_home }}/.cargo", (
        "CARGO_HOME must match the stat-based detection path's parent so the "
        "install and the idempotency check agree"
    )
    assert env.get("RUSTUP_HOME") == "{{ rustup_cargo_home }}/.rustup", (
        "RUSTUP_HOME must live under the configured cargo home"
    )


def test_defaults_pin_version_and_per_architecture_checksums() -> None:
    """Defaults pin a rustup-init version with per-architecture sha256 checksums."""
    defaults = load_yaml_mapping(RUSTUP_DEFAULTS)

    version = str(defaults.get("rustup_init_version") or "")
    assert version, "rustup_init_version must pin an explicit rustup-init release"
    assert "{{" not in version and "}}" not in version, (
        "rustup_init_version must be a concrete pin, not a template expression"
    )
    assert "latest" not in version.lower(), (
        "rustup_init_version must pin an immutable release, not a moving label"
    )
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), (
        f"rustup_init_version {version!r} must be a concrete X.Y.Z semver pin"
    )
    url = str(defaults.get("rustup_init_download_url"))
    assert "{{ rustup_init_version }}" in url and "{{ rustup_init_target }}" in url, (
        "the download URL must be templated on the pinned version and target"
    )
    assert "/latest/" not in url, "the download URL must not track a moving release"

    checksums_raw = defaults.get("rustup_init_checksums")
    assert isinstance(checksums_raw, dict), "rustup_init_checksums must be a mapping"
    checksums = typ.cast("dict[str, object]", checksums_raw)
    assert checksums, "at least one per-architecture checksum must be pinned"
    for target, digest in checksums.items():
        assert isinstance(digest, str) and re.fullmatch(
            r"sha256:[0-9a-fA-F]{64}", digest
        ), f"target {target} must pin a sha256 checksum"


def test_role_reports_detection_and_install_observability(
    tasks: list[YamlTask],
) -> None:
    """The role emits verbosity-gated debug output for detection and install.

    Operators need to see whether cargo was detected and whether rustup was
    installed or skipped when diagnosing a run; these debug tasks surface that
    state under ``-v`` without adding noise to default runs.
    """
    for task_name in (
        "Report cargo detection result",
        "Report rustup installation outcome",
    ):
        task = find_yaml_task(tasks, task_name)
        debug_config = task_module(task, "ansible.builtin.debug")
        assert debug_config.get("verbosity") == 1, (
            f"{task_name!r} debug output must be verbosity-gated (verbosity: 1) so "
            "it stays silent on default runs"
        )


def test_debug_messages_match_documented_patterns(tasks: list[YamlTask]) -> None:
    """Debug output reports the documented cargo detection and install state."""
    detection = find_yaml_task(tasks, "Report cargo detection result")
    detection_msg = task_module(detection, "ansible.builtin.debug").get("msg")
    assert isinstance(detection_msg, str), (
        "cargo detection debug output must define a string msg"
    )
    expected_fragments = (
        "cargo detection:",
        "path=",
        "exists=",
        "isreg={{ rustup_cargo_exists.stat.isreg | default(false) }}",
        "executable={{ rustup_cargo_exists.stat.executable | default(false) }}",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in detection_msg
    )
    assert not missing_fragments, (
        f"cargo detection debug output is missing fragments: {missing_fragments!r}"
    )

    install = find_yaml_task(tasks, "Report rustup installation outcome")
    install_msg = task_module(install, "ansible.builtin.debug").get("msg")
    assert isinstance(install_msg, str), (
        "rustup installation debug output must define a string msg"
    )
    assert "rustup install:" in install_msg, (
        "rustup installation debug msg must include the documented prefix"
    )
    assert any(
        state in install_msg for state in ("skipped", "completed", "would install")
    ), (
        "rustup installation debug msg must report skipped, completed, or check-mode "
        "would-install state"
    )


def test_rustup_init_invoked_with_exact_basename(tasks: list[YamlTask]) -> None:
    """rustup-init must be downloaded and run under the exact name ``rustup-init``.

    rustup-init is a multi-call binary that picks its mode from the file stem of
    ``argv[0]``. ``ansible.builtin.tempfile`` prefixes names with ``ansible.``,
    so a ``state: file`` tempfile (e.g. ``/tmp/ansible.XXXXrustup-init``) has the
    stem ``ansible`` and rustup-init exits with "unknown proxy name". The role
    must therefore download into a temporary directory and invoke the binary as
    ``<dir>/rustup-init`` so the stem is exactly ``rustup-init``.
    """
    tmp = find_yaml_task(tasks, "Create a temporary directory for rustup-init")
    assert task_module(tmp, "ansible.builtin.tempfile").get("state") == "directory", (
        "rustup-init must live in a temp directory so its basename can be exact"
    )

    download = find_yaml_task(tasks, "Download and verify the pinned rustup-init")
    dest = str(task_module(download, "ansible.builtin.get_url").get("dest"))
    assert dest.endswith("/rustup-init"), (
        f"the download dest must end in /rustup-init so argv[0]'s stem is "
        f"'rustup-init', got {dest!r}"
    )

    run = find_yaml_task(tasks, "Run rustup-init")
    cmd = str(task_module(run, "ansible.builtin.command").get("cmd"))
    assert cmd.endswith("/rustup-init -y"), (
        f"rustup-init must be invoked by a path ending in /rustup-init so it is "
        f"not mistaken for a toolchain proxy, got {cmd!r}"
    )


def test_installer_tempdir_is_cleaned_up(tasks: list[YamlTask]) -> None:
    """The rustup-init download directory is removed in an always block."""
    cleanup = find_yaml_task(tasks, "Remove the rustup-init download directory")
    file_config = task_module(cleanup, "ansible.builtin.file")

    assert file_config.get("state") == "absent", (
        "the rustup-init download directory must be removed after the install"
    )
    assert file_config.get("path") == "{{ rustup_installer_dir.path }}", (
        "cleanup must target the registered rustup_installer_dir directory"
    )
    assert cleanup.get("when") == [
        "rustup_installer_dir is defined",
        "rustup_installer_dir.path is defined",
    ], "cleanup must guard the parent register before dereferencing its path"


def test_rustup_has_rocky10_molecule_coverage() -> None:
    """The install and idempotence path is exercised by a Rocky 10 Podman scenario.

    The Molecule idempotence step is the behavioural proof of the #79 fix: a
    re-converge that re-detected cargo via a PATH probe would re-run the
    bootstrap, report changed, and fail the step.
    """
    for scenario_file in ("molecule.yml", "prepare.yml", "converge.yml", "verify.yml"):
        assert (RUSTUP_MOLECULE / scenario_file).is_file(), (
            f"rustup Molecule scenario is missing {scenario_file}"
        )
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    scheduler_target = extract_make_target(makefile_text, "molecule")
    target_name = "molecule-scenario-rustup-rocky10"
    molecule_target = extract_make_target(makefile_text, target_name)
    assert "$(MOLECULE_SCENARIO_TARGETS)" in scheduler_target, (
        "the molecule target must schedule $(MOLECULE_SCENARIO_TARGETS)"
    )
    assert target_name in makefile_text, (
        f"the Makefile must define the {target_name} scenario target"
    )
    # Tie the rustup cd to its scenario invocation within the same block (the
    # tempered ``(?!cd )`` stops the match crossing into the next role's block),
    # so deleting the rustup ``$(MOLECULE) test -s rocky10`` line fails the test
    # even if the ``cd`` line is left behind.
    assert re.search(
        r"cd ansible/ansible_collections/df12/workstation/roles/rustup &&(?:(?!cd ).)*?\$\(MOLECULE\) test -s rocky10",
        molecule_target,
        re.DOTALL,
    ), (
        "the Makefile molecule target must cd into the rustup role and invoke "
        "$(MOLECULE) test -s rocky10"
    )
