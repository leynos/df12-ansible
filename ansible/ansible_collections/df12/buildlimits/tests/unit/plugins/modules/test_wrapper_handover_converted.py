"""The planner's whole change set for converted values, and the text rule.

A file can hold a converted copy of the text the record says was written. The
planner is told so by each reading, plans the repair itself, and marks which
of its changes are environment values that must be written as text.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
    Reading,
    Setting,
    plan_restore,
    plan_takeover,
    writes_as_text,
)
from ansible_collections.df12.buildlimits.plugins.modules import compiler_wrappers
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.compiler_wrappers_fixtures import (
    planned_changes,
    recorded_arguments,
    store_value,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)

_ENTRY = Entry("/s.json", "json", "env.FLAG", None, "True")
_CONVERTED = {_ENTRY.address: Reading(None, "True")}


@pytest.mark.parametrize(
    ("prior", "expected"),
    [
        ("True", ("present", "True")),
        ("mine", ("present", "mine")),
        (None, ("absent", None)),
    ],
    ids=("prior-is-managed", "prior-differs", "prior-absent"),
)
def test_giving_back_plans_every_edit_a_converted_value_needs(
    prior: str | None, expected: tuple[str, str | None]
) -> None:
    """A repair is part of the plan, not something the caller adds.

    Parameters
    ----------
    prior : str or None
        The value before the takeover.
    expected : tuple[str, str | None]
        The planned edit's state and value.
    """
    entry = Entry(_ENTRY.path, "json", _ENTRY.key, prior, "True")

    changes, warnings = plan_restore([entry], _CONVERTED)

    assert [(c.state, c.value) for c in changes] == [expected], changes
    assert warnings == [], warnings


@pytest.mark.parametrize("supplied", ["True", "45"], ids=("same", "changed"))
def test_a_takeover_plans_the_repair_of_a_supplied_setting(supplied: str) -> None:
    """One edit writes the supplied text over the converted copy.

    Parameters
    ----------
    supplied : str
        The text now asked for.
    """
    setting = Setting(_ENTRY.path, "json", _ENTRY.key, supplied)

    entries, changes, warnings, complete = plan_takeover(
        [setting], _CONVERTED, [_ENTRY]
    )

    assert [(c.state, c.value) for c in changes] == [("present", supplied)], changes
    assert [(e.prior, e.managed) for e in entries] == [(None, supplied)], entries
    assert (warnings, complete) == ([], True), warnings


def test_a_takeover_plans_the_repair_of_an_omitted_setting() -> None:
    """The record stays, and the plan is not complete, until it is repaired."""
    entry = Entry(_ENTRY.path, "json", _ENTRY.key, "True", "True")

    entries, changes, _warnings, complete = plan_takeover([], _CONVERTED, [entry])

    assert [(c.state, c.value) for c in changes] == [("present", "True")], changes
    assert entries == [entry], entries
    assert complete is False, "a repair is still owed"


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("env.FLAG", "45", True),
        ("shell_environment_policy.set.FLAG", "45", True),
        ("environment.FLAG", "45", False),
        ("shell_environment_policy.inherit", "all", False),
        ("build.rustc-wrapper", "/adapter", False),
        ("a.env.FLAG", "45", False),
        ("env", "45", False),
        ("env.FLAG", None, False),
        ("env.FLAG", 45, False),
    ],
)
def test_which_values_are_environment_text(
    key: str, value: object, *, expected: bool
) -> None:
    """Text under an environment table is written as text; nothing else is.

    Parameters
    ----------
    key : str
        The edit's key path.
    value : object
        The edit's value.
    expected : bool
        Whether it must be written through a string filter.
    """
    assert writes_as_text(key, value) is expected, (key, value)


def test_the_module_marks_each_planned_change(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """The flag reaches the caller with the change it describes.

    Parameters
    ----------
    tmp_path_factory : pytest.TempPathFactory
        Supplies a fresh directory.
    """
    path, args = recorded_arguments(tmp_path_factory.mktemp("flag"), "json", "45")
    store_value(path, "json", value=45)
    cargo = path.with_name("config.toml")
    settings = list(typ.cast("list[object]", args["settings"]))
    settings.append({
        "path": str(cargo),
        "format": "toml",
        "key": "build.rustdoc",
        "value": "/adapter",
    })

    result = run_module(compiler_wrappers, args | {"settings": settings})

    marked = {c["key"]: c["environment_text"] for c in planned_changes(result)}
    assert marked == {"env.FLAG": True, "build.rustdoc": False}, result
