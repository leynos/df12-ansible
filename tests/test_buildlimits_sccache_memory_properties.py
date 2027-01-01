"""Properties of the sccache memory bound's two decisions.

Each property evaluates the expressions the role's task files declare, and
compares the answer with the rule stated here.
"""

from __future__ import annotations

import base64
import functools
import re
import string
import typing as typ

import jinja2
from ansible.module_utils.common.text.formatters import human_to_bytes
from ansible.plugins.test.core import match
from hypothesis import example, given
from hypothesis import strategies as st
from test_buildlimits_unit_contract import ADMISSION
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

CHECKS = ADMISSION / "tasks/sccache_memory_checks.yml"
VALUES = ADMISSION / "tasks/sccache_memory_values.yml"
SIZES = {
    "admission_sccache_memory_high": 1,
    "admission_sccache_memory_max": 1,
    "admission_sccache_memory_swap_max": 0,
}
UNITS = ("", "K", "M", "G", "T")


def _environment() -> jinja2.Environment:
    """Return a Jinja environment with the Ansible names the checks use."""
    environment = jinja2.Environment(autoescape=False, undefined=jinja2.StrictUndefined)
    environment.filters["human_to_bytes"] = human_to_bytes
    environment.filters["b64decode"] = lambda text: base64.b64decode(text).decode()
    environment.filters["split"] = str.split
    environment.tests["match"] = match
    return environment


def _evaluate(expression: str, variables: dict[str, object]) -> object:
    """Evaluate one bare or braced Jinja expression."""
    bare = expression.strip().removeprefix("{{").removesuffix("}}")
    compiled = _environment().compile_expression(bare, undefined_to_none=False)
    return compiled(**variables)


@functools.cache
def _task(name: str) -> dict[str, object]:
    """Return one declared task of the values or checks file."""
    tasks = load_yaml_tasks(VALUES) + load_yaml_tasks(CHECKS)
    return find_yaml_task(tasks, name)


def _that(name: str) -> list[str]:
    """Return the expressions one declared assertion requires."""
    return typ.cast(
        "list[str]", task_module(_task(name), "ansible.builtin.assert")["that"]
    )


def _accepted(name: str, value: str | None) -> bool:
    """Report whether both declared size assertions let *value* through."""
    grammar = _that("Require supported sccache server memory settings")
    if not all(_evaluate(line, {"item": value}) for line in grammar):
        return False
    bounds = _task("Require sccache server memory sizes that systemd applies")
    loop = typ.cast("list[dict[str, object]]", bounds["loop"])
    [entry] = [item for item in loop if item["name"] == name]
    variables: dict[str, object] = {"item": {**entry, "size": value}}
    if not _evaluate(typ.cast("str", bounds["when"]), variables):
        return True
    return all(
        _evaluate(line, variables)
        for line in _that("Require sccache server memory sizes that systemd applies")
    )


def _fits(anonymous: int, shared: int | None, limit: str, page_size: int) -> bool:
    """Report whether the declared guard lets *limit* reach a running server."""
    name = "Require the running sccache server to fit the new limit"
    stat = f"anon {anonymous}\nfile 1\n"
    if shared is not None:
        stat += f"shmem {shared}\n"
    variables: dict[str, object] = {
        "admission_sccache_memory_stat": {
            "content": base64.b64encode(stat.encode()).decode()
        },
        "admission_sccache_memory_max": limit,
        "admission_sccache_page_size": {"stdout": str(page_size)},
    }
    for key, expression in typ.cast("dict[str, str]", _task(name)["vars"]).items():
        variables[key] = _evaluate(expression, variables)
    return all(_evaluate(line, variables) for line in _that(name))


def _size_in_bytes(value: str) -> int:
    """Convert a well-formed size exactly, in integers."""
    unit = value[-1] if value[-1] in "KMGT" else ""
    return int(value.removesuffix(unit)) * 1024 ** UNITS.index(unit)


_DIGITS = st.text(string.digits, min_size=1, max_size=17)
_SIZES = st.one_of(
    st.none(),
    st.just("infinity"),
    st.builds(str.__add__, _DIGITS, st.sampled_from((*UNITS, "P", "GB", "k", " "))),
    st.text("0123456789KMGTB .-einfty", max_size=10),
)


@given(st.sampled_from(sorted(SIZES)), _SIZES)
@example("admission_sccache_memory_high", "8388607T")
@example("admission_sccache_memory_high", "8388608T")
@example("admission_sccache_memory_max", "000G")
@example("admission_sccache_memory_max", "0")
@example("admission_sccache_memory_swap_max", "0")
def test_a_size_is_accepted_exactly_when_systemd_applies_it(
    name: str, value: str | None
) -> None:
    """Unset and infinity pass; a number must be in range for its directive."""
    if value is None or value == "infinity":
        expected = True
    else:
        expected = (
            re.fullmatch(r"[0-9]{1,15}[KMGT]?", value) is not None
            and SIZES[name] <= _size_in_bytes(value) < 2**63
        )

    assert _accepted(name, value) is expected, (name, value)


@given(
    anonymous=st.integers(0, 2**40),
    shared=st.none() | st.integers(0, 2**40),
    over=st.integers(-70000, 70000) | st.integers(-(2**40), 2**40),
    page_size=st.sampled_from((4096, 16384, 65536)),
)
@example(anonymous=4096, shared=4096, over=0, page_size=4096)
@example(anonymous=4096, shared=None, over=-1, page_size=4096)
def test_a_limit_is_refused_exactly_when_the_server_does_not_fit(
    anonymous: int, shared: int | None, over: int, page_size: int
) -> None:
    """Refused when anonymous plus shared memory reaches the limit in pages."""
    held = anonymous + (shared or 0)
    limit = max(held - over, 1)
    applied = limit - limit % page_size

    assert _fits(anonymous, shared, str(limit), page_size) is (held < applied), (
        held,
        limit,
    )


def _ordered(high: str | None, limit: str | None) -> bool:
    """Report whether the declared ordering assertion lets the pair through."""
    name = "Require the sccache server throttle not to exceed its ceiling"
    variables: dict[str, object] = {
        "admission_sccache_memory_high": high,
        "admission_sccache_memory_max": limit,
    }
    conditions = typ.cast("list[str]", _task(name)["when"])
    if not all(_evaluate(line, variables) for line in conditions):
        return True
    return all(_evaluate(line, variables) for line in _that(name))


_PAIRED_SIZES = st.one_of(
    st.none(),
    st.just("infinity"),
    st.tuples(st.integers(1, 2048), st.sampled_from(UNITS)).map(
        lambda size: f"{size[0]}{size[1]}"
    ),
)


@given(_PAIRED_SIZES, _PAIRED_SIZES)
@example("1024M", "1G")
@example("1025M", "1G")
def test_a_throttle_is_refused_exactly_when_it_exceeds_the_ceiling(
    high: str | None, limit: str | None
) -> None:
    """Only two finite sizes can be out of order."""
    finite = [size for size in (high, limit) if size not in {None, "infinity"}]
    expected = len(finite) < 2 or _size_in_bytes(finite[0]) <= _size_in_bytes(finite[1])

    assert _ordered(high, limit) is expected, (high, limit)
