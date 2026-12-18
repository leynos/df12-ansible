"""Contract tests for the bounded external-download policy.

Every task that fetches an artefact from outside the repository must bound the
attempt, so a stalled connection or a transient upstream outage cannot hang a
converge or fail it on the first packet loss. The policy is:

- the download registers its result, so downstream tasks, success guards, and
  failure diagnostics can all see what happened;
- the task retries until the registered result ``is succeeded``;
- the request carries an explicit ``timeout``;
- ``retries`` and ``delay`` are templated from role-local defaults, so an
  operator can tune the bound without editing the task; and
- those defaults stay positive integers within the policy ceiling (at most 60
  seconds of request timeout, 5 retries, and 30 seconds of delay).

The sweep below enumerates every ``ansible.builtin.get_url`` task under
``ansible/roles`` and the ``df12.workstation`` collection, so a new external download cannot land without the policy,
and each inventoried role is asserted to still contribute one, so renaming or
relocating a task file cannot quietly disable the sweep.

Checksum verification is asserted alongside the bound: retrying a download must
never replace verifying what was fetched, and the URL must stay pinned rather
than tracking a moving ref whose digest cannot be committed. Retry exhaustion
still fails the deployment with the download diagnostics, which is why a
download may not carry ``ignore_errors``.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_ROLES = REPO_ROOT / "ansible/roles"
WORKSTATION_ROLES = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"
# The public roles moved into the collection; the site wrappers stayed behind.
# A new download in either tree must meet the policy.
ROLE_ROOTS = (SITE_ROLES, WORKSTATION_ROLES)

# Both spellings are swept: ansible-lint requires the fully-qualified name, but
# a short-form task would otherwise slip past the sweep while still fetching
# from the network.
GET_URL_MODULES = ("ansible.builtin.get_url", "get_url")

# Role task trees only. ``*/tasks/**`` reaches every task file a role can
# declare, nested includes included, without descending into unrelated role
# content such as a vendored ``.uv-cache`` checkout.
TASK_FILE_GLOB = "*/tasks/**/*.yml"

# The policy ceilings. A role may tune its bound below these, but a value above
# one of them is unbounded in practice and deserves a deliberate review.
TIMEOUT_CEILING = 60
RETRIES_CEILING = 5
DELAY_CEILING = 30

# A value that is exactly one template variable, such as ``"{{ foo_bar }}"``.
VARIABLE_TEMPLATE_RE = re.compile(r"^\{\{\s*([a-z0-9_]+)\s*\}\}$")

# A committed digest, as role defaults record them.
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# Fragments that pin nothing. The artefact and its checksum are bumped
# together, so a URL tracking these could never have a committed digest.
MOVING_REF_FRAGMENTS = ("/latest/", "/master/", "/main/")

# Roles known to fetch an external artefact. Each must keep contributing a
# download to the sweep below.
INVENTORIED_ROLES = (
    "agent_tools",
    "bash_completion",
    "infra_tools",
    "node_packages",
    "packages",
    "rust_crates",
    "rust_glancer",
    "rustup",
    "shellcheck",
    "uv_tools",
)

# Keep the present inventory explicit as well as sweeping the task trees. A
# role cannot silently lose a download when its task is renamed or moved, and a
# new external download must be deliberately added to this reviewer-visible
# inventory in addition to satisfying the generic assertions below.
EXPECTED_DOWNLOADS = frozenset({
    ("agent_tools", "Download context_pack installer"),
    ("bash_completion", "Download the pinned bash-completion RPM"),
    ("infra_tools", "Download and verify the pinned TFLint archive"),
    ("infra_tools", "Download and verify the pinned Conftest archive"),
    ("node_packages", "Download and verify the pinned bun archive"),
    ("packages", "Download the GitHub CLI signing key"),
    (
        "rust_crates",
        "Download the pg-embed-setup-unpriv archive, checked against its sidecar",
    ),
    ("rust_glancer", "Download the release tarball and verify its SHA-256"),
    ("rustup", "Download and verify the pinned rustup-init"),
    ("shellcheck", "Download the pinned ShellCheck release archive"),
    ("uv_tools", "Download and verify the pinned uv archive"),
})

SHIPPED_POLICY_VALUES = {
    "timeout": 30,
    "retries": 3,
    "delay": 5,
}


@dataclasses.dataclass(frozen=True, slots=True)
class _DownloadTask:
    """A discovered external download and its owning role."""

    role: str
    task: YamlTask
    config: dict[str, object]

    @property
    def name(self) -> str:
        """The task name, for diagnostics and test identifiers."""
        return str(self.task.get("name"))

    @property
    def identifier(self) -> str:
        """A stable ``role: task`` label for a failure message."""
        return f"{self.role}: {self.name}"


def _get_url_config(task: YamlTask) -> dict[str, object] | None:
    """Return *task*'s ``get_url`` arguments, or ``None`` if it fetches nothing."""
    for module in GET_URL_MODULES:
        if module in task:
            return task_module(task, module)
    return None


def _download_tasks() -> list[_DownloadTask]:
    """Return every external download declared by a site or workstation role."""
    downloads = [
        _DownloadTask(role=path.relative_to(root).parts[0], task=task, config=config)
        for root in ROLE_ROOTS
        for path in sorted(root.glob(TASK_FILE_GLOB))
        for task in iter_yaml_tasks(load_yaml_tasks(path))
        if (config := _get_url_config(task)) is not None
    ]
    assert downloads, f"expected at least one external download under {ROLE_ROOTS}"
    return downloads


DOWNLOAD_TASKS = _download_tasks()
DOWNLOAD_TASK_IDS = [download.identifier for download in DOWNLOAD_TASKS]


def _roles_defaults(role: str) -> dict[str, object]:
    """Return the parsed ``defaults/main.yml`` mapping for *role*."""
    (root,) = (root for root in ROLE_ROOTS if (root / role).is_dir())
    return load_yaml_mapping(root / role / "defaults/main.yml")


def _resolved_default(download: _DownloadTask, key: str, value: object) -> object:
    """Assert *value* templates one role-local default and return that default.

    Parameters
    ----------
    download : _DownloadTask
        The download under test, supplying the role whose defaults are read.
    key : str
        The task or module argument being resolved, for diagnostics.
    value : object
        The parsed value of that argument, expected to be a single-variable
        template reference.

    Returns
    -------
    object
        The value the referenced role-local default holds.
    """
    assert isinstance(value, str), (
        f"{download.identifier}: {key} must template a role-local default, "
        f"got {value!r}"
    )
    match = VARIABLE_TEMPLATE_RE.match(value)
    assert match is not None, (
        f"{download.identifier}: {key} must template exactly one variable, "
        f"got {value!r}"
    )
    variable = match.group(1)
    expected_variable = f"{download.role}_download_{key}"
    assert variable == expected_variable, (
        f"{download.identifier}: {key} must reference {expected_variable!r}, "
        f"got {variable!r}"
    )
    defaults = _roles_defaults(download.role)
    assert variable in defaults, (
        f"{download.identifier}: {key} references undefined default {variable!r}"
    )
    return defaults[variable]


def _assert_bounded(
    download: _DownloadTask, key: str, value: object, ceiling: int
) -> None:
    """Assert *value* is a positive integer no greater than *ceiling*."""
    assert isinstance(value, int) and not isinstance(value, bool), (
        f"{download.identifier}: {key} must resolve to an integer, got {value!r}"
    )
    assert 0 < value <= ceiling, (
        f"{download.identifier}: {key} must be a positive integer no greater "
        f"than {ceiling}, got {value!r}"
    )


@pytest.mark.parametrize("download", DOWNLOAD_TASKS, ids=DOWNLOAD_TASK_IDS)
def test_external_download_registers_and_guards_its_result(
    download: _DownloadTask,
) -> None:
    """A download registers its result and retries until that result succeeds."""
    register = download.task.get("register")
    assert isinstance(register, str) and register, (
        f"{download.identifier}: the download must register its result"
    )
    assert download.task.get("until") == f"{register} is succeeded", (
        f"{download.identifier}: the download must retry until {register} is succeeded"
    )
    assert not download.task.get("ignore_errors"), (
        f"{download.identifier}: exhausted retries must fail the deployment, "
        f"not be ignored"
    )


@pytest.mark.parametrize("download", DOWNLOAD_TASKS, ids=DOWNLOAD_TASK_IDS)
def test_external_download_templates_its_bound_from_role_defaults(
    download: _DownloadTask,
) -> None:
    """Retries, delay, and request timeout all come from role-local defaults."""
    _resolved_default(download, "retries", download.task.get("retries"))
    _resolved_default(download, "delay", download.task.get("delay"))
    _resolved_default(download, "timeout", download.config.get("timeout"))


@pytest.mark.parametrize("download", DOWNLOAD_TASKS, ids=DOWNLOAD_TASK_IDS)
def test_external_download_bounds_stay_positive_and_bounded(
    download: _DownloadTask,
) -> None:
    """The bound defaults are positive integers within the policy ceiling."""
    for key, value, ceiling in (
        ("timeout", download.config.get("timeout"), TIMEOUT_CEILING),
        ("retries", download.task.get("retries"), RETRIES_CEILING),
        ("delay", download.task.get("delay"), DELAY_CEILING),
    ):
        resolved = _resolved_default(download, key, value)
        _assert_bounded(download, key, resolved, ceiling)
        assert resolved == SHIPPED_POLICY_VALUES[key], (
            f"{download.identifier}: {key} must keep the shipped "
            f"{SHIPPED_POLICY_VALUES[key]!r} policy value, got {resolved!r}"
        )


@pytest.mark.parametrize("download", DOWNLOAD_TASKS, ids=DOWNLOAD_TASK_IDS)
def test_external_download_verifies_a_checksum_from_a_pinned_url(
    download: _DownloadTask,
) -> None:
    """A bounded retry still verifies a committed digest of a pinned artefact."""
    checksum = download.config.get("checksum")
    assert isinstance(checksum, str) and checksum.strip(), (
        f"{download.identifier}: the download must verify a checksum"
    )
    assert SHA256_RE.match(checksum) or "{{" in checksum, (
        f"{download.identifier}: the checksum must be a committed sha256 digest "
        f"or a role default holding one, got {checksum!r}"
    )
    url = str(download.config.get("url"))
    for fragment in MOVING_REF_FRAGMENTS:
        assert fragment not in url, (
            f"{download.identifier}: the download URL must stay pinned, not "
            f"follow {fragment!r}"
        )


@pytest.mark.parametrize("role", INVENTORIED_ROLES)
def test_inventoried_roles_still_contribute_a_download(role: str) -> None:
    """Each role that fetches an external artefact is still swept here."""
    assert any(download.role == role for download in DOWNLOAD_TASKS), (
        f"{role} no longer contributes a download to the bounded-retry sweep; "
        f"move this case with its task file rather than dropping the cover"
    )


def test_external_download_inventory_is_complete() -> None:
    """The structural sweep contains every currently supported external fetch."""
    discovered = {(download.role, download.name) for download in DOWNLOAD_TASKS}
    assert discovered == EXPECTED_DOWNLOADS, (
        "external download inventory changed; add its policy defaults and update "
        f"the explicit contract: expected {EXPECTED_DOWNLOADS!r}, got {discovered!r}"
    )
