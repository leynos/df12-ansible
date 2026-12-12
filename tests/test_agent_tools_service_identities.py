"""Contract tests for the dedicated-user CodeGraph entry points.

The `agent_tools` role gains three focused entry points — `service_identities`,
`lody_storage` and `codegraph_engine` — that a root play runs outside the
owner's user environment. Each declares its arguments in
`meta/argument_specs.yml`, which Ansible validates when a play names the entry
point without a file extension. Validation checks the declared arguments; it
does not reject a misspelt play variable.

These tests pin the declarations against `defaults/main.yml`, and pin the fixed
deployment constants in `vars/main.yml` to the values the managed launcher, the
systemd unit and the Molecule fixtures hard-code. They read YAML rather than
provision a host, so they catch contract drift without root or systemd.

Run with::

    uv run pytest tests/test_agent_tools_service_identities.py
"""

import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
DEFAULTS = ROLE_DIR / "defaults/main.yml"
CONSTANTS = ROLE_DIR / "vars/main.yml"
SPECS = ROLE_DIR / "meta/argument_specs.yml"
TASKS_DIR = ROLE_DIR / "tasks"
STORAGE_ROOT_CHECK = (
    "Require the shared Lody storage root when shared storage is enabled"
)
# Options the caller must supply but that cannot be `required: true`, because
# only some runs need them; the entry point asserts them in its first task.
ASSERTED_BY_ENTRY_POINT = frozenset({"agent_tools_lody_shared_storage_root"})
ENTRY_POINTS = ("service_identities", "lody_storage", "codegraph_engine")


def _specs() -> dict[str, typ.Any]:
    """Return every declared argument-spec entry point."""
    return typ.cast("dict[str, typ.Any]", load_yaml_mapping(SPECS)["argument_specs"])


def _options(entry_point: str) -> dict[str, typ.Any]:
    """Return one entry point's declared options."""
    specs = _specs()
    assert entry_point in specs, (
        f"{entry_point!r} must be declared for `tasks_from: {entry_point}`; "
        f"declared entry points are {sorted(specs)!r}"
    )
    return typ.cast("dict[str, typ.Any]", specs[entry_point]["options"])


@pytest.mark.parametrize("entry_point", ENTRY_POINTS)
def test_declared_defaults_match_the_role_defaults(entry_point: str) -> None:
    """Every declared default equals the role default it documents.

    The argument spec is the contract an operator reads, and the role default
    is what actually renders. A mismatch would document a value the role never
    uses, so the test compares them for every declared option that names a
    default and exists in `defaults/main.yml`.
    """
    defaults = load_yaml_mapping(DEFAULTS)
    mismatches = {
        name: (option["default"], defaults.get(name))
        for name, option in _options(entry_point).items()
        if "default" in option
        and name in defaults
        and option["default"] != defaults[name]
    }
    assert not mismatches, (
        f"argument spec {entry_point!r} documents defaults the role does not use: "
        f"{mismatches!r}"
    )


@pytest.mark.parametrize("entry_point", ENTRY_POINTS)
def test_every_declared_option_is_a_role_variable(entry_point: str) -> None:
    """Each declared option names a variable the role actually defines.

    A declared option that no default defines would reject nothing and read as
    undefined at use time, unless the caller must supply it: a `required`
    option has no role default by design. Fixed deployment constants are
    excluded because they live in `vars/main.yml`.
    """
    defaults = load_yaml_mapping(DEFAULTS)
    constants = load_yaml_mapping(CONSTANTS)
    undeclared = sorted(
        name
        for name, option in _options(entry_point).items()
        if name not in defaults
        and name not in constants
        and name not in ASSERTED_BY_ENTRY_POINT
        and option.get("required") is not True
    )
    assert not undeclared, (
        f"argument spec {entry_point!r} declares options with no role value: "
        f"{undeclared!r}"
    )


def test_shared_storage_switches_default_to_the_fail_closed_side() -> None:
    """Shared storage and migration both stay opt-in by default.

    A role default that opted into shared storage would bind-mount over an
    operator's populated data directory on first converge, and a default that
    opted into migration would stop the Lody daemon unasked. Both must be
    false until a group or host variable deliberately enables them.
    """
    defaults = load_yaml_mapping(DEFAULTS)
    assert defaults["agent_tools_lody_shared_storage_enabled"] is False, (
        "shared storage must be opt-in; a bare converge must not create or mount it"
    )
    assert defaults["agent_tools_lody_storage_migrate"] is False, (
        "migration must be opt-in; a bare converge must not stop the Lody daemon"
    )
    assert "agent_tools_lody_shared_storage_root" not in defaults, (
        "the role must not choose the storage volume for its caller"
    )
    for entry_point in ("lody_storage", "codegraph_engine"):
        assert "required_if" not in _specs()[entry_point], (
            "an entry point's required_if fails the argument-spec schema; "
            f"{entry_point} must assert the root in its tasks instead"
        )
        first = load_yaml_tasks(TASKS_DIR / f"{entry_point}.yml")[0]
        assert first["name"] == STORAGE_ROOT_CHECK, (
            f"{entry_point} must check the storage root before anything else"
        )
        assert first["when"] == "agent_tools_lody_shared_storage_enabled | bool", (
            f"{entry_point} must require the root only when shared storage is on"
        )


MEMORY_HIGH = "agent_tools_codegraph_daemon_memory_high"
MEMORY_MAX = "agent_tools_codegraph_daemon_memory_max"
MEMORY_SWAP_MAX = "agent_tools_codegraph_daemon_memory_swap_max"


def test_memory_defaults_bound_the_engine_without_a_throttle() -> None:
    """The shipped policy is a hard ceiling with swap excluded.

    Above ``MemoryHigh`` the kernel throttles every allocation until the cgroup
    reclaims memory, and the engine's anonymous working set cannot be reclaimed
    once host swap is full, so a throttle wedges the engine instead of bounding
    it (issue 426). The defaults therefore omit ``MemoryHigh``, keep a hard
    ``MemoryMax`` the kernel can kill at, and disable swap so the engine
    reaches that ceiling rather than exhausting host swap.

    Whether each default parses at all is pinned against the role's own gate in
    ``test_agent_tools_codegraph_engine_memory.py``, which also keeps the
    defaults in parity with the argument spec. The ordering rule for an
    operator-set throttle is covered by the real-role validation tests in
    ``test_agent_tools_codegraph_engine_validation_behaviour.py``.
    """
    defaults = load_yaml_mapping(DEFAULTS)
    high = _size(defaults, MEMORY_HIGH)
    maximum = _size(defaults, MEMORY_MAX)
    assert not high, "the default must omit MemoryHigh, the point that wedged a host"
    assert maximum == "32G", "the hard ceiling must be 32 GiB"
    assert defaults[MEMORY_SWAP_MAX] == "0", (
        "the engine must not be allowed to push host swap to exhaustion"
    )
    swap_option = _options("codegraph_engine")[MEMORY_SWAP_MAX]
    assert swap_option["default"] == defaults[MEMORY_SWAP_MAX] == "0", (
        "the argument spec must document the shipped no-swap default"
    )


def _size(defaults: dict[str, object], name: str) -> str:
    """Return one default, asserting it is a string as every size must be."""
    value = defaults[name]
    assert isinstance(value, str), f"{name} must be a size string, got {value!r}"
    return value


def test_deployment_constants_name_the_dedicated_engine() -> None:
    """The fixed constants match ADR 016 and the paths the launcher uses.

    The engine user, group, home, unit, socket and install directory are not
    tunable: the managed launcher and the Molecule fixtures hard-code the same
    values, so a change here must be a deliberate, coordinated one. The test
    pins them so a silent rename cannot split the engine and its clients.
    """
    constants = load_yaml_mapping(CONSTANTS)
    expected = {
        "agent_tools_codegraph_engine_user": "codegraph",
        "agent_tools_codegraph_engine_group": "lody",
        "agent_tools_codegraph_engine_home": "/var/lib/codegraph",
        "agent_tools_codegraph_engine_unit": "codegraph-engine.service",
        "agent_tools_codegraph_engine_socket": "/run/codegraph/cg-engine.sock",
        "agent_tools_codegraph_engine_install_dir": "/opt/codegraph/bin",
        "agent_tools_codegraph_engine_version": "0.21.0",
    }
    mismatches = {
        name: (constants.get(name), value)
        for name, value in expected.items()
        if constants.get(name) != value
    }
    assert not mismatches, (
        "the fixed engine constants must match ADR 016 and the managed launcher; "
        f"got (actual, expected) {mismatches!r}"
    )


def test_the_engine_socket_sits_under_its_runtime_directory() -> None:
    """The socket path's parent is the unit's `RuntimeDirectory=`.

    systemd removes the runtime directory when the unit stops, so a socket path
    outside it would survive a stop and look attachable while no engine listens.
    """
    constants = load_yaml_mapping(CONSTANTS)
    socket_path = Path(str(constants["agent_tools_codegraph_engine_socket"]))
    assert socket_path.parent.parent == Path("/run"), (
        "a system unit's RuntimeDirectory= lands directly under /run, so "
        f"{socket_path} cannot be correct"
    )
    assert socket_path.parent.name == "codegraph", (
        "the socket's parent must be the unit's RuntimeDirectory= name"
    )
