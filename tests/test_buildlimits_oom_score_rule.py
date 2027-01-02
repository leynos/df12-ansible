"""The assert that guards the OOM scores accepts exactly the supported values.

The expressions are read from the role's task file and evaluated with Ansible's
templating, so that many values can be tried without a converge for each. The
role-level refusals are in `test_buildlimits_oom_ranking.py`.
"""

from __future__ import annotations

import string

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from hypothesis import example, given
from hypothesis import strategies as st
from test_buildlimits_unit_contract import ADMISSION
from test_yaml_task_utils import load_yaml_tasks

TASKS = ADMISSION / "tasks/oom_ranking_validate.yml"
WHOLE_NUMBERS = frozenset(map(str, range(10001)))


def _role_accepts(value: object) -> bool:
    """Evaluate every condition of the role's assert for one score."""
    assertion = load_yaml_tasks(TASKS)[0]["ansible.builtin.assert"]
    assert isinstance(assertion, dict), "the first task must be the assert"
    templar = Templar(loader=DataLoader(), variables={"item": value})
    # As `assert` does, each condition is an `if` test.
    return all(
        str(
            templar.template("{% if " + condition + " %}True{% else %}False{% endif %}")
        )
        == "True"
        for condition in assertion["that"]
    )


def _supported(value: object) -> bool:
    """State the rule: unset, or a whole number from 0 to 799."""
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        value = value.strip()
        if value.removeprefix("-") not in WHOLE_NUMBERS:
            return False
    return 0 <= int(str(value)) <= 799


_NUMBERS = st.integers(-10000, 10000)
_PADDING = st.text(" \t", max_size=2)
_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    _NUMBERS,
    st.tuples(_PADDING, _NUMBERS.map(str), _PADDING).map("".join),
    st.text(string.ascii_letters + string.punctuation + " ", max_size=8),
)


@given(value=_VALUES)
@example(value=None)
@example(value=0)
@example(value=799)
@example(value=800)  # an inclusive upper bound
@example(value=-1)  # no check of the digits
@example(value="low")  # no check of the digits: `int` reads it as 0
@example(value=" 100 ")  # no trim before the digit check
def test_only_the_supported_scores_pass_the_assert(value: object) -> None:
    """The role's own expressions agree with the stated rule."""
    assert _role_accepts(value) is _supported(value), f"{value!r}"
