"""Contract tests for the CodeGraph engine host-memory ceiling gate.

The role refuses a measured ``MemoryMax`` above the host's total memory,
because a unit limit reserves nothing for other workloads. These tests pin the
gate's inputs, its position before the first host write, and its comparison at
the exact boundaries, including the truncated-fact fallback.
"""

import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from test_yaml_task_utils import find_yaml_task

FIRST_WRITE_TASK = "Install the CodeGraph engine staging tools"


HOST_FIT_TASK = "Verify the CodeGraph engine memory ceiling fits the host"
HOST_TOTAL_TASK = "Record the host memory total in bytes"
MEASURE_TASK = "Measure the CodeGraph engine memory limits"


def test_the_host_fit_gate_refuses_a_ceiling_above_host_memory() -> None:
    """A ceiling above total RAM must fail before the engine touches the host.

    The unit limit reserves nothing for other workloads, so a ceiling above
    the host's memory can exhaust the host before the engine reaches it. The
    gate must read the memory fact, carry its own failure category, run after
    the measurement it depends on, and precede every host write.
    """
    task = find_yaml_task(daemon_tasks(), HOST_FIT_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    names = [entry.get("name") for entry in daemon_tasks()]

    assert "agent_tools_codegraph_host_memory_budget" in str(args["that"]), (
        "the gate must compare the ceiling with the effective memory budget"
    )
    assert "agent_tools_codegraph_daemon_memory_max_above_host_allowed" in str(
        args["that"]
    ), "the gate must honour the documented explicit override"
    assert "[codegraph-engine-memory-max-above-host]" in str(args["fail_msg"]), (
        "the gate must name a stable failure category"
    )
    assert names.index(MEASURE_TASK) < names.index(HOST_FIT_TASK), (
        "the gate must run after the ceiling is measured"
    )
    assert names.index(HOST_TOTAL_TASK) < names.index(HOST_FIT_TASK), (
        "the gate must run after the host total is read"
    )
    assert names.index(HOST_FIT_TASK) < names.index(FIRST_WRITE_TASK), (
        "the gate must fail before the first host write"
    )


class _HostFitCase(typ.NamedTuple):
    """One host-fit comparison: the ceiling, the host total, and the verdict."""

    maximum: object
    host_bytes: int
    exact: bool
    override: bool
    accepted: bool


# Exact totals use `<=`; the truncated-fact fallback passes the exclusive upper
# bound `(memtotal_mb + 1)` MiB and uses `<`.
HOST_FIT_CASES = (
    _HostFitCase(16 * 1024**3, 16 * 1024**3, True, False, True),
    _HostFitCase(16 * 1024**3 + 1, 16 * 1024**3, True, False, False),
    _HostFitCase(16 * 1024**3 + 1, 16 * 1024**3, True, True, True),
    _HostFitCase("", 16 * 1024**3, True, False, True),
    _HostFitCase("infinity", 16 * 1024**3, True, False, True),
    _HostFitCase(16 * 1024**3, 16385 * 1024**2, False, False, True),
    _HostFitCase(16385 * 1024**2, 16385 * 1024**2, False, False, False),
    # A container's root-cgroup limit caps the budget below physical memory.
    _HostFitCase(16 * 1024**3, 8 * 1024**3, True, False, False),
)


@pytest.mark.parametrize("case", HOST_FIT_CASES, ids=lambda case: str(case.maximum))
def test_the_host_fit_gate_compares_the_ceiling_with_the_host_total(
    case: _HostFitCase,
) -> None:
    """The gate must compare the ceiling with the memory budget, at the boundary.

    Evaluating the extracted expression with fixed values rejects an
    implementation that merely mentions both variables while comparing against
    an unrelated constant. Exact totals accept a ceiling equal to the total and
    refuse one byte more; the truncated fallback accepts below its exclusive
    upper bound and refuses at it; the override, empty and `infinity` cases are
    always accepted.
    """
    task = find_yaml_task(daemon_tasks(), HOST_FIT_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    measured = (
        {}
        if not case.maximum
        else {"max": 2**64 - 1 if case.maximum == "infinity" else case.maximum}
    )
    variables = {
        "agent_tools_codegraph_host_memory_budget": case.host_bytes,
        "agent_tools_codegraph_host_memory_budget_exact": case.exact,
        "agent_tools_codegraph_daemon_memory_max": str(case.maximum),
        "agent_tools_codegraph_daemon_memory_max_above_host_allowed": case.override,
        "agent_tools_codegraph_engine_memory_bytes": measured,
    }
    assert evaluate(typ.cast("str", args["that"]), **variables) is case.accepted, (
        f"host-fit verdict for ceiling={case.maximum!r} host={case.host_bytes} "
        f"exact={case.exact} override={case.override} must be {case.accepted}"
    )
