"""Validate skill and command front-matter helpers without Ansible.

Every skill and command module in the collection builds its front matter from
a plain parameter mapping and raises ``ValueError`` when the parameters cannot
produce one, so the helpers can be exercised without an ``AnsibleModule``,
mock module, or Ansible fixture.  The cases below cover the shared
"description is required when state=present" contract, the Factory Droid body
requirement, the Codex extra-files mutual exclusion, and the mapping each
builder produces.

Run this focused module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_frontmatter_validation.py``.
"""

from __future__ import annotations

import collections.abc as cabc
import pathlib
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_command,
    codex_cli_skill,
    cursor_cli_skill,
    factory_droid_droid,
    factory_droid_skill,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (
        ConfigurationMapping,
    )

_DESCRIPTION_REQUIRED_MSG = "description is required when state=present"
_BODY_REQUIRED_MSG = "body must be non-empty when state=present"
_OPENAI_YAML_EXCLUSIVE_MSG = (
    "openai_yaml and openai_yaml_content are mutually exclusive"
)

# Builders whose front matter requires a description whenever state=present.
#
# The table is heterogeneous by construction: each module builds front matter
# from its own TypedDict contract, so the builders are erased to their shared
# shape here and each module's precise contract is checked by that module's own
# tests instead.
_DESCRIPTION_MODULES: dict[str, cabc.Callable[..., ConfigurationMapping]] = {
    "claude-code-command": frontmatter_common.build_claude_code_frontmatter,
    "claude-code-skill": frontmatter_common.build_claude_code_frontmatter,
    "codex-cli-skill": codex_cli_skill.build_frontmatter,
    "cursor-cli-skill": cursor_cli_skill.build_frontmatter,
    "factory-droid-skill": factory_droid_skill.build_frontmatter,
}


@pytest.mark.parametrize("module_name", sorted(_DESCRIPTION_MODULES))
def test_build_frontmatter_reports_missing_description(module_name: str) -> None:
    """Report a present-state definition that omits its description.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Asserted behaviour
    ------------------
    The builder raises ``ValueError`` carrying
    ``description is required when state=present``.
    """
    # One mapping drives five modules, so it carries only the keys the shared
    # contract names, and the table above supplies the erasure point.
    params: cabc.Mapping[str, object] = {"state": "present", "name": "Review Skill"}

    with pytest.raises(ValueError, match=f"^{_DESCRIPTION_REQUIRED_MSG}$"):
        _DESCRIPTION_MODULES[module_name](params)


@pytest.mark.parametrize("module_name", sorted(_DESCRIPTION_MODULES))
def test_build_frontmatter_reports_blank_description(module_name: str) -> None:
    """Report a present-state definition whose description is blank.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Asserted behaviour
    ------------------
    A description of spaces and newlines carries no text, so the builder
    raises ``ValueError`` carrying ``description is required when
    state=present`` exactly as it does for an omitted one.  A truthiness check
    would accept it and write front matter whose description renders as an
    empty plain scalar, so the operator would be told the description was
    recorded when nothing readable was.
    """
    params: cabc.Mapping[str, object] = {
        "state": "present",
        "name": "Review Skill",
        "description": "   \n",
    }

    with pytest.raises(ValueError, match=f"^{_DESCRIPTION_REQUIRED_MSG}$"):
        _DESCRIPTION_MODULES[module_name](params)


@pytest.mark.parametrize("module_name", sorted(_DESCRIPTION_MODULES))
def test_build_frontmatter_keeps_a_padded_description(module_name: str) -> None:
    """Keep a description that carries text beside its padding.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Asserted behaviour
    ------------------
    The description is validated on its stripped value and written as the
    operator supplied it. It is the negative control for the failure cases
    described above, because rejection is about carrying no text rather than
    about padding, and the builder does not silently rewrite a description it
    accepts.
    """
    params: cabc.Mapping[str, object] = {
        "state": "present",
        "name": "Review Skill",
        "description": "  Review the working tree  ",
    }

    frontmatter = _DESCRIPTION_MODULES[module_name](params)

    assert frontmatter["description"] == "  Review the working tree  ", (
        f"{module_name} should keep the description it was given"
    )


@pytest.mark.parametrize("module_name", sorted(_DESCRIPTION_MODULES))
def test_build_frontmatter_allows_absent_state_without_description(
    module_name: str,
) -> None:
    """Build the removal front matter a deletion needs.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Asserted behaviour
    ------------------
    With ``state=absent`` the builder accepts the missing description and
    returns front matter naming the resource.  This is the negative control
    for the failure case above: a validator that rejected every input would
    fail here.
    """
    params: cabc.Mapping[str, object] = {"state": "absent", "name": "Review Skill"}

    frontmatter = _DESCRIPTION_MODULES[module_name](params)

    assert frontmatter["name"] == "Review Skill", (
        f"{module_name} should keep the managed name when removing"
    )
    assert "description" not in frontmatter, (
        f"{module_name} should drop an absent description"
    )


@pytest.mark.parametrize("body", ["", "   \n"], ids=["empty", "whitespace"])
def test_build_frontmatter_reports_empty_droid_body(body: str) -> None:
    """Report a Factory Droid definition whose body is blank.

    Parameters
    ----------
    body : str
        Blank body value under test.

    Asserted behaviour
    ------------------
    The builder raises ``ValueError`` carrying
    ``body must be non-empty when state=present``.
    """
    params: factory_droid_droid.FactoryDroidDroidParams = {
        "state": "present",
        "name": "Review Droid",
        "body": body,
    }

    with pytest.raises(ValueError, match=f"^{_BODY_REQUIRED_MSG}$"):
        factory_droid_droid.build_frontmatter(params)


def test_build_frontmatter_maps_command_fields() -> None:
    """Map Claude Code command parameters onto their front-matter keys.

    Asserted behaviour
    ------------------
    The builder renames ``allowed_tools`` and ``disable_model_invocation``
    to their hyphenated Claude Code spellings and drops unset keys.
    """
    params: claude_code_command.ClaudeCodeCommandParams = {
        "state": "present",
        "name": "Review Command",
        "description": "Review the working tree",
        "allowed_tools": ["Read", "Bash"],
        "disable_model_invocation": True,
    }

    expected = {
        "name": "Review Command",
        "description": "Review the working tree",
        "allowed-tools": ["Read", "Bash"],
        "disable-model-invocation": True,
    }
    assert frontmatter_common.build_claude_code_frontmatter(params) == expected, (
        "Claude Code command front matter changed"
    )


def test_build_frontmatter_maps_droid_fields() -> None:
    """Map Factory Droid parameters onto their camel-case front-matter keys.

    Asserted behaviour
    ------------------
    The builder renames ``reasoning_effort`` to ``reasoningEffort`` and keeps
    the managed keys in their documented order.
    """
    params: factory_droid_droid.FactoryDroidDroidParams = {
        "state": "present",
        "name": "Review Droid",
        "description": "Review droids",
        "body": "Review the droids in this repository.",
        "model": "gpt-4.1",
        "reasoning_effort": "high",
        "tools": ["Read"],
    }

    expected = {
        "name": "Review Droid",
        "description": "Review droids",
        "model": "gpt-4.1",
        "reasoningEffort": "high",
        "tools": ["Read"],
    }
    frontmatter = factory_droid_droid.build_frontmatter(params)

    assert frontmatter == expected, "Factory Droid front matter changed"
    assert list(frontmatter) == list(expected), (
        "Factory Droid front matter should keep the managed key order"
    )


def test_build_extra_files_reports_mutually_exclusive_openai_yaml() -> None:
    """Report a Codex skill that supplies two forms of OpenAI configuration.

    Asserted behaviour
    ------------------
    The builder raises ``ValueError`` carrying
    ``openai_yaml and openai_yaml_content are mutually exclusive``.
    """
    params: codex_cli_skill.CodexCliSkillParams = {
        "name": "Review Skill",
        "openai_yaml": {"model": "gpt-4.1"},
        "openai_yaml_content": "model: gpt-4.1\n",
    }

    with pytest.raises(ValueError, match=f"^{_OPENAI_YAML_EXCLUSIVE_MSG}$"):
        codex_cli_skill.build_extra_files(params)


def test_build_extra_files_reports_empty_openai_yaml_beside_content() -> None:
    """Report an empty ``openai_yaml`` supplied beside ``openai_yaml_content``.

    Asserted behaviour
    ------------------
    An empty mapping is still a supplied ``openai_yaml``, so the builder raises
    ``ValueError`` carrying ``openai_yaml and openai_yaml_content are mutually
    exclusive``.  A truthiness check would let ``openai_yaml_content`` win
    silently, and the operator would never learn that one source was ignored.
    """
    params: codex_cli_skill.CodexCliSkillParams = {
        "name": "Review Skill",
        "openai_yaml": {},
        "openai_yaml_content": "model: gpt-4.1\n",
    }

    with pytest.raises(ValueError, match=f"^{_OPENAI_YAML_EXCLUSIVE_MSG}$"):
        codex_cli_skill.build_extra_files(params)


def test_build_extra_files_renders_empty_openai_yaml() -> None:
    """Render an explicitly supplied empty OpenAI YAML mapping.

    Asserted behaviour
    ------------------
    ``openai_yaml: {}`` writes ``agents/openai.yaml`` holding an empty YAML
    document, so a supplied parameter is acted on rather than silently
    producing no file at all.
    """
    openai_yaml_path = str(pathlib.Path("agents") / "openai.yaml")
    params: codex_cli_skill.CodexCliSkillParams = {
        "name": "Review Skill",
        "openai_yaml": {},
    }

    assert codex_cli_skill.build_extra_files(params) == {openai_yaml_path: "\n"}, (
        "an empty openai_yaml should still write agents/openai.yaml"
    )


def test_build_extra_files_maps_openai_yaml_content() -> None:
    """Render supplied OpenAI YAML content into the skill's agents directory.

    Asserted behaviour
    ------------------
    The verbatim ``openai_yaml_content`` value is written to
    ``agents/openai.yaml`` alongside any operator-supplied extra files.
    """
    params: codex_cli_skill.CodexCliSkillParams = {
        "name": "Review Skill",
        "openai_yaml_content": "model: gpt-4.1\n",
        "extra_files": {"scripts/helper.sh": "echo hello\n"},
    }

    openai_yaml_path = str(pathlib.Path("agents") / "openai.yaml")
    expected = {
        openai_yaml_path: "model: gpt-4.1\n",
        "scripts/helper.sh": "echo hello\n",
    }
    assert codex_cli_skill.build_extra_files(params) == expected, (
        "Codex skill extra files changed"
    )
