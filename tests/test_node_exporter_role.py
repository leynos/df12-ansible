"""Contract tests for the loopback-only node_exporter role.

The role installs a pinned upstream release and a hardened unit. Without a
systemd host these tests pin what must never drift: the exporter listens on
loopback only, the archive is checksum-verified before extraction, and the
dedicated account is not the one a future Prometheus would use. Molecule's
``rocky10-codegraph-daemon`` scenario fetches the metrics over the loopback
socket on real systemd.

Run with::

    make test
"""

from __future__ import annotations

import re
import typing as typ

import pytest
import yaml
from codegraph_engine_unit_render import render
from conftest import REPO_ROOT
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

ROLE_DIR = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/node_exporter"
)
TASKS = load_yaml_tasks(ROLE_DIR / "tasks/main.yml")
DEFAULTS = load_yaml_mapping(ROLE_DIR / "defaults/main.yml")
SITE = yaml.safe_load((REPO_ROOT / "ansible/site.yml").read_text(encoding="utf-8"))


def _unit(**overrides: object) -> str:
    """Render the exporter's system unit.

    Returns
    -------
    str
        The unit body.
    """
    task = find_yaml_task(TASKS, "Install the node_exporter system unit")
    copy = typ.cast("dict[str, object]", task["ansible.builtin.copy"])
    return str(render(copy["content"], {**DEFAULTS, **overrides}))


def _exec_start(unit: str) -> str:
    """Return the unit's joined ``ExecStart`` line."""
    joined = unit.replace("\\\n", " ")
    return next(line for line in joined.splitlines() if line.startswith("ExecStart="))


def test_the_exporter_listens_on_loopback_only() -> None:
    """The listen address is fixed; only the port is a variable."""
    command = _exec_start(_unit())
    assert "--web.listen-address=127.0.0.1:9100" in command, (
        "the exporter must bind the loopback address"
    )
    wildcard = ".".join(["0"] * 4)
    assert wildcard not in command, "no wildcard address may appear"
    assert "node_exporter_listen_address" not in str(DEFAULTS), (
        "the address must not be configurable"
    )


def test_the_textfile_collector_reads_the_published_directory() -> None:
    """The collector directory is the one the sampler writes."""
    assert (
        "--collector.textfile.directory=/var/lib/node_exporter/textfile_collector"
        in _exec_start(_unit())
    ), "the unit must read the textfile directory"


@pytest.mark.parametrize(
    ("directive", "value"),
    [
        ("User", "node_exporter"),
        ("NoNewPrivileges", "yes"),
        ("CapabilityBoundingSet", ""),
        ("ProtectSystem", "strict"),
        ("ProtectHome", "yes"),
        ("PrivateTmp", "yes"),
        ("PrivateDevices", "yes"),
        ("MemoryMax", "256M"),
    ],
)
def test_the_unit_is_hardened_and_bounded(directive: str, value: str) -> None:
    """The exporter runs unprivileged, sandboxed and bounded."""
    lines = dict(
        line.split("=", 1)
        for line in _unit().replace("\\\n", " ").splitlines()
        if "=" in line and not line.startswith("#")
    )
    assert lines[directive] == value, f"{directive} must be {value!r}"


def test_the_dedicated_account_is_not_prometheus() -> None:
    """A future Prometheus's account must not share the exporter's."""
    assert DEFAULTS["node_exporter_user"] == "node_exporter", (
        "expected DEFAULTS['node_exporter_user'] == 'node_exporter'"
    )
    assert DEFAULTS["node_exporter_group"] == "node_exporter", (
        "expected DEFAULTS['node_exporter_group'] == 'node_exporter'"
    )
    user = typ.cast(
        "dict[str, object]",
        find_yaml_task(TASKS, "Create the node_exporter user")["ansible.builtin.user"],
    )
    assert user["shell"] == "/usr/sbin/nologin", "the account cannot log in"
    assert user["create_home"] is False, "the account has no home"
    assert user["system"] is True, "the account is a system account"


def test_the_download_is_pinned_and_checksummed() -> None:
    """The archive is a versioned release URL with a committed digest."""
    get_url = typ.cast(
        "dict[str, str]",
        find_yaml_task(TASKS, "Download the pinned node_exporter release archive")[
            "ansible.builtin.get_url"
        ],
    )
    assert get_url["checksum"] == "{{ node_exporter_checksum }}", (
        "expected get_url['checksum'] == '{{ node_exporter_checksum }}'"
    )
    assert "/releases/download/v{{ node_exporter_version }}/" in typ.cast(
        "str", DEFAULTS["node_exporter_download_url"]
    ), (
        "expected '/releases/download/v{{ node_exporter_version }}/' in DEFAULTS['node_exporter_download_url']"
    )
    for arch, digest in typ.cast(
        "dict[str, str]", DEFAULTS["node_exporter_checksums"]
    ).items():
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), (
            f"{arch} needs a committed SHA-256"
        )
    architectures = typ.cast("dict[str, str]", DEFAULTS["node_exporter_arch_map"])
    assert set(architectures.values()) == set(
        typ.cast("dict[str, str]", DEFAULTS["node_exporter_checksums"])
    ), "every mapped architecture has a digest"


def test_only_the_exporter_binary_is_extracted() -> None:
    """Nothing else in the archive reaches the host."""
    unarchive = typ.cast(
        "dict[str, object]",
        find_yaml_task(
            TASKS,
            "Extract the node_exporter binary into the versioned install directory",
        )["ansible.builtin.unarchive"],
    )
    assert unarchive["extra_opts"] == [
        "--strip-components=1",
        "{{ node_exporter_archive_name }}/node_exporter",
    ], "extraction must name the single binary"


def test_the_site_playbook_runs_the_role_in_the_host_play() -> None:
    """The exporter is provisioned with the host, not the owner's play."""
    host_play = next(
        play
        for play in SITE
        if play.get("name") == "Configure development environment on servers"
    )
    roles = [
        role if isinstance(role, str) else role.get("role")
        for role in host_play["roles"]
    ]
    assert "node_exporter" in roles, "the host play must include node_exporter"


def test_disabling_the_role_stops_the_exporter_without_removing_it() -> None:
    """A disabled exporter is stopped and disabled; its files stay."""
    task = find_yaml_task(TASKS, "Stop and disable node_exporter")
    systemd = typ.cast("dict[str, object]", task["ansible.builtin.systemd"])
    assert (systemd["enabled"], systemd["state"]) == (False, "stopped"), (
        "expected (systemd['enabled'], systemd['state']) == (False, 'stopped')"
    )


def _expression_environment() -> NativeEnvironment:
    """Build a native Jinja environment with Ansible's ``regex`` test stubbed.

    Returns
    -------
    NativeEnvironment
        An environment that evaluates the role's assertion expressions.
    """
    environment = NativeEnvironment()
    environment.tests["regex"] = lambda value, pattern, match_type="search": bool(
        getattr(re, match_type)(pattern, str(value))
    )
    return environment


def _port_is_accepted(port: object) -> bool:
    """Evaluate the architecture-and-port assertion for ``port``.

    Returns
    -------
    bool
        Whether every ``that`` expression holds.
    """
    task = find_yaml_task(TASKS, "Assert node_exporter supports the host architecture")
    expressions = typ.cast(
        "list[str]",
        typ.cast("dict[str, object]", task["ansible.builtin.assert"])["that"],
    )
    variables = {
        "node_exporter_arch": "amd64",
        "node_exporter_checksum": "sha256:x",
        "node_exporter_listen_port": port,
    }
    environment = _expression_environment()
    return all(
        environment.from_string("{{ " + expression + " }}").render(variables)
        for expression in expressions
    )


@pytest.mark.parametrize(
    ("port", "is_accepted"),
    [
        (9100, True),
        (1, True),
        (65535, True),
        (65536, False),
        (70000, False),
        (99999, False),
        (0, False),
        ("9100", True),
        ("abc", False),
    ],
)
def test_the_listen_port_must_be_a_valid_tcp_port(
    port: object, is_accepted: bool
) -> None:
    """Ports above 65535 are refused as well as malformed ones."""
    assert _port_is_accepted(port) is is_accepted, f"port {port!r} verdict"


def _start_state(*, is_unit_changed: bool, is_update_pending: bool) -> object:
    """Evaluate the state the start task asks systemd for.

    Returns
    -------
    object
        ``started`` or ``restarted``.
    """
    task = find_yaml_task(TASKS, "Enable and start node_exporter")
    systemd = typ.cast("dict[str, object]", task["ansible.builtin.systemd"])
    variables = {
        "node_exporter_unit_write": {"changed": is_unit_changed},
        "node_exporter_pending_update": {"stat": {"exists": is_update_pending}},
    }
    environment = NativeEnvironment()
    return environment.from_string(str(systemd["state"])).render(variables)


@pytest.mark.parametrize(
    ("is_unit_changed", "is_update_pending", "state"),
    [
        (False, False, "started"),
        (True, False, "restarted"),
        # An earlier run wrote the unit and then failed before the restart:
        # the file is unchanged now, yet the running exporter is stale.
        (False, True, "restarted"),
        (True, True, "restarted"),
    ],
)
def test_a_pending_update_is_restarted_even_when_the_unit_is_unchanged(
    *, is_unit_changed: bool, is_update_pending: bool, state: str
) -> None:
    """A failed reload or restart is retried, and a clean run stays idempotent."""
    assert (
        _start_state(
            is_unit_changed=is_unit_changed, is_update_pending=is_update_pending
        )
        == state
    ), "the restart decision follows the unit and the pending marker"


def test_the_pending_marker_brackets_the_reload_and_restart() -> None:
    """The marker is set before the reload and cleared only after the start."""
    names = [task["name"] for task in TASKS if "name" in task]
    order = [
        names.index(name)
        for name in (
            "Install the node_exporter system unit",
            "Mark the node_exporter update as pending",
            "Check for a pending node_exporter update",
            "Reload system units for node_exporter",
            "Enable and start node_exporter",
            "Clear the pending node_exporter update",
        )
    ]
    assert order == sorted(order), "the marker must bracket reload and restart"
    reload_task = find_yaml_task(TASKS, "Reload system units for node_exporter")
    assert any(
        "node_exporter_pending_update" in str(condition)
        for condition in typ.cast("list[object]", reload_task["when"])
    ), "a pending update must reload the manager again"
