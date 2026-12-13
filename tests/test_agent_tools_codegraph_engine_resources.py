"""Contract and property tests for the CodeGraph engine CPU limits.

The suite pins the resource-control drop-in the ``agent_tools`` role writes
beside the system unit ``codegraph-engine.service``: the documented defaults,
the drop-in path and guards, and the validation gate that rejects values
systemd would ignore.
The property tests evaluate the role's own validation expressions against an
independent model of the ``CPUWeight=`` and ``CPUQuota=`` grammars, so a
regression in either regular expression surfaces without a systemd host.
"""

import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from conftest import REPO_ROOT
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping

AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
MANAGED_CONDITION = "agent_tools_manage_codegraph_daemon | bool"
DROPIN_DIRECTORY = "/etc/systemd/system/{{ agent_tools_codegraph_engine_unit }}.d"
DROPIN_DIRECTORY_ARGS = {
    "path": DROPIN_DIRECTORY,
    "state": "directory",
    "owner": "root",
    "group": "root",
    "mode": "0755",
}
VALIDATION_TASK = "Verify CodeGraph engine CPU limits"
DIRECTORY_TASK = "Create the CodeGraph engine drop-in directory"
DROPIN_TASK = "Install the CodeGraph engine resource-control drop-in"
UNIT_TASK = "Install the CodeGraph engine system unit"
FIRST_WRITE_TASK = "Install the CodeGraph engine staging tools"
WEIGHT_VARIABLE = "agent_tools_codegraph_daemon_cpu_weight"
QUOTA_VARIABLE = "agent_tools_codegraph_daemon_cpu_quota"
NOFILE_VARIABLE = "agent_tools_codegraph_daemon_nofile_limit"
MAX_CPU_WEIGHT = 10000
# systemd 257 ignores a larger CPUQuota= (INT_MAX / 100 percent) with a warning.
MAX_CPU_QUOTA_PERCENT = 21474836


def _validation_expressions() -> tuple[str, str]:
    """Return the role's weight and quota validation expressions."""
    task = find_yaml_task(daemon_tasks(), VALIDATION_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    weight, quota = typ.cast("list[str]", args["that"])
    return weight, quota


def _accepts(expression: str, value: object) -> bool:
    """Return whether the role's validation *expression* accepts *value*."""
    return evaluate(expression, **{WEIGHT_VARIABLE: value, QUOTA_VARIABLE: value})


def _systemd_accepts_weight(value: object) -> bool:
    """Return whether *value* is an unset, ``idle``, or 1-10000 CPU weight."""
    match value:
        case bool():
            return False
        case int():
            return 1 <= value <= MAX_CPU_WEIGHT
        case "" | "idle":
            return True
        case _:
            text = str(value)
            return (
                text.isascii()
                and text.isdigit()
                and text[0] != "0"
                and int(text) <= MAX_CPU_WEIGHT
            )


def _systemd_accepts_quota(value: object) -> bool:
    """Return whether *value* is unset or a whole percentage systemd honours."""
    text = str(value)
    if not text:
        return True
    digits = text.removesuffix("%")
    return (
        text.endswith("%")
        and digits.isascii()
        and digits.isdigit()
        and digits[0] != "0"
        and len(digits) <= len(str(MAX_CPU_QUOTA_PERCENT))
        and int(digits) <= MAX_CPU_QUOTA_PERCENT
    )


def _weight_candidates() -> st.SearchStrategy[object]:
    """Return weight inputs spanning valid, boundary, and malformed values."""
    return st.one_of(
        st.integers(min_value=-5, max_value=MAX_CPU_WEIGHT + 5),
        st.integers().map(str),
        st.sampled_from(("", "idle", "IDLE", "0", "010", "25%", "25 ", " 25")),
        st.booleans(),
        st.none(),
        st.text(max_size=8),
    )


def _quota_candidates() -> st.SearchStrategy[object]:
    """Return quota inputs spanning valid, boundary, and malformed values."""
    return st.one_of(
        st.integers(min_value=-5, max_value=5000).map(lambda value: f"{value}%"),
        st.integers(min_value=0, max_value=5000),
        # Straddle the overflow bound, where systemd starts ignoring the value.
        st.integers(
            min_value=MAX_CPU_QUOTA_PERCENT - 3, max_value=MAX_CPU_QUOTA_PERCENT + 3
        ).map(lambda value: f"{value}%"),
        st.integers(min_value=10**9, max_value=10**30).map(lambda v: f"{v}%"),
        # Beyond Python's integer-conversion digit limit, where Jinja's
        # ``int(0)`` silently returns 0 instead of the number.
        st.integers(min_value=4300, max_value=6000).map(lambda n: "9" * n + "%"),
        st.sampled_from(("", "400", "0%", "04%", "4.5%", "400 %", "400%%", "%")),
        st.none(),
        st.text(max_size=8),
    )


def test_cpu_limit_defaults_match_the_measured_policy() -> None:
    """Protect the CPU limits proven on the saturated host.

    The defaults must hold the measured policy: a weight of 25 against the
    kernel default of 100, and a quota of eight logical CPUs, raised from the
    operator's original four after MCP start-up starved under background
    embedding (#420). The test passes when both defaults hold those values.

    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    assert defaults[WEIGHT_VARIABLE] == 25, (
        "the engine must default to a quarter of the kernel's CPU weight"
    )
    assert defaults[QUOTA_VARIABLE] == "800%", (
        "the engine must default to eight logical CPUs of execution time"
    )
    assert defaults[NOFILE_VARIABLE] == 4096, (
        "the engine must default to a descriptor cap with wide headroom over "
        "the 234 descriptors it once exhausted"
    )


def test_dropin_is_written_beside_the_managed_unit() -> None:
    """Protect the drop-in path, registration, and ownership guards.

    The directory and drop-in must live under the root-owned
    ``/etc/systemd/system/codegraph-engine.service.d``, follow the unit
    install, run only while the role owns the engine, and register the change state the lifecycle
    reads. Check mode must skip the write only when the directory itself is
    still pending. The test passes when every path, register, and condition
    matches.

    """
    tasks = daemon_tasks()
    names = [task.get("name") for task in tasks]
    directory = find_yaml_task(tasks, DIRECTORY_TASK)
    dropin = find_yaml_task(tasks, DROPIN_TASK)
    directory_args = typ.cast("dict[str, object]", directory["ansible.builtin.file"])
    dropin_args = typ.cast("dict[str, object]", dropin["ansible.builtin.copy"])

    assert names.index(UNIT_TASK) < names.index(DIRECTORY_TASK), (
        "the drop-in directory must follow the unit it extends"
    )
    assert names.index(DIRECTORY_TASK) < names.index(DROPIN_TASK), (
        "the drop-in directory must exist before the drop-in is written"
    )
    assert directory_args == DROPIN_DIRECTORY_ARGS, (
        "the drop-in directory must be a root-owned system unit directory"
    )
    assert directory["when"] == MANAGED_CONDITION, (
        "the drop-in directory must be managed only while the role owns the engine"
    )
    assert dropin_args["dest"] == f"{DROPIN_DIRECTORY}/resources.conf", (
        "the drop-in must replace the operators' handwritten resources.conf"
    )
    assert dropin_args["owner"] == "root", "only root may change engine limits"
    assert dropin["register"] == "agent_tools_codegraph_engine_resources", (
        "the drop-in must register the change state the lifecycle reads"
    )
    assert dropin["when"] == [
        MANAGED_CONDITION,
        "not (ansible_check_mode and agent_tools_codegraph_engine_dropin_dir.changed)",
    ], "the drop-in must respect ownership and a pending directory in check mode"


def test_invalid_cpu_limits_fail_before_any_write() -> None:
    """Protect the validation gate's position and failure category.

    Invalid limits must fail under a stable category before the unit or
    drop-in is written, and only while the role owns the engine. The test
    passes when the gate precedes the unit install and carries its guard and
    category.

    """
    tasks = daemon_tasks()
    names = [task.get("name") for task in tasks]
    validation = find_yaml_task(tasks, VALIDATION_TASK)
    args = typ.cast("dict[str, object]", validation["ansible.builtin.assert"])

    assert names.index(VALIDATION_TASK) < names.index(UNIT_TASK), (
        "invalid CPU limits must fail before the engine unit is written"
    )
    assert validation["when"] == MANAGED_CONDITION, (
        "CPU limits must be validated only while the role owns the engine"
    )
    assert "[codegraph-daemon-invalid-cpu-limit]" in typ.cast(
        "str", args["fail_msg"]
    ), "the validation gate must name a stable failure category"


@given(value=_weight_candidates())
# No per-example deadline: each example renders a Jinja expression, and a
# loaded host has taken more than twice the default 200 ms for one example.
@settings(max_examples=300, deadline=None)
def test_weight_validation_matches_systemd_grammar(value: object) -> None:
    """The weight gate must accept exactly the values systemd honours.

    ``CPUWeight=`` takes an integer from 1 to 10000 or ``idle``; the role also
    accepts an empty string to omit the directive. The property passes when
    the role's expression agrees with that model for every generated value.

    """
    weight_expression, _ = _validation_expressions()
    assert _accepts(weight_expression, value) is _systemd_accepts_weight(value), (
        f"weight validation disagrees with systemd for {value!r}"
    )


@given(value=_quota_candidates())
# No per-example deadline: each example renders a Jinja expression, and a
# loaded host has taken more than twice the default 200 ms for one example.
@settings(max_examples=300, deadline=None)
def test_quota_validation_matches_supported_grammar(value: object) -> None:
    """The quota gate must accept exactly the percentages systemd honours.

    ``CPUQuota=`` takes a percentage relative to one CPU; the role supports
    whole percentages up to ``MAX_CPU_QUOTA_PERCENT`` and an empty string that
    omits the directive. Larger values overflow systemd's parser, which
    ignores them with only a journal warning.
    The property passes when the role's expression agrees with that model for
    every generated value.

    """
    _, quota_expression = _validation_expressions()
    assert _accepts(quota_expression, value) is _systemd_accepts_quota(value), (
        f"quota validation disagrees with the supported grammar for {value!r}"
    )


def test_validation_precedes_every_host_write() -> None:
    """Protect the ordering that keeps an invalid limit from touching the host.

    The engine entry point stages a binary into a root-owned directory before
    it writes the unit, so the CPU gate must precede that first write as well
    as the unit itself. The test passes when validation comes before the
    first host write, installing the staging tools.

    """
    names = [task.get("name") for task in daemon_tasks()]

    assert names.index(VALIDATION_TASK) < names.index(FIRST_WRITE_TASK), (
        "invalid CPU limits must fail before the first host write"
    )


@pytest.mark.parametrize("digits", [4299, 4300, 5000], ids=lambda n: f"{n}-digits")
def test_quota_validation_rejects_values_beyond_integer_conversion(
    digits: int,
) -> None:
    """Protect the gate against a quota too long to convert to an integer.

    Python refuses to convert a string of more than 4300 digits, and Jinja's
    ``int(0)`` then returns 0, which a range check would read as in range. The
    test passes when the role refuses such a quota, so it cannot be rendered
    into a unit that systemd ignores.

    """
    _, quota_expression = _validation_expressions()

    assert not _accepts(quota_expression, "9" * digits + "%"), (
        f"a {digits}-digit quota must be rejected, not read as zero"
    )
