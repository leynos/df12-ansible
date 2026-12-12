"""Behaviour tests for the engine entry point's early refusals.

The dedicated engine's entry point writes root-owned files under ``/opt`` and
``/etc``, so its successful path is proved by the Molecule scenario rather than
by an unprivileged harness. What the harness can prove is the opposite: an
invalid limit or an unsupported host stops the run at its gate, before the
first task that would touch the host, and before any service-manager call.
Each case applies ``codegraph_engine.yml`` through the shared harness and reads
the failing task from Ansible's own output.
"""

import os
import pwd
from pathlib import Path

import pytest
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    read_logged_argv,
    run_agent_tools_role,
)

FIRST_WRITE_TASK = "Install the CodeGraph engine staging tools"


def _has_account(name: str) -> bool:
    """Return whether the host's password database has *name*."""
    try:
        pwd.getpwnam(name)
    except KeyError:
        return False
    return True


# Fact gathering asks the service manager for its version; that read-only probe
# precedes every role task and says nothing about the engine.
FACT_PROBE = ["--version"]


def _refuse(
    tmp_path: Path, variables: tuple[tuple[str, object], ...]
) -> tuple[str, list[list[str]]]:
    """Apply the engine entry point, require failure, return output and calls."""
    config = AgentToolsRoleRunConfig(
        tmp_path=tmp_path,
        home_dir=tmp_path / "home",
        role_tasks_from="codegraph_engine.yml",
        manage_codegraph_daemon=True,
        extra_variables=(("agent_tools_home", str(tmp_path / "home")), *variables),
    )
    result = run_agent_tools_role(config)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    calls = read_logged_argv(tmp_path / "systemctl.jsonl")
    return output, [call for call in calls if call != FACT_PROBE]


def _assert_refused_before_writing(
    output: str, calls: list[list[str]], category: str
) -> None:
    """Require *category*, no host-write task, and no manager call."""
    assert category in output, output
    assert FIRST_WRITE_TASK not in output, (
        "the run must stop before the first task that writes to the host"
    )
    assert calls == [], f"a refused run must not reach systemd; saw {calls!r}"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("agent_tools_codegraph_daemon_cpu_weight", 0, id="weight-zero"),
        pytest.param("agent_tools_codegraph_daemon_cpu_quota", "400", id="quota-bare"),
        pytest.param(
            "agent_tools_codegraph_daemon_cpu_quota", "9" * 5000 + "%", id="quota-long"
        ),
    ],
)
def test_invalid_cpu_limit_is_refused_before_any_write(
    tmp_path: Path, variable: str, value: object
) -> None:
    """A CPU limit systemd would ignore stops the run at its gate.

    The overlong quota is the case a range check alone would pass, because
    Jinja's ``int`` returns 0 for a number Python refuses to convert.
    """
    output, calls = _refuse(tmp_path, ((variable, value),))
    _assert_refused_before_writing(
        output, calls, "[codegraph-daemon-invalid-cpu-limit]"
    )


@pytest.mark.parametrize("value", [63, 1048577, "256k"], ids=str)
def test_invalid_descriptor_cap_is_refused_before_any_write(
    tmp_path: Path, value: object
) -> None:
    """A descriptor cap outside 64-1048576 stops the run at its gate."""
    output, calls = _refuse(
        tmp_path, (("agent_tools_codegraph_daemon_nofile_limit", value),)
    )
    _assert_refused_before_writing(
        output, calls, "[codegraph-daemon-invalid-nofile-limit]"
    )


@pytest.mark.parametrize("value", ["512MiB", "8GB", "0G"])
def test_invalid_memory_limit_is_refused_before_any_write(
    tmp_path: Path, value: str
) -> None:
    """A memory limit systemd would drop stops the run at its gate.

    ``512MiB`` and ``8GB`` look reasonable but systemd's parser takes only a
    single-letter suffix, and a zero limit is refused outright.
    """
    output, calls = _refuse(
        tmp_path, (("agent_tools_codegraph_daemon_memory_max", value),)
    )
    _assert_refused_before_writing(
        output, calls, "[codegraph-engine-invalid-memory-limit]"
    )


def test_a_ceiling_above_host_memory_is_refused_before_any_write(
    tmp_path: Path,
) -> None:
    """A hard ceiling above the host's total RAM stops the run at its gate.

    The role compares a measured ceiling with the gathered memory fact, so a
    host with less RAM than the ceiling cannot be provisioned into a policy
    that reserves nothing for other workloads.
    """
    output, calls = _refuse(
        tmp_path,
        (
            ("agent_tools_codegraph_daemon_memory_max", "1000T"),
            ("agent_tools_codegraph_daemon_memory_max_above_host_allowed", False),
        ),
    )
    _assert_refused_before_writing(
        output, calls, "[codegraph-engine-memory-max-above-host]"
    )


@pytest.mark.skipif(
    os.geteuid() == 0, reason="a privileged run would write to the real host"
)
def test_the_host_fit_override_allows_a_large_ceiling(tmp_path: Path) -> None:
    """The explicit override lets a deliberate exception pass the host-fit gate.

    The fixture scenario needs the production default ceiling while its
    container reports a smaller runner's memory, so the documented exception
    must reach the first host write rather than being refused.
    """
    output, _calls = _refuse(
        tmp_path,
        (
            ("agent_tools_codegraph_daemon_memory_max", "1000T"),
            ("agent_tools_codegraph_daemon_memory_max_above_host_allowed", True),
        ),
    )
    assert "[codegraph-engine-memory-max-above-host]" not in output, output
    assert FIRST_WRITE_TASK in output, "the override must let the run continue"


@pytest.mark.parametrize("value", ["0G", "0B", "0K", "512MiB", "8GB", "80%", "-1"])
def test_invalid_swap_limit_is_refused_before_any_write(
    tmp_path: Path, value: str
) -> None:
    """A swap value systemd would drop, or the role does not document, stops the run.

    ``0G`` and ``0B`` parse to zero bytes and systemd actually honours them for
    ``MemorySwapMax=``; the role documents only the literal ``0`` as the
    no-swap value, so the other zero forms are refused rather than rendered
    into a unit the guide never describes. ``512MiB`` and ``8GB`` use suffixes
    systemd's parser does not take, and a percentage is refused because systemd
    257 scales it against physical memory rather than swap.
    """
    output, calls = _refuse(
        tmp_path, (("agent_tools_codegraph_daemon_memory_swap_max", value),)
    )
    _assert_refused_before_writing(
        output, calls, "[codegraph-engine-invalid-memory-limit]"
    )


@pytest.mark.skipif(
    os.geteuid() == 0, reason="a privileged run would write to the real host"
)
@pytest.mark.parametrize("value", ["", "0", "1G", "infinity"])
def test_a_supported_swap_limit_passes_the_gate(tmp_path: Path, value: str) -> None:
    """A supported swap value passes, and the run goes on to its first write.

    The literal ``0`` is the value that disables swap; the other cases prove
    the shared size grammar's non-percentage forms reach this directive too,
    and that an empty value omits it. The unprivileged harness then stops at
    the first root-owned directory, so reaching that task is the evidence the
    gate let the value through.
    """
    output, _calls = _refuse(
        tmp_path, (("agent_tools_codegraph_daemon_memory_swap_max", value),)
    )
    assert "[codegraph-engine-invalid-memory-limit]" not in output, output
    assert FIRST_WRITE_TASK in output, "the run must reach its first host write"


@pytest.mark.skipif(
    os.geteuid() == 0, reason="a privileged run would write to the real host"
)
@pytest.mark.parametrize(
    ("value", "label"),
    [(0, "numeric"), ("0", "string")],
    ids=["numeric-zero", "string-zero"],
)
def test_the_entry_point_accepts_either_zero_form(
    tmp_path: Path, value: object, label: str
) -> None:
    """Both a numeric and a string zero reach the first host write.

    The argument spec declares the swap control as ``str``, and the
    extensionless entry point is where Ansible validates that spec. This pins
    the observed contract: an integer ``0`` is converted to ``"0"`` rather than
    rejected, so an inventory may write either form.
    """
    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=tmp_path / "home",
            role_tasks_from="codegraph_engine",
            manage_codegraph_daemon=True,
            extra_variables=(
                ("agent_tools_home", str(tmp_path / "home")),
                ("agent_tools_codegraph_daemon_memory_swap_max", value),
            ),
        )
    )
    output = result.stdout + result.stderr
    assert "[codegraph-engine-invalid-memory-limit]" not in output, output
    assert FIRST_WRITE_TASK in output, (
        f"the {label} zero must pass the argument spec and the memory gate"
    )


def test_unsupported_architecture_is_refused_before_any_write(tmp_path: Path) -> None:
    """A host with no published engine binary stops the run at its gate."""
    output, calls = _refuse(tmp_path, (("ansible_architecture", "riscv64"),))
    _assert_refused_before_writing(
        output, calls, "[codegraph-daemon-unsupported-architecture]"
    )


@pytest.mark.parametrize(
    ("high", "maximum"),
    [
        pytest.param("12G", "8G", id="bytes-inverted"),
        pytest.param("infinity", "8G", id="unbounded-throttle"),
        pytest.param("8G", "1G", id="suffix-units-compared"),
    ],
)
def test_an_inverted_memory_pair_is_refused_before_any_write(
    tmp_path: Path, high: str, maximum: str
) -> None:
    """A throttle above the ceiling never throttles, so it stops the run.

    systemd applies the two limits independently and does not enforce their
    order, so the role compares them itself.
    """
    output, calls = _refuse(
        tmp_path,
        (
            ("agent_tools_codegraph_daemon_memory_high", high),
            ("agent_tools_codegraph_daemon_memory_max", maximum),
        ),
    )
    _assert_refused_before_writing(
        output, calls, "[codegraph-engine-inverted-memory-limit]"
    )


@pytest.mark.skipif(
    os.geteuid() == 0, reason="a privileged run would write to the real host"
)
@pytest.mark.parametrize(
    ("high", "maximum"),
    [
        pytest.param("", "32G", id="defaults"),
        pytest.param("8G", "8G", id="equal"),
        pytest.param("512M", "1G", id="mixed-suffixes"),
        pytest.param("", "1G", id="throttle-unset"),
        pytest.param("8G", "infinity", id="unbounded-ceiling"),
    ],
)
def test_an_ordered_memory_pair_passes_the_gate(
    tmp_path: Path, high: str, maximum: str
) -> None:
    """An ordered pair passes, and the run goes on to its first write.

    The harness runs unprivileged, so it then stops at the first root-owned
    directory; reaching that task is what proves the gate let the pair through.
    """
    output, _calls = _refuse(
        tmp_path,
        (
            ("agent_tools_codegraph_daemon_memory_high", high),
            ("agent_tools_codegraph_daemon_memory_max", maximum),
        ),
    )
    assert "[codegraph-engine-inverted-memory-limit]" not in output, output
    assert FIRST_WRITE_TASK in output, "the run must reach its first host write"


@pytest.mark.skipif(
    _has_account("codegraph"), reason="the host already has a codegraph account"
)
def test_a_dry_run_without_the_engine_user_ends_cleanly(tmp_path: Path) -> None:
    """Check mode on a host the identities play has not reached must not fail.

    Later tasks set ownership to the ``codegraph`` account, which the ``file``
    module looks up even in check mode, so the entry point must end the dry
    run for the host and say why rather than error.
    """
    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=tmp_path / "home",
            role_tasks_from="codegraph_engine.yml",
            manage_codegraph_daemon=True,
            check_mode=True,
            extra_variables=(("agent_tools_home", str(tmp_path / "home")),),
        )
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "not modelled by this dry run" in output, output
    assert FIRST_WRITE_TASK not in output, "the dry run must end before any write"


@pytest.mark.skipif(
    _has_account("codegraph"), reason="the host already has a codegraph account"
)
def test_a_dry_run_of_the_identities_does_not_fail_on_missing_groups(
    tmp_path: Path,
) -> None:
    """A dry run on a host without the identities must not fail.

    The group tasks only report a change in check mode, so the account tasks
    meet a missing ``lody`` and ``codegraph`` group. That is safe: the
    ``user`` module reports an absent account as a change before it validates
    groups, and the home task finds no existing directory to re-own. This test
    pins that behaviour on a host that has neither group.
    """
    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=tmp_path / "home",
            role_tasks_from="service_identities.yml",
            manage_codegraph_daemon=True,
            check_mode=True,
        )
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
