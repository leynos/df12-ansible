"""Validation tests for the skill layout observation module boundary.

Every malformed request must fail through the real module entry point with a
message that names the offending group or skill position. The scalar case
deliberately avoids pinning which layer rejects it, because Ansible's list
coercion may accept the value before the module's own validation runs.
"""

from __future__ import annotations

import collections.abc as cabc
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_layout_request,
)
from ansible_collections.df12.agent_configs.plugins.modules import skill_layout_info
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    skill_layout_test_support as support,
)


def _group_cases() -> list[tuple[str, cabc.Callable[[Path], dict[str, object]], str]]:
    """Return malformed requests about the group envelope and its root."""
    return [
        ("empty-list", lambda path: {"groups": []}, "non-empty list"),
        (
            "group-not-mapping",
            lambda path: {"groups": ["not-a-group"]},
            "must be a mapping",
        ),
        (
            "empty-group",
            lambda path: {"groups": [{}]},
            "must contain exactly id, root and skills",
        ),
        (
            "missing-root-key",
            lambda path: {"groups": [{"id": "g", "skills": ["s"]}]},
            "must contain exactly id, root and skills",
        ),
        (
            "unknown-key",
            lambda path: {"groups": [support.group(path) | {"extra": True}]},
            "unknown ['extra']",
        ),
        (
            "empty-id",
            lambda path: {"groups": [support.group(path, group_id="")]},
            "id must be a non-empty string",
        ),
        (
            "duplicate-id",
            lambda path: {"groups": [support.group(path), support.group(path)]},
            "duplicates groups[0].id",
        ),
        (
            "relative-root",
            lambda path: {"groups": [support.group(path) | {"root": "relative"}]},
            "root must be an absolute path",
        ),
        (
            "non-string-root",
            lambda path: {"groups": [support.group(path) | {"root": 3}]},
            "root must be a non-empty string",
        ),
        (
            "unexpandable-root",
            lambda path: {
                "groups": [
                    support.group(path) | {"root": "~no-such-user-372-rejects/skills"}
                ]
            },
            "cannot be expanded to a home directory",
        ),
        (
            # A NUL survives string validation but makes every filesystem call
            # raise ValueError instead of the OSError the observations handle.
            "nul-root",
            lambda path: {"groups": [support.group(path) | {"root": f"{path}\x00/x"}]},
            "must not contain a NUL character",
        ),
    ]


def _skill_cases() -> list[tuple[str, cabc.Callable[[Path], dict[str, object]], str]]:
    """Return malformed requests about the skill list and skill names."""
    return [
        (
            "skills-not-a-list",
            lambda path: {"groups": [support.group(path) | {"skills": "skill"}]},
            "skills must be a non-empty list",
        ),
        (
            "empty-skills",
            lambda path: {"groups": [support.group(path, skills=[])]},
            "skills must be a non-empty list",
        ),
        (
            "non-string-skill",
            lambda path: {"groups": [support.group(path, skills=[3])]},
            "skills[0] must be a non-empty string",
        ),
        (
            "empty-skill",
            lambda path: {"groups": [support.group(path, skills=[""])]},
            "skills[0] must be a non-empty string",
        ),
        (
            "duplicate-skill",
            lambda path: {"groups": [support.group(path, skills=["a", "a"])]},
            "skills[1] duplicates 'a'",
        ),
        (
            "hidden-skill",
            lambda path: {"groups": [support.group(path, skills=[".hidden"])]},
            "Invalid skill pack name",
        ),
        (
            "separator-skill",
            lambda path: {"groups": [support.group(path, skills=["a/b"])]},
            "Invalid skill pack name",
        ),
    ]


def _malformed_cases() -> list[
    tuple[str, cabc.Callable[[Path], dict[str, object]], str]
]:
    """Return each malformed request with the message fragment it must expose."""
    return [*_group_cases(), *_skill_cases()]


@pytest.mark.parametrize("check_mode", [False, True], ids=["normal", "check"])
def test_nul_skill_name_is_rejected_before_observation(
    tmp_path: Path, check_mode: bool
) -> None:
    """A NUL in a skill name is an indexed request error in both modes.

    The shared pack-name rule accepts a NUL, so without this guard the name
    reaches ``lstat``, whose ``ValueError`` escapes both the observation
    classification and the entry point's ``OSError`` handler.
    """
    args: dict[str, object] = {
        "groups": [support.group(tmp_path, skills=["bad\x00name"])]
    }
    if check_mode:
        args["_ansible_check_mode"] = True
    module_test_utils.assert_module_fails(
        skill_layout_info, args, "skills[0] 'bad\\x00name' must not contain a NUL"
    )


@pytest.mark.parametrize(
    ("case_id", "build", "message"),
    _malformed_cases(),
    ids=[case[0] for case in _malformed_cases()],
)
def test_malformed_groups_fail_with_indexed_messages(
    tmp_path: Path,
    case_id: str,
    build: cabc.Callable[[Path], dict[str, object]],
    message: str,
) -> None:
    """Every malformed vector fails through the module boundary."""
    del case_id  # the parametrization id already reports the case
    module_test_utils.assert_module_fails(skill_layout_info, build(tmp_path), message)


def test_validate_groups_rejects_non_string_keys(tmp_path: Path) -> None:
    """A direct caller's non-string key is a request error, not a ``TypeError``.

    Sorting the unknown keys mixes the integer with the string, which is why
    the mapping carries both an unknown string key and a non-string one.
    """
    raw = [{1: "one", "extra": True, **support.group(tmp_path)}]
    with pytest.raises(skill_layout_request.SkillLayoutRequestError) as raised:
        skill_layout_request.validate_groups(raw)
    assert "keys must be strings, got ['1']" in str(raised.value), (
        "the rejection must name the non-string key of groups[0]"
    )


def test_scalar_groups_fails_without_pinning_the_rejecting_layer() -> None:
    """A scalar string fails without depending on which layer rejects it."""
    module_test_utils.set_module_args({"groups": "not-a-list"})
    with pytest.raises(module_test_utils.AnsibleFailJsonError):
        skill_layout_info.main()
