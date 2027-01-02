"""Shared fixtures and constants for repository-level tests."""

import collections.abc as cabc
import dataclasses
import os
import sys
import time
import typing as typ
from pathlib import Path
from types import ModuleType

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_transaction,
    registry_types,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ci_workflow_unit_documents import VALID_WORKFLOW, write_workflow
from documentation_projection import SNAPSHOT_NAMES
from documentation_snapshots import (
    DocumentationPaths,
    DocumentationTexts,
    SnapshotDocument,
    read_text,
)
from guildmaster_command_doubles import stand_in_daemons
from hypothesis import HealthCheck, settings
from role_harness import RoleHarness
from role_harness.conftest import EXAMPLE_MARKER_ROLE
from rust_lsp_plugins_support import load_helper
from systemd_verifier_guard import reject_host_verifier

# Hypothesis fails an example that takes more than 200 ms of wall time, and a
# property whose inputs are slow to draw (HealthCheck.too_slow). On a loaded host
# both measure the load and not the code. Naming no parent keeps the other
# settings already in force, and the health checks already suppressed, such as
# those Hypothesis chooses on a CI host, stay suppressed.
settings.register_profile(
    "df12-ansible",
    deadline=None,
    suppress_health_check={
        *settings().suppress_health_check,
        HealthCheck.too_slow,
    },
)
settings.load_profile("df12-ansible")

pytest_plugins = (
    "test_fake_bun_utils",
    "admission_package_install",
    "buildlimits_manager_refresh_harness",
)

# The admission transition suite runs real Ansible roles and is deliberately
# outside the default unit gate. `--doctest-modules` makes pytest import every
# module under `tests`, including its test functions, so the suite is excluded
# unless the explicit Make target selects it.
collect_ignore: list[str] = []
if not os.environ.get("ADMISSION_TRANSITION_SUITE"):
    collect_ignore.append("admission_transition_suite.py")

# The Rust Glancer qualification suite downloads a release and runs a real
# Claude Code process, so it needs the network, Claude Code and a toolchain. It
# is selected only by `make test-rust-glancer-qualification`.
if not os.environ.get("RUST_GLANCER_QUALIFICATION_SUITE"):
    collect_ignore.extend([
        "rust_glancer_qualification_suite.py",
        "rust_glancer_displacement_suite.py",
    ])

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
WORKSTATION_ROLES: Path = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"
)
AGENT_TOOLS_TASKS: Path = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS: Path = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/tasks/subagent_manifest.yml"
)
# Fixture copy of the neutral subagent manifest. The canonical manifest
# lives in the public agent-helper-scripts repository (agents/subagents.yml)
# and is loaded from that checkout by the agent_tools role at runtime; this
# copy only feeds the module snapshot suites with realistic definitions.
AGENT_TOOLS_SUBAGENT_MANIFEST: Path = REPO_ROOT / "tests/fixtures/subagents.yml"


@pytest.fixture
def workflow_directory(tmp_path: Path) -> Path:
    """Return a directory holding one valid workflow.

    Both CI reader unit-test modules parse controlled documents rather than
    this repository's own workflows, so the document they share is written
    here.

    Parameters
    ----------
    tmp_path
        The per-test temporary directory pytest supplies.

    Returns
    -------
    Path
        The directory, holding ``sample.yml``.
    """
    write_workflow(tmp_path, "sample.yml", VALID_WORKFLOW)
    return tmp_path


@pytest.fixture(scope="session")
def registry_helper() -> ModuleType:
    """Return the shared MCP CLI transaction utility for repository tests.

    Returns
    -------
    ModuleType
        Imported MCP CLI transaction utility shared by repository tests.
    """
    return registry_transaction


@dataclasses.dataclass(frozen=True, slots=True)
class McpCliRegistryTransactionOptions:
    """Optional settings for one shared MCP registry transaction test."""

    max_bytes: int = 1048576
    lock_timeout_seconds: float = 1
    timing: registry_types.LockTimingDependencies | None = None


def update_mcp_cli_registry(
    helper: ModuleType,
    path: Path,
    managed_servers: object,
    *,
    options: McpCliRegistryTransactionOptions | None = None,
) -> dict[str, object]:
    """Run one MCP registry transaction using the role's default contract.

    Returns
    -------
    dict[str, object]
        Bounded result mapping returned by the registry transaction.
    """
    options = options or McpCliRegistryTransactionOptions()
    return typ.cast(
        "dict[str, object]",
        helper.update_registry(
            registry_types.RegistryTransaction(
                registry_path=path,
                lock_path=path.with_suffix(path.suffix + ".lock"),
                max_bytes=options.max_bytes,
                mode=0o600,
                lock_timeout_seconds=options.lock_timeout_seconds,
                timing=options.timing
                or registry_types.LockTimingDependencies(
                    monotonic_clock=time.monotonic,
                    sleeper=time.sleep,
                ),
            ),
            managed_servers,
        ),
    )


@pytest.fixture(autouse=True)
def patch_ansible_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch AnsibleModule exits so repository tests can run modules in-process."""
    monkeypatch.setattr(basic.AnsibleModule, "exit_json", module_test_utils.exit_json)
    monkeypatch.setattr(basic.AnsibleModule, "fail_json", module_test_utils.fail_json)
    monkeypatch.setattr(basic, "_ANSIBLE_ARGS", None)


@pytest.fixture
def guildmaster_stand_ins() -> cabc.Iterator[None]:
    """Stop and reap the guildmaster stand-in daemons a test starts.

    Yields
    ------
    None
        Control to the test, inside the scope that owns its stand-ins.
    """
    with stand_in_daemons():
        yield


@pytest.fixture
def role_harness(tmp_path: Path) -> RoleHarness:
    """Return a function-scoped collection role harness rooted at ``tmp_path``.

    Returns
    -------
    RoleHarness
        Harness configured for the example marker role and temporary root.
    """
    return RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)


@pytest.fixture
def documentation_paths() -> DocumentationPaths:
    """Return documentation paths as injected test boundaries.

    Returns
    -------
    DocumentationPaths
        Repository paths for the documents and their snapshots.
    """
    return DocumentationPaths(
        adr_002=REPO_ROOT / "docs/adrs/adr-0002-collection-boundary.md",
        developers_guide=REPO_ROOT / "docs/developers-guide.md",
        snapshot_dir=REPO_ROOT / "tests/__snapshots__",
    )


@pytest.fixture
def documentation_texts(documentation_paths: DocumentationPaths) -> DocumentationTexts:
    """Read documentation content at the fixture boundary.

    Parameters
    ----------
    documentation_paths : DocumentationPaths
        Injected documentation paths.

    Returns
    -------
    DocumentationTexts
        The ADR-002 and developers' guide sources.
    """
    return DocumentationTexts(
        adr_002=read_text(
            documentation_paths.adr_002,
            "ADR-002 collection-boundary decision",
        ),
        developers_guide=read_text(
            documentation_paths.developers_guide,
            "developers' guide",
        ),
    )


@pytest.fixture
def snapshots(documentation_paths: DocumentationPaths) -> dict[str, SnapshotDocument]:
    """Read documentation snapshots at the fixture boundary.

    Parameters
    ----------
    documentation_paths : DocumentationPaths
        Injected documentation paths.

    Returns
    -------
    dict[str, SnapshotDocument]
        Each registered snapshot, keyed by file name.
    """
    return {
        name: SnapshotDocument(
            name=name,
            path=documentation_paths.snapshot_dir / name,
            content=read_text(
                documentation_paths.snapshot_dir / name, f"snapshot {name}"
            ),
        )
        for name in SNAPSHOT_NAMES
    }


def pytest_sessionstart(session: pytest.Session) -> None:
    """Install the host-verifier prohibition before tests or fixtures run.

    Parameters
    ----------
    session
        The pytest session being started.
    """
    del session
    # Audit hooks run before process creation, even for subprocess.run aliases.
    sys.addaudithook(reject_host_verifier)


@pytest.fixture(scope="session")
def rust_lsp_plugins() -> ModuleType:
    """Load the Rust Glancer role's plugin helper, which is not a package.

    Returns
    -------
    ModuleType
        The imported helper.
    """
    return load_helper()


@pytest.fixture
def aged_by_mtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a scratch-sweep fixture be old by its modification times alone.

    The sweep also reads the change time, which no test can set in the past.
    """
    from scratch_sweep import tree

    monkeypatch.setattr(tree, "last_changed", lambda status: status.st_mtime)
