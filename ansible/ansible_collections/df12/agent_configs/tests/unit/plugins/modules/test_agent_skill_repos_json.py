"""Verify actual Ansible JSON metadata and repository-credential redaction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repository_module,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    codex_cli_skill_repos,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    upstream,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    set_module_args,
)

# Capture the real envelope handlers before the harness patches the module class.
_REAL_JSON_HANDLERS = {
    "exit_json": basic.AnsibleModule.exit_json,
    "fail_json": basic.AnsibleModule.fail_json,
}


def test_actual_json_keeps_public_source_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Constructor secrecy does not mask public refs, URLs, commits, or pack names."""
    url = upstream(tmp_path / "source")
    monkeypatch.setattr(
        basic.AnsibleModule, "exit_json", _REAL_JSON_HANDLERS["exit_json"]
    )
    set_module_args({
        "repositories": [{"url": url, "version": "main", "include": ["demo"]}],
        "path": str(tmp_path / "installed"),
        "cache_dir": str(tmp_path / "cache"),
    })
    with pytest.raises(SystemExit) as exit_info:
        codex_cli_skill_repos.main()
    assert exit_info.value.code == 0, (
        "A successful real Ansible module invocation should exit with status zero."
    )
    result = json.loads(capsys.readouterr().out)
    assert result["repositories"][0]["url"] == url, (
        "The module result should retain the public repository URL."
    )
    assert result["repositories"][0]["version"] == "main", (
        "The module result should retain the requested public ref."
    )
    assert len(result["repositories"][0]["commit"]) == 40, (
        "The module result should report a full Git commit ID."
    )
    assert result["packs"][0]["name"] == "demo", (
        "The module result should report the discovered pack name."
    )


def test_actual_failure_json_masks_invalid_credential_input(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Invalid raw selections keep credential masking before envelope validation."""
    monkeypatch.setattr(
        basic.AnsibleModule, "fail_json", _REAL_JSON_HANDLERS["fail_json"]
    )
    set_module_args({
        "repositories": [
            {
                "url": "https://account:private-token@example.test/repo.git",
                "unknown": "private-token",
            }
        ]
    })
    with pytest.raises(SystemExit) as exit_info:
        codex_cli_skill_repos.main()
    assert exit_info.value.code == 1, (
        "Invalid credential-bearing repository input should exit as a failure."
    )
    output = capsys.readouterr().out
    assert "private-token" not in output, (
        "Failure JSON should redact the invalid input's private token."
    )
    assert json.loads(output)["failed"] is True, (
        "The actual Ansible failure response should mark the result failed."
    )


def _assert_http_authentication_boundary(
    arguments: list[str],
    options: dict[str, object],
    safe_url: str,
) -> None:
    """Verify real Ansible sends authentication through scoped child configuration."""
    assert safe_url in arguments, (
        "The original host casing and .git path must survive without userinfo"
    )
    assert "fixture-user" not in repr(arguments), (
        "Username must never appear in the Git argument vector"
    )
    assert "json-secret" not in repr(arguments), (
        "Password must never appear in the Git argument vector"
    )
    environment = options.get("environ_update")
    assert isinstance(environment, dict), (
        "Authentication must use the child environment"
    )
    pairs = [
        (
            environment[f"GIT_CONFIG_KEY_{index}"],
            environment[f"GIT_CONFIG_VALUE_{index}"],
        )
        for index in range(int(environment["GIT_CONFIG_COUNT"]))
    ]
    assert (
        f"http.{safe_url}.extraHeader",
        "Authorization: Basic Zml4dHVyZS11c2VyOmpzb24tc2VjcmV0",
    ) in pairs, "Basic authentication must be URL-scoped in child Git configuration"


@pytest.mark.usefixtures("isolated_transport_environment")
def test_actual_json_masks_authenticated_transport_without_masking_public_refs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Valid authenticated input keeps public metadata and a credential-free cache."""
    local_url = upstream(tmp_path / "source")
    url = " HTTPS://fixture-user:json-secret@EXAMPLE.test/team/source.git "
    transport = "https://EXAMPLE.test/team/source.git"
    runner = basic.AnsibleModule.run_command

    def local_transport(
        module: basic.AnsibleModule, arguments: list[str], **options: object
    ) -> tuple:
        """Verify the safe transport boundary before redirecting to the local fixture."""
        if "fetch" in arguments or "ls-remote" in arguments:
            _assert_http_authentication_boundary(arguments, options, transport)
            arguments = [
                local_url if argument == transport else argument
                for argument in arguments
            ]
        return runner(module, arguments, **options)

    monkeypatch.setattr(basic.AnsibleModule, "run_command", local_transport)
    monkeypatch.setattr(
        basic.AnsibleModule, "exit_json", _REAL_JSON_HANDLERS["exit_json"]
    )
    cache = tmp_path / "cache"
    set_module_args({
        "repositories": [{"url": url, "version": "main", "include": ["demo"]}],
        "path": str(tmp_path / "installed"),
        "cache_dir": str(cache),
    })
    with pytest.raises(SystemExit) as exit_info:
        codex_cli_skill_repos.main()
    assert exit_info.value.code == 0, (
        "A valid authenticated module invocation should exit successfully."
    )
    output = capsys.readouterr().out
    assert "fixture-user" not in output, (
        "Public result JSON should not reveal the transport username."
    )
    assert "json-secret" not in output, (
        "Public result JSON should not reveal the transport password."
    )
    result = json.loads(output)
    assert result["repositories"][0]["url"] == "https://example.test/team/source", (
        "Result metadata should expose the normalized public repository URL."
    )
    assert result["repositories"][0]["version"] == "main", (
        "Result metadata should retain the public branch name."
    )
    assert result["packs"][0]["name"] == "demo", (
        "Result metadata should retain the discovered public pack name."
    )
    for path in cache.rglob("*"):
        if path.is_file():
            assert b"json-secret" not in path.read_bytes(), (
                "No cache file should persist the authenticated transport password."
            )
            assert b"fixture-user" not in path.read_bytes(), (
                "No cache file should persist the authenticated transport username."
            )


def test_actual_failure_json_includes_safe_rollback_note(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ansible failure JSON reports rollback notes beside the primary error."""
    monkeypatch.setattr(
        basic.AnsibleModule, "fail_json", _REAL_JSON_HANDLERS["fail_json"]
    )
    primary = OSError("manifest publication failed")
    recovery_path = tmp_path / ".agent-skills-stage-retained" / "backups"
    primary.add_note(
        "Skill pack rollback recovery incomplete: restore backup failed "
        "(OSError, errno=5; 1 occurrence(s)). Retained recovery data: "
        f"{recovery_path}."
    )

    def fail_publication(*_args: object, **_kwargs: object) -> None:
        """Simulate the publication engine's annotated rollback failure."""
        raise primary

    monkeypatch.setattr(
        skill_repository_module.skill_pack_publish,
        "manage_skill_repository_packs",
        fail_publication,
    )
    set_module_args({
        "repositories": ["https://module-user:module-token@example.test/skills.git"],
        "path": str(tmp_path / "installed"),
        "cache_dir": str(tmp_path / "cache"),
    })
    with pytest.raises(SystemExit) as exit_info:
        codex_cli_skill_repos.main()
    assert exit_info.value.code == 1, (
        "An incomplete rollback should retain Ansible's failure exit status."
    )
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["failed"] is True, (
        "The real Ansible failure envelope should mark the task failed."
    )
    message = result["msg"]
    assert message.startswith(str(primary)), (
        "The primary publication failure should remain first and unchanged."
    )
    assert "Skill pack rollback recovery incomplete:" in message, (
        "Ansible failure JSON should expose the recovery diagnostic."
    )
    assert str(recovery_path) in message, (
        "Ansible failure JSON should identify retained recovery data."
    )
    assert "module-token" not in output, (
        "The Ansible failure response must not expose repository credentials."
    )
