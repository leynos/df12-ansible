"""Property tests for the CodeGraph engine memory-limit gate.

``MemoryHigh=``, ``MemoryMax=`` and ``MemorySwapMax=`` are parsed by systemd's
``parse_size`` (or ``parse_permyriad`` for a percentage); a value it cannot
parse is dropped with only a journal warning. The role validates every limit
against a supported subset before writing the drop-in, and this suite checks
its assertions against an independent model, so a gate cannot accept a value
systemd would discard.

``MemorySwapMax=`` is the one directive that honours a literal ``0``: systemd
documents it as disabling swap, where a zero ``MemoryHigh=`` or ``MemoryMax=``
is out of range. The swap gate composes its pattern from the shared list's
non-percentage forms plus ``0``: systemd 257 scales a percentage
``MemorySwapMax=`` against physical memory rather than swap, so the role
refuses the form. The suite models the two grammars separately.
"""

import functools
import string
import typing as typ

import pytest
from codegraph_daemon_expression_utils import (
    daemon_tasks,
    evaluate,
    evaluate_value,
    expression_text,
)
from conftest import REPO_ROOT
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping

VALIDATION_TASK = "Verify CodeGraph engine memory limits"
FIRST_WRITE_TASK = "Install the CodeGraph engine staging tools"
CONSTANTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/vars/main.yml"
)
DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
HIGH_VARIABLE = "agent_tools_codegraph_daemon_memory_high"
MAX_VARIABLE = "agent_tools_codegraph_daemon_memory_max"
SWAP_VARIABLE = "agent_tools_codegraph_daemon_memory_swap_max"
MEMORY_VARIABLES = (HIGH_VARIABLE, MAX_VARIABLE, SWAP_VARIABLE)
CEILING_VARIABLES = (HIGH_VARIABLE, MAX_VARIABLE)
FORMS_VARIABLE = "agent_tools_codegraph_engine_memory_size_forms"
SWAP_FORMS_VARIABLE = "agent_tools_codegraph_engine_memory_swap_forms"
# A valid value for every gate, so each assertion can be checked beside valid
# siblings and a cross-wired expression cannot hide behind identical values.
VALID_SIBLINGS: dict[str, object] = {
    HIGH_VARIABLE: "8G",
    MAX_VARIABLE: "8G",
    SWAP_VARIABLE: "0",
}
UINT64_MAX = 2**64 - 1
# systemd's IEC table, longest-prefix first exactly as `parse_size` scans it.
IEC_SUFFIXES = (
    ("E", 1024**6),
    ("P", 1024**5),
    ("T", 1024**4),
    ("G", 1024**3),
    ("M", 1024**2),
    ("K", 1024),
    ("B", 1),
    ("", 1),
)
# Largest whole-number prefix the role documents for each suffix.
DOCUMENTED_DIGITS = {"": 18, "B": 18, "K": 15, "M": 12, "G": 9, "T": 6}


def _expressions() -> dict[str, str]:
    """Return the role's memory assertions keyed by the variable each validates."""
    task = find_yaml_task(daemon_tasks(), VALIDATION_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    high, maximum, swap = typ.cast("list[str]", args["that"])
    return {
        HIGH_VARIABLE: high,
        MAX_VARIABLE: maximum,
        SWAP_VARIABLE: swap,
    }


@functools.cache
def _size_forms() -> list[str]:
    """Return the role's supported memory size forms, parsed once."""
    forms = load_yaml_mapping(CONSTANTS)[FORMS_VARIABLE]
    assert isinstance(forms, list), f"{FORMS_VARIABLE} must be a list, got {forms!r}"
    return typ.cast("list[str]", forms)


@functools.cache
def _swap_forms() -> list[str]:
    """Return the swap forms: the shared non-percentage forms plus zero."""
    return typ.cast(
        "list[str]",
        evaluate_value(
            expression_text(load_yaml_mapping(CONSTANTS)[SWAP_FORMS_VARIABLE]),
            agent_tools_codegraph_engine_memory_size_forms=_size_forms(),
        ),
    )


def _evaluate_gate(variable: str, values: dict[str, object]) -> bool:
    """Return whether the role's *variable* assertion accepts *values*."""
    variables = {name: values[name] for name in MEMORY_VARIABLES}
    variables[FORMS_VARIABLE] = _size_forms()
    variables[SWAP_FORMS_VARIABLE] = _swap_forms()
    return evaluate(_expressions()[variable], **variables)


def _role_accepts(variable: str, value: object) -> bool:
    """Return whether the role's *variable* assertion accepts *value*.

    The siblings keep a valid value, so an assertion that reads the wrong
    variable over-accepts an invalid value instead of hiding behind three
    identical values.
    """
    values = dict(VALID_SIBLINGS)
    values[variable] = value
    return _evaluate_gate(variable, values)


def test_the_swap_forms_are_the_size_forms_without_percentages_plus_zero() -> None:
    """The swap grammar must extend the shared list rather than fork it.

    A handwritten copy would drift from the ceilings' grammar, and one that
    replaced the shared list would lose the forms systemd honours. The
    percentage form is the deliberate omission: systemd 257 scales it against
    physical memory, not swap.
    """
    size_forms = [form for form in _size_forms() if not form.endswith("%")]
    assert _swap_forms() == ["0", *size_forms], (
        "the swap forms must be the shared non-percentage size forms with the "
        "literal zero added"
    )


def _leading_digits(text: str) -> str:
    """Return the ASCII digit run at the start of *text*."""
    end = 0
    while end < len(text) and text[end] in string.digits:
        end += 1
    return text[:end]


def _parse_component(text: str) -> tuple[int, str] | None:
    """Parse one ``<number>[.<fraction>]<suffix>`` component as systemd does.

    Returns
    -------
    tuple[int, str] | None
        The component's bytes and the unparsed remainder, or ``None`` when
        ``parse_size`` would return an error for this component.
    """
    whole = _leading_digits(text)
    if not whole or int(whole) > UINT64_MAX:
        return None
    rest = text[len(whole) :]
    fraction = 0.0
    if rest.startswith("."):
        digits = _leading_digits(rest[1:])
        if digits and int(digits) > UINT64_MAX:
            return None
        fraction = int(digits) / 10 ** len(digits) if digits else 0.0
        rest = rest[1 + len(digits) :]
    suffix, factor = next(
        (entry for entry in IEC_SUFFIXES if rest.startswith(entry[0])), ("", 1)
    )
    if int(whole) + (fraction > 0) > UINT64_MAX // factor:
        return None
    return int(whole) * factor + int(fraction * factor), rest[len(suffix) :]


def _systemd_accepts(value: object, *, swap: bool = False) -> bool:
    """Return whether systemd would apply *value* to a memory control.

    The model covers ``infinity``, ``parse_permyriad``'s percentages, and the
    whitespace-free forms of ``parse_size`` with base 1024. ``MemoryHigh=`` and
    ``MemoryMax=`` reject a limit that parses to zero bytes; ``MemorySwapMax=``
    honours ``0``, which disables swap, so *swap* admits it too. The model is
    deliberately broader than the role's documented subset, so it can only
    catch over-acceptance.
    """
    text = str(value)
    if text == "infinity":
        return True
    if text.endswith("%"):
        whole = text.removesuffix("%")
        return whole.isascii() and whole.isdigit() and 0 < int(whole) <= 100
    total = 0
    while text:
        parsed = _parse_component(text)
        if parsed is None:
            return False
        component, text = parsed
        total += component
        if total > UINT64_MAX:
            return False
    lower = 0 if swap else 1
    return lower <= total < UINT64_MAX


def _candidates() -> st.SearchStrategy[object]:
    """Return memory inputs spanning valid, boundary, and malformed values."""
    suffixes = st.sampled_from(("", "B", "K", "M", "G", "T", "P", "E", "iB", "MiB"))
    numbers = st.one_of(
        st.integers(min_value=0, max_value=10**6).map(str),
        st.integers(min_value=0, max_value=10**22).map(str),
        st.tuples(
            st.integers(min_value=0, max_value=999), st.text(string.digits, max_size=25)
        ).map(lambda pair: f"{pair[0]}.{pair[1]}"),
    )
    return st.one_of(
        st.tuples(numbers, suffixes).map("".join),
        st.integers(min_value=-5, max_value=120).map(lambda value: f"{value}%"),
        st.sampled_from(("infinity", "Infinity", "8 G", "8GB", "8GiB", "0", "0G")),
        st.integers(min_value=-5, max_value=10**20),
        st.text(max_size=10),
    )


@given(value=_candidates())
@settings(max_examples=500, deadline=None)
def test_ceiling_gate_never_accepts_a_value_systemd_discards(value: object) -> None:
    """Every ceiling the role accepts must be one systemd applies.

    Accepting a value systemd cannot parse would leave the engine without its
    hard bound behind a drop-in that looks correct. An empty string is exempt:
    it omits the directive rather than handing systemd a value.
    """
    is_omitted = not str(value)
    for variable in CEILING_VARIABLES:
        assert (
            is_omitted or not _role_accepts(variable, value) or _systemd_accepts(value)
        ), f"the {variable} gate accepted {value!r}, which systemd would ignore"


@given(value=_candidates())
@settings(max_examples=500, deadline=None)
def test_swap_gate_never_accepts_a_value_systemd_discards(value: object) -> None:
    """Every swap value the role accepts must be one systemd applies.

    The swap grammar differs from the ceiling grammar in exactly one way: a
    literal ``0`` disables swap and is honoured. Any other accepted value must
    parse as a non-zero size, and an empty string is exempt because it omits
    the directive.
    """
    is_omitted = not str(value)
    assert (
        is_omitted
        or not _role_accepts(SWAP_VARIABLE, value)
        or _systemd_accepts(value, swap=True)
    ), f"the swap gate accepted {value!r}, which systemd would ignore"


@settings(deadline=None)
@given(
    suffix=st.sampled_from(tuple(DOCUMENTED_DIGITS)),
    data=st.data(),
)
def test_gate_accepts_every_documented_whole_size(
    suffix: str, data: st.DataObject
) -> None:
    """Whole sizes within the documented digit caps must be accepted.

    Every directive shares the same size forms, so the property checks the two
    ceilings and the swap control alike. It passes when any non-zero whole
    number up to its suffix's documented digit count is accepted with that
    suffix.
    """
    upper = 10 ** DOCUMENTED_DIGITS[suffix] - 1
    number = data.draw(st.integers(min_value=1, max_value=upper))
    for variable in MEMORY_VARIABLES:
        assert _role_accepts(variable, f"{number}{suffix}"), (
            f"the documented size {number}{suffix} must be accepted for {variable}"
        )


@pytest.mark.parametrize(
    "value",
    ["512MiB", "8GB", "8GiB", "8 G", "0", "0G", "0%", "101%", "1.5", "-1G", "8P"],
)
def test_ceiling_gate_rejects_forms_outside_the_supported_subset(value: str) -> None:
    """Protect the rejections an operator is most likely to type.

    IEC-style ``MiB``, a trailing ``B`` after a unit, embedded whitespace, a
    zero-byte limit, and an out-of-range percentage are each refused, so the
    failure names the variable instead of the journal swallowing a warning.
    """
    for variable in CEILING_VARIABLES:
        assert not _role_accepts(variable, value), f"{value!r} must be rejected"


@pytest.mark.parametrize(
    "value",
    [
        "512MiB",
        "8GB",
        "8GiB",
        "8 G",
        "0G",
        "0B",
        "0K",
        "80%",
        "0%",
        "101%",
        "1.5",
        "-1G",
    ],
)
def test_swap_gate_rejects_forms_outside_the_supported_subset(value: str) -> None:
    """The swap gate admits a literal ``0`` and nothing else that parses to zero.

    systemd itself accepts ``0G``, ``0B`` and ``0K`` for ``MemorySwapMax=``;
    the role deliberately documents only the literal ``0`` as the no-swap
    value, so a size with a zero coefficient is still refused rather than
    silently rendering a form the guide never mentions. A percentage is refused
    too: systemd 257 scales it against physical memory, not swap.
    """
    assert not _role_accepts(SWAP_VARIABLE, value), f"{value!r} must be rejected"


@pytest.mark.parametrize("value", ["", "infinity", "80%", "1.5G", "32G", "512M"])
def test_ceiling_gate_accepts_the_documented_examples(value: str) -> None:
    """Protect the examples the users' guide and defaults name."""
    for variable in CEILING_VARIABLES:
        assert _role_accepts(variable, value), f"{value!r} must be accepted"


@pytest.mark.parametrize("value", ["", "0", "infinity", "1.5G", "32G", "512M"])
def test_swap_gate_accepts_the_documented_examples(value: str) -> None:
    """Protect the swap examples the users' guide and defaults name."""
    assert _role_accepts(SWAP_VARIABLE, value), f"{value!r} must be accepted"


def test_only_the_swap_gate_admits_a_literal_zero() -> None:
    """A zero limit is a hard default for swap and out of range elsewhere.

    The two grammars must not drift together: a ceiling that accepted ``0``
    would render a directive systemd drops, leaving the engine unbounded.
    """
    assert _role_accepts(SWAP_VARIABLE, "0"), "swap must accept the literal zero"
    for variable in CEILING_VARIABLES:
        assert not _role_accepts(variable, "0"), (
            f"{variable} must refuse a zero limit, which systemd drops"
        )


@pytest.mark.parametrize("variable", MEMORY_VARIABLES)
def test_each_memory_assertion_reads_only_its_own_variable(variable: str) -> None:
    """A cross-wired assertion must fail on a mixed pair.

    Each gate validates one directive. A valid selected value beside invalid
    siblings must pass, and an invalid selected value must fail even when the
    siblings are valid.
    """
    assert _evaluate_gate(variable, dict(VALID_SIBLINGS)), (
        f"{variable} must accept its documented example beside valid siblings"
    )
    invalid_siblings: dict[str, object] = dict.fromkeys(MEMORY_VARIABLES, "512MiB")
    invalid_siblings[variable] = VALID_SIBLINGS[variable]
    assert _evaluate_gate(variable, invalid_siblings), (
        f"{variable} must not read an invalid sibling"
    )
    invalid_selected = dict(VALID_SIBLINGS)
    invalid_selected[variable] = "512MiB"
    assert not _evaluate_gate(variable, invalid_selected), (
        f"{variable} must reject its own invalid value"
    )


def test_defaults_pass_the_gate() -> None:
    """The shipped defaults must pass the role's own validation."""
    defaults = load_yaml_mapping(DEFAULTS)
    for name in MEMORY_VARIABLES:
        assert _role_accepts(name, defaults[name]), f"{name} must pass the memory gate"


def test_memory_gate_precedes_every_host_write() -> None:
    """Invalid memory limits must fail before the engine touches the host."""
    names = [task.get("name") for task in daemon_tasks()]
    assert names.index(VALIDATION_TASK) < names.index(FIRST_WRITE_TASK), (
        "the memory gate must run before the first host write"
    )
