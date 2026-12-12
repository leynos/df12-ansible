"""Property tests for the Dafny role's version-matching and update logic.

The ``dafny`` role decides whether to install, update, or leave the pinned
Dafny global tool alone by extracting a version token from ``dafny --version``
output and comparing it against the pinned version. That comparison lives as
Jinja expressions in ``ansible/ansible_collections/df12/workstation/roles/dafny/tasks/main.yml`` (the
``dafny_installed_version`` extraction and the ``dafny_should_update``
decision).

Rather than re-implement the predicate here — which could silently drift from
the role — these tests evaluate the *actual* expressions extracted from the
task file, using a Jinja environment augmented with Ansible's ``regex_search``
filter. The properties focus on the suffix (four-part build component) and
substring edge cases that a naive containment check gets wrong.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible.plugins.filter.core import regex_search
from hypothesis import assume, given
from hypothesis import strategies as st
from jinja2 import Environment, Template
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
DAFNY_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/dafny/tasks/main.yml"
)

# The version the role pins, mirroring ansible/ansible_collections/df12/workstation/roles/dafny/defaults/main.yml.
PINNED = "4.11.0"


def _set_fact_expression(tasks: list[YamlTask], task_name: str, key: str) -> str:
    """Return the raw Jinja string set by *key* in the named ``set_fact`` task."""
    task = find_yaml_task(tasks, task_name)
    set_fact = typ.cast("dict[str, object]", task["ansible.builtin.set_fact"])
    return typ.cast("str", set_fact[key])


@pytest.fixture(scope="module")
def version_templates() -> tuple[Template, Template]:
    """Compile the role's version-extraction and update-decision templates once.

    Loads and parses ``tasks/main.yml`` and compiles the two Jinja expressions a
    single time per module, keeping the file I/O and template compilation out of
    import scope while still sharing the setup across every test.

    Returns
    -------
    tuple[Template, Template]
    Returned value.
    """
    tasks = load_yaml_tasks(DAFNY_TASKS)
    env = Environment(autoescape=True)
    env.filters["regex_search"] = regex_search
    installed = env.from_string(
        _set_fact_expression(
            tasks,
            "Extract the installed Dafny version token",
            "dafny_installed_version",
        )
    )
    update = env.from_string(
        _set_fact_expression(
            tasks,
            "Decide whether Dafny installation is required",
            "dafny_should_update",
        )
    )
    return installed, update


def _decide(
    templates: tuple[Template, Template],
    stdout: str,
    rc: int,
    pinned: str,
) -> tuple[str, bool]:
    """Evaluate the role's real Jinja predicates for one version-query result.

    Renders the ``dafny_installed_version`` extraction and the
    ``dafny_should_update`` decision from ``tasks/main.yml`` against a simulated
    ``dafny --version`` result, returning the extracted token and whether the
    role would run ``dotnet tool update``.

    Returns
    -------
    tuple[str, bool]
    Returned value.
    """
    installed_template, update_template = templates
    version_check = {"stdout": stdout, "rc": rc}
    installed = str(installed_template.render(dafny_version_check=version_check))
    decision = update_template.render(
        dafny_version_check=version_check,
        dafny_installed_version=installed,
        dafny_version=pinned,
    )
    return installed, decision.strip() == "True"


def _format_version(parts: tuple[int, ...]) -> str:
    """Join integer version *parts* into a dotted version string."""
    return ".".join(str(part) for part in parts)


_VERSION_COMPONENT = st.integers(min_value=0, max_value=9999)
_THREE_PART = st.tuples(_VERSION_COMPONENT, _VERSION_COMPONENT, _VERSION_COMPONENT)
_PREFIXES = st.sampled_from(["", "Dafny ", "dafny ", "Dafny version "])


@given(pinned=_THREE_PART, build=st.none() | _VERSION_COMPONENT, prefix=_PREFIXES)
def test_versions_within_pinned_family_never_update(
    version_templates: tuple[Template, Template],
    pinned: tuple[int, int, int],
    build: int | None,
    prefix: str,
) -> None:
    """The pinned version, with or without a fourth build component, is kept."""
    pinned_version = _format_version(pinned)
    token = pinned_version if build is None else f"{pinned_version}.{build}"
    installed, should_update = _decide(
        version_templates, f"{prefix}{token}", 0, pinned_version
    )
    assert installed == token, f"expected token {token!r}, got {installed!r}"
    assert should_update is False, (
        f"version {token!r} is within the {pinned_version!r} family; no update"
    )


@given(pinned=_THREE_PART, other=_THREE_PART, prefix=_PREFIXES)
def test_different_three_part_versions_update(
    version_templates: tuple[Template, Template],
    pinned: tuple[int, int, int],
    other: tuple[int, int, int],
    prefix: str,
) -> None:
    """A genuinely different three-part version triggers an update."""
    assume(pinned != other)
    pinned_version = _format_version(pinned)
    other_version = _format_version(other)
    installed, should_update = _decide(
        version_templates, f"{prefix}{other_version}", 0, pinned_version
    )
    assert installed == other_version, (
        f"expected token {other_version!r}, got {installed!r}"
    )
    assert should_update is True, (
        f"version {other_version!r} differs from {pinned_version!r}; must update"
    )


@given(pinned=_THREE_PART, lead=st.integers(min_value=1, max_value=9))
def test_substring_prefixed_version_updates(
    version_templates: tuple[Template, Template],
    pinned: tuple[int, int, int],
    lead: int,
) -> None:
    """A version that merely contains the pin as a substring still updates.

    Prepending a digit to the first component (for example ``4.1.0`` becomes
    ``14.1.0``) keeps the pin as a substring while making the version genuinely
    different; the role must not treat that as a match.
    """
    pinned_version = _format_version(pinned)
    installed_token = f"{lead}{pinned_version}"
    installed, should_update = _decide(
        version_templates, installed_token, 0, pinned_version
    )
    assert installed == installed_token, (
        f"expected token {installed_token!r}, got {installed!r}"
    )
    assert should_update is True, (
        f"{installed_token!r} only contains {pinned_version!r}; must update"
    )


@given(noise=st.text(alphabet="abcdefghijklmnopqrstuvwxyz .-_/", max_size=40))
def test_output_without_version_token_updates(
    version_templates: tuple[Template, Template],
    noise: str,
) -> None:
    """Output with no recognisable version token forces an update."""
    installed, should_update = _decide(version_templates, noise, 0, PINNED)
    assert not installed, f"expected no token from {noise!r}, got {installed!r}"
    assert should_update is True, "an unparseable version must force an update"


@given(stdout=st.text(max_size=40), rc=st.integers(min_value=1, max_value=255))
def test_nonzero_return_code_always_updates(
    version_templates: tuple[Template, Template],
    stdout: str,
    rc: int,
) -> None:
    """A failed version query (nonzero rc) always forces an update."""
    _installed, should_update = _decide(version_templates, stdout, rc, PINNED)
    assert should_update is True, "a nonzero version-query rc must force an update"


@pytest.mark.parametrize(
    "case",
    [
        ("dafny 4.11.0", 0, "4.11.0", False),
        ("Dafny 4.11.0.60312", 0, "4.11.0.60312", False),
        ("Dafny 4.10.0.50000", 0, "4.10.0.50000", True),
        ("4.11.1", 0, "4.11.1", True),
        ("14.11.0", 0, "14.11.0", True),
        ("no version here", 0, "", True),
        ("", 1, "", True),
    ],
)
def test_known_version_decisions(
    version_templates: tuple[Template, Template],
    case: tuple[str, int, str, bool],
) -> None:
    """Lock the update decision for representative real-world version reports."""
    stdout, rc, expected_token, expected_update = case
    installed, should_update = _decide(version_templates, stdout, rc, PINNED)
    assert installed == expected_token, (
        f"expected token {expected_token!r} from {stdout!r}, got {installed!r}"
    )
    assert should_update is expected_update, (
        f"expected update={expected_update} for {stdout!r} rc={rc}"
    )
