"""Regression tests for the shellcheck Ansible role.

ShellCheck has no package in the Rocky 10 DNF repositories, so it is installed
from a pinned upstream binary release with checksum verification rather than by
DNF or cargo-binstall. These tests parse the role's defaults, task YAML, and
Molecule scenario structurally to assert that the install path stays pinned,
checksum-verified, exposed on ``PATH``, and verified with ``shellcheck
--version``. They complement ``tests/test_packages_role.py`` and
``tests/test_rust_crates_role.py``, which guard against ShellCheck drifting back
into DNF or the cargo-binstall loop.
"""

import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SHELLCHECK_ROLE = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/shellcheck"
)
SHELLCHECK_DEFAULTS = SHELLCHECK_ROLE / "defaults/main.yml"
SHELLCHECK_TASKS = SHELLCHECK_ROLE / "tasks/main.yml"
SHELLCHECK_MOLECULE = SHELLCHECK_ROLE / "molecule/rocky10"
MAKEFILE = REPO_ROOT / "Makefile"


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the parsed role defaults."""
    return load_yaml_mapping(SHELLCHECK_DEFAULTS)


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Return the parsed role task list."""
    return load_yaml_tasks(SHELLCHECK_TASKS)


class TestShellcheckDefaults:
    """Exercise the shellcheck defaults contract."""

    def test_shellcheck_version_is_pinned(self, defaults: dict[str, object]) -> None:
        """The release must be pinned to an explicit version."""
        assert defaults.get("shellcheck_version") == "0.10.0", (
            "Assertion condition failed"
        )

    def test_shellcheck_install_location_is_versioned(
        self,
        defaults: dict[str, object],
    ) -> None:
        """ShellCheck installs under a stable, versioned prefix."""
        assert defaults.get("shellcheck_install_root") == "/opt/shellcheck", (
            "Assertion condition failed"
        )
        assert defaults.get("shellcheck_bin_dir") == "/usr/local/bin", (
            "Assertion condition failed"
        )

    def test_shellcheck_architectures_are_mapped(
        self, defaults: dict[str, object]
    ) -> None:
        """Supported architectures are mapped with matching checksums."""
        arch_map_raw = defaults.get("shellcheck_arch_map")
        checksums_raw = defaults.get("shellcheck_checksums")
        assert isinstance(arch_map_raw, dict), "Assertion condition failed"
        assert isinstance(checksums_raw, dict), "Assertion condition failed"
        arch_map = typ.cast("dict[str, object]", arch_map_raw)
        checksums = typ.cast("dict[str, object]", checksums_raw)
        assert "x86_64" in arch_map, "Assertion condition failed"
        assert "aarch64" in arch_map, "Assertion condition failed"
        for arch in arch_map:
            checksum = checksums.get(arch)
            assert isinstance(checksum, str) and checksum.startswith("sha256:"), (
                f"architecture {arch} must declare a sha256 checksum"
            )

    def test_shellcheck_download_url_is_pinned_upstream(
        self,
        defaults: dict[str, object],
    ) -> None:
        """The archive URL targets a pinned upstream release, not latest/master."""
        url = str(defaults.get("shellcheck_download_url"))
        expected_fragments = (
            "github.com/koalaman/shellcheck/releases/download",
            "v{{ shellcheck_version }}",
            "{{ shellcheck_arch }}",
        )
        missing_fragments = tuple(
            fragment for fragment in expected_fragments if fragment not in url
        )
        assert not missing_fragments, (
            f"ShellCheck download URL is missing fragments: {missing_fragments!r}"
        )
        forbidden_fragments = ("/latest/", "/master/")
        present_forbidden_fragments = tuple(
            fragment for fragment in forbidden_fragments if fragment in url
        )
        assert not present_forbidden_fragments, (
            "ShellCheck download URL contains forbidden fragments: "
            f"{present_forbidden_fragments!r}"
        )


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        ("shellcheck_download_retries", 3),
        ("shellcheck_download_delay", 5),
        ("shellcheck_download_timeout", 30),
    ],
    ids=("retries", "delay", "timeout"),
)
def test_shellcheck_download_bounds_are_positive(
    defaults: dict[str, object], variable: str, expected: int
) -> None:
    """Download bounds remain positive at their shipped policy values."""
    value = defaults.get(variable)
    assert (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value > 0
        and value == expected
    ), "Assertion condition failed"


def test_shellcheck_asserts_supported_architecture(tasks: list[YamlTask]) -> None:
    """An unsupported architecture must fail clearly before download."""
    task = find_yaml_task(tasks, "Assert ShellCheck supports the host architecture")
    assert_config = task_module(task, "ansible.builtin.assert")
    that = assert_config.get("that")
    assert isinstance(that, list), "Assertion condition failed"
    joined = " ".join(str(clause) for clause in that)
    assert "shellcheck_arch | length > 0" in joined, "Assertion condition failed"
    assert "shellcheck_checksum | length > 0" in joined, "Assertion condition failed"


def test_shellcheck_ensures_xz_for_extraction(tasks: list[YamlTask]) -> None:
    """Require xz so the .tar.xz archive can be extracted."""
    task = find_yaml_task(tasks, "Ensure xz is available for .tar.xz extraction")
    dnf_config = task_module(task, "ansible.builtin.dnf")
    assert dnf_config.get("name") == "xz", "Assertion condition failed"
    assert dnf_config.get("state") == "present", "Assertion condition failed"
    assert task.get("become") is True, "Assertion condition failed"


def test_shellcheck_archive_is_checksum_verified(tasks: list[YamlTask]) -> None:
    """The download must verify the pinned checksum before extraction."""
    task = find_yaml_task(tasks, "Download the pinned ShellCheck release archive")
    get_url_config = task_module(task, "ansible.builtin.get_url")
    assert get_url_config.get("url") == "{{ shellcheck_download_url }}", (
        "Assertion condition failed"
    )
    assert get_url_config.get("checksum") == "{{ shellcheck_checksum }}", (
        "Assertion condition failed"
    )
    assert get_url_config.get("timeout") == "{{ shellcheck_download_timeout }}", (
        "Assertion condition failed"
    )
    assert task.get("when") == "not shellcheck_binary.stat.exists", (
        "Assertion condition failed"
    )
    assert task.get("register") == "shellcheck_download", "Assertion condition failed"
    assert task.get("until") == "shellcheck_download is succeeded", (
        "Assertion condition failed"
    )
    assert task.get("retries") == "{{ shellcheck_download_retries }}", (
        "Assertion condition failed"
    )
    assert task.get("delay") == "{{ shellcheck_download_delay }}", (
        "Assertion condition failed"
    )


def test_shellcheck_extracts_into_versioned_directory(
    tasks: list[YamlTask],
) -> None:
    """The binary is extracted into the versioned install directory."""
    task = find_yaml_task(
        tasks,
        "Extract the ShellCheck binary into the versioned install directory",
    )
    unarchive_config = task_module(task, "ansible.builtin.unarchive")
    assert (
        unarchive_config.get("dest")
        == "{{ shellcheck_install_root }}/{{ shellcheck_version }}"
    ), "Assertion condition failed"
    assert unarchive_config.get("remote_src") is True, "Assertion condition failed"
    assert "not shellcheck_binary.stat.exists" in _when_clauses(task), (
        "Assertion condition failed"
    )


def _when_clauses(task: YamlTask) -> list[str]:
    """Return a task's ``when`` conditions as a list of strings.

    Ansible accepts ``when`` as either a single string or a list of strings
    (implicitly AND-ed); normalise to a list so tests can assert on individual
    clauses regardless of which form the role uses.

    Returns
    -------
    list[str]
        Normalised ``when`` clauses, or an empty list when the task has none.
    """
    match task.get("when"):
        case str() as when:
            return [when]
        case list() as when:
            return [str(clause) for clause in typ.cast("list[object]", when)]
        case _:
            return []


def test_shellcheck_extract_depends_on_download_success(
    tasks: list[YamlTask],
) -> None:
    """Extraction must depend explicitly on a successful download.

    The download result is registered and the extract task conditions on it, so
    the dependency between the fallible ``get_url`` and ``unarchive`` tasks is
    explicit rather than an implicit shared ``when``.
    """
    download = find_yaml_task(tasks, "Download the pinned ShellCheck release archive")
    assert download.get("register") == "shellcheck_download", (
        "Assertion condition failed"
    )

    extract = find_yaml_task(
        tasks,
        "Extract the ShellCheck binary into the versioned install directory",
    )
    assert "shellcheck_download is succeeded" in _when_clauses(extract), (
        "Assertion condition failed"
    )
    assert extract.get("register") == "shellcheck_extract", "Assertion condition failed"


def test_shellcheck_reports_diagnostics_on_failure(tasks: list[YamlTask]) -> None:
    """A rescue must surface install context and re-fail on download errors."""
    context = find_yaml_task(tasks, "Report ShellCheck installation failure context")
    assert isinstance(context.get("ansible.builtin.debug"), dict), (
        "Assertion condition failed"
    )

    failure = find_yaml_task(tasks, "Fail with ShellCheck installation diagnostics")
    fail_config = task_module(failure, "ansible.builtin.fail")
    assert "shellcheck_download_url" in str(fail_config.get("msg")), (
        "Assertion condition failed"
    )


def test_shellcheck_removes_legacy_rpm(tasks: list[YamlTask]) -> None:
    """The legacy DNF-managed ShellCheck RPM must be removed on upgrades.

    Removing ShellCheck from the packages role only stops future installs; it
    does not uninstall an RPM left on hosts converged before the change. The
    role must explicitly remove it so ShellCheck is no longer DNF-managed.
    """
    task = find_yaml_task(tasks, "Remove the legacy DNF-managed ShellCheck RPM")
    dnf_config = task_module(task, "ansible.builtin.dnf")
    assert dnf_config.get("name") == "shellcheck", "Assertion condition failed"
    assert dnf_config.get("state") == "absent", "Assertion condition failed"
    assert task.get("become") is True, "Assertion condition failed"


def test_shellcheck_removes_rpm_before_publishing_symlink(
    tasks: list[YamlTask],
) -> None:
    """RPM removal must precede publishing the upstream symlink onto PATH.

    Staging the upstream binary first and removing the RPM before the symlink
    avoids leaving a DNF-managed ``/usr/bin/shellcheck`` on PATH.
    """
    names = [task.get("name") for task in tasks]
    install_index = names.index("Install the pinned ShellCheck upstream release")
    remove_index = names.index("Remove the legacy DNF-managed ShellCheck RPM")
    publish_index = names.index("Publish ShellCheck onto PATH")
    assert install_index < remove_index < publish_index, "Assertion condition failed"


def test_shellcheck_symlink_exposes_binary_on_path(
    tasks: list[YamlTask],
) -> None:
    """A stable symlink publishes the versioned binary onto PATH."""
    task = find_yaml_task(tasks, "Publish ShellCheck onto PATH")
    file_config = task_module(task, "ansible.builtin.file")
    assert (
        file_config.get("src")
        == "{{ shellcheck_install_root }}/{{ shellcheck_version }}/shellcheck"
    ), "Assertion condition failed"
    assert file_config.get("dest") == "{{ shellcheck_bin_dir }}/shellcheck", (
        "Assertion condition failed"
    )
    assert file_config.get("state") == "link", "Assertion condition failed"
    assert task.get("become") is True, "Assertion condition failed"


def test_shellcheck_verifies_installed_version(tasks: list[YamlTask]) -> None:
    """The role runs ``shellcheck --version`` and asserts the pinned version."""
    run = find_yaml_task(tasks, "Verify the installed ShellCheck reports its version")
    command_config = task_module(run, "ansible.builtin.command")
    assert "shellcheck --version" in str(command_config.get("cmd")), (
        "Assertion condition failed"
    )
    assert run.get("changed_when") is False, "Assertion condition failed"
    assert run.get("register") == "shellcheck_version_check", (
        "Assertion condition failed"
    )

    check = find_yaml_task(tasks, "Assert ShellCheck reports the pinned version")
    assert_config = task_module(check, "ansible.builtin.assert")
    that = assert_config.get("that")
    assert isinstance(that, list), "Assertion condition failed"
    joined = " ".join(str(clause) for clause in that)
    assert "shellcheck_version" in joined, "Assertion condition failed"
    assert "shellcheck_version_check.stdout" in joined, "Assertion condition failed"


def test_shellcheck_skips_version_assertion_in_check_mode(
    tasks: list[YamlTask],
) -> None:
    """A dry run cannot validate the output of its skipped version command."""
    check = find_yaml_task(tasks, "Assert ShellCheck reports the pinned version")
    assert "not ansible_check_mode" in _when_clauses(check), (
        "a skipped version command must not feed an assertion"
    )


def test_shellcheck_has_rocky10_molecule_coverage() -> None:
    """The binary install path is exercised by a Rocky 10 Podman scenario."""
    assert (SHELLCHECK_MOLECULE / "molecule.yml").is_file(), (
        "Assertion condition failed"
    )
    assert (SHELLCHECK_MOLECULE / "prepare.yml").is_file(), "Assertion condition failed"
    assert (SHELLCHECK_MOLECULE / "converge.yml").is_file(), (
        "Assertion condition failed"
    )
    assert (SHELLCHECK_MOLECULE / "verify.yml").is_file(), "Assertion condition failed"
    assert (
        "cd ansible/ansible_collections/df12/workstation/roles/shellcheck"
        in MAKEFILE.read_text(encoding="utf-8")
    ), "Assertion condition failed"


def load_play_tasks(playbook: Path) -> list[YamlTask]:
    """Return the task list from the first play of a single-play playbook."""
    plays = load_yaml_tasks(playbook)
    assert plays, f"{playbook} must define at least one play"
    play_tasks = plays[0].get("tasks")
    assert isinstance(play_tasks, list), f"{playbook} play must define tasks"
    return typ.cast("list[YamlTask]", play_tasks)


def test_shellcheck_molecule_verifies_via_command_not_rpm() -> None:
    """Molecule must check ShellCheck with command -v and --version, not rpm -q."""
    verify_tasks = load_play_tasks(SHELLCHECK_MOLECULE / "verify.yml")
    run_cmds = [
        str(typ.cast("dict[str, object]", task[module]).get("cmd"))
        for task in verify_tasks
        for module in ("ansible.builtin.command", "ansible.builtin.shell")
        if isinstance(task.get(module), dict)
        and "cmd" in typ.cast("dict[str, object]", task[module])
    ]
    assert any("command -v shellcheck" in cmd for cmd in run_cmds), (
        "verify must resolve shellcheck with command -v"
    )
    assert any("shellcheck --version" in cmd for cmd in run_cmds), (
        "verify must check shellcheck --version"
    )

    rpm_query = find_yaml_task(verify_tasks, "Query the shellcheck RPM")
    assert rpm_query.get("failed_when") is False, (
        "the rpm -q check must be a non-fatal probe used to assert ShellCheck "
        "is not RPM-provided"
    )
