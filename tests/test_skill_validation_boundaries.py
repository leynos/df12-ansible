"""Verify skill validation errors at the Ansible module boundary."""

from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    deepseek_tui_skill,
    goose_custom_provider,
    goose_extension,
    goose_hints,
    goose_plugin,
    goose_recipe,
    goose_secret,
    goose_skill,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)


@pytest.mark.parametrize(
    ("module", "args", "expected"),
    [
        pytest.param(
            goose_custom_provider,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose custom provider path name='example' "
            "scope='project': project_dir is required when scope is not 'user'",
            id="custom-provider",
        ),
        pytest.param(
            goose_extension,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose config path name='example' "
            "scope='project': project_dir is required when scope is not 'user'",
            id="extension",
        ),
        pytest.param(
            goose_hints,
            {"state": "absent", "scope": "project"},
            "failed to resolve goose hints path scope='project': "
            "project_dir is required when scope is not 'user'",
            id="hints",
        ),
        pytest.param(
            goose_plugin,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose plugin directory name='example' "
            "scope='project': project_dir is required when scope is not 'user'",
            id="plugin",
        ),
        pytest.param(
            goose_recipe,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose recipe path name='example' "
            "scope='project': project_dir is required when scope is not 'user'",
            id="recipe",
        ),
        pytest.param(
            goose_secret,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose secrets path name='example' "
            "scope='project': project_dir is required when scope is not 'user'",
            id="secret",
        ),
        pytest.param(
            goose_skill,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve goose skill directory name='example' "
            "scope='project' state='absent': "
            "project_dir is required when scope is not 'user'",
            id="skill",
        ),
        pytest.param(
            deepseek_tui_skill,
            {"name": "example", "state": "absent", "scope": "project"},
            "failed to resolve DeepSeek-TUI skill directory name='example' "
            "scope='project' state='absent': "
            "project_dir is required when scope is not 'user'",
            id="deepseek-tui-skill",
        ),
    ],
)
def test_missing_project_directory_reports_exact_failure(
    module: ModuleType, args: dict[str, object], expected: str
) -> None:
    """Translate each skill path resolver failure into its Ansible message."""
    module_test_utils.set_module_args(args)
    with pytest.raises(module_test_utils.AnsibleFailJsonError) as exc:
        module.main()
    assert exc.value.args[0]["msg"] == expected, "path failure message changed"


def test_scalar_secret_document_reports_exact_failure(tmp_path: Path) -> None:
    """Reject a non-mapping secrets document without altering it."""
    path = tmp_path / "secrets.yaml"
    original = "- not-a-mapping\n"
    path.write_text(original, encoding="utf-8")
    module_test_utils.set_module_args({
        "name": "EXAMPLE_KEY",
        "value": "secret",
        "path": str(path),
    })
    with pytest.raises(module_test_utils.AnsibleFailJsonError) as exc:
        goose_secret.main()
    assert exc.value.args[0]["msg"] == f"Expected YAML mapping in {path}", (
        "the document shape failure must reach the module unchanged"
    )
    assert path.read_text(encoding="utf-8") == original, (
        "a rejected secrets document must remain unchanged"
    )
