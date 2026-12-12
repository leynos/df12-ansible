"""Download-policy contracts for the bash_completion Ansible role.

The role installs a pinned RPM from the ``leynos/bash-completions-rpm`` release
pipeline, so its fetch is an external download and carries the repository's
bounded-download policy: the asset URL stays pinned to a release tag, a
committed sha256 digest is verified on every attempt, and the request carries
an explicit timeout with retries until the registered result succeeds.

The bound matters because the asset is fetched from GitHub: a stalled
connection or a transient upstream error must not hang the play or fail it on
the first attempt, and exhausting the retries must still fail the deployment
rather than install nothing silently.

These contracts are split from the installation contracts in
``test_bash_completion_role.py`` so each module stays within the repository's
line ceiling; that module asserts the DNF install, the check-mode gating, and
the wiring into the site playbook.
"""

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
BASH_COMPLETION_ROLE = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/bash_completion"
)
BASH_COMPLETION_DEFAULTS = BASH_COMPLETION_ROLE / "defaults/main.yml"
BASH_COMPLETION_TASKS = BASH_COMPLETION_ROLE / "tasks/main.yml"

# The staging path the role downloads to, asserted as a literal string rather
# than used as a filesystem path here; see tests/test_molecule_parallel.py for
# the same exemption. The role's use of /tmp matches shellcheck and
# rust_crates.
DOWNLOAD_DEST = "/".join(("", "tmp", "{{ bash_completion_rpm_file }}"))

DOWNLOAD_TASK = "Download the pinned bash-completion RPM"


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the parsed role defaults."""
    return load_yaml_mapping(BASH_COMPLETION_DEFAULTS)


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Return the parsed role task list."""
    return load_yaml_tasks(BASH_COMPLETION_TASKS)


def _squash(value: object) -> str:
    """Return a folded YAML scalar as a single whitespace-normalised line."""
    return " ".join(str(value).split())


def test_bash_completion_download_url_is_tag_pinned(
    defaults: dict[str, object],
) -> None:
    """The asset URL must resolve through the pinned tag, never a moving ref."""
    url = _squash(defaults.get("bash_completion_download_url"))
    assert "{{ bash_completion_release_tag }}" in url, (
        "the download URL must resolve the configured release tag"
    )
    assert "{{ bash_completion_rpm_file }}" in url, (
        "the download URL must identify the configured RPM asset"
    )
    assert "/latest/" not in url, "the download URL must not use a moving release"


def test_bash_completion_checksum_is_a_sha256_digest(
    defaults: dict[str, object],
) -> None:
    """The pinned checksum must be a full sha256 digest, not a bare hash."""
    checksum = str(defaults.get("bash_completion_checksum"))
    algorithm, _, digest = checksum.partition(":")
    assert algorithm == "sha256", "the release checksum must specify sha256"
    assert len(digest) == 64, "the release checksum must contain a full sha256 digest"
    assert set(digest) <= set("0123456789abcdef"), (
        "the release checksum must use lowercase hexadecimal"
    )


def test_bash_completion_download_is_checksum_verified(
    tasks: list[YamlTask],
) -> None:
    """The download must verify the pinned checksum."""
    task = find_yaml_task(tasks, DOWNLOAD_TASK)
    get_url = task_module(task, "ansible.builtin.get_url")
    assert get_url.get("url") == "{{ bash_completion_download_url }}", (
        "the RPM download must use the configured release asset URL"
    )
    assert get_url.get("checksum") == "{{ bash_completion_checksum }}", (
        "the RPM download must verify the configured checksum"
    )
    assert get_url.get("dest") == DOWNLOAD_DEST, (
        "the RPM download must use the installation staging path"
    )
    assert task.get("register") == "bash_completion_download", (
        "the RPM download result must gate the DNF installation"
    )
    assert task.get("become") is True, (
        "the RPM download must run with required privilege"
    )


def test_bash_completion_download_is_bounded_and_retried(
    tasks: list[YamlTask],
) -> None:
    """The GitHub fetch times out explicitly and retries within bounds.

    Without an explicit ``timeout`` the request keeps Ansible's ten second
    default, which is what turned a slow release download into a CI failure;
    without ``until``/``retries`` a transient error fails the converge on the
    first attempt instead of being absorbed.
    """
    task = find_yaml_task(tasks, DOWNLOAD_TASK)
    get_url = task_module(task, "ansible.builtin.get_url")
    assert get_url.get("timeout") == "{{ bash_completion_download_timeout }}", (
        "the RPM download must carry an explicit request timeout"
    )
    assert task.get("until") == "bash_completion_download is succeeded", (
        "the RPM download must retry until the registered result succeeds"
    )
    assert task.get("retries") == "{{ bash_completion_download_retries }}", (
        "the RPM download must bound its retries from the role default"
    )
    assert task.get("delay") == "{{ bash_completion_download_delay }}", (
        "the RPM download must space retries by the role default delay"
    )
    assert not task.get("ignore_errors"), (
        "exhausted retries must fail the deployment, not be ignored"
    )


def test_bash_completion_download_bounds_are_the_shipped_policy(
    defaults: dict[str, object],
) -> None:
    """The retry bound is the repository's standard 30s/3/5s policy."""
    assert defaults.get("bash_completion_download_timeout") == 30, (
        "the download must allow a 30 second request timeout"
    )
    assert defaults.get("bash_completion_download_retries") == 3, (
        "the download must retry three times before failing"
    )
    assert defaults.get("bash_completion_download_delay") == 5, (
        "retries must be spaced by a five second delay"
    )
