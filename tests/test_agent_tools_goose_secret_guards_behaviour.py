"""Behavioural regression tests for the agent_tools goose provider guards.

The ``agent_tools`` role upserts each catalogue provider's API key and writes
its custom-provider document, gated on a token for that provider in
``agent_tools_goose_provider_keys``.
These tests run the real goose provider tasks through the ansible-runner role
harness so Ansible's argument templating and ``when`` guards execute, rather
than being asserted as text. They pin the observable contract: a catalogue
entry without a token is skipped, and an empty key mapping completes without
writing any goose files.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import yaml
from ansible_runner import interface
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig
from test_yaml_task_utils import load_yaml_mapping

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from role_harness.runner_support import _RunnerLike

AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
AGENT_TOOLS_COLLECTIONS = REPO_ROOT / "ansible/ansible_collections"
GOOSE_PROVIDER_TASKS_FROM = "goose_model_providers.yml"
PROVIDER_KEY_TASK_REGISTER = "agent_tools_goose_secret_results"
PROVIDER_TASK_REGISTER = "agent_tools_goose_provider_results"
PROVIDER_KEY_TASK_TITLE = "Configure goose model-provider secrets"
OPENROUTER_VALUE = "si-test-openrouter-token-7f3c9a"
DEEPSEEK_VALUE = "si-existing-deepseek-token-2a8e"
DEEPSEEK_DOCUMENT = '{\n  "name": "deepseek",\n  "state": "present"\n}\n'


def _provider_catalogue() -> list[dict[str, object]]:
    """Return the provider catalogue declared by the role defaults."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    return typ.cast(
        "list[dict[str, object]]", defaults["agent_tools_goose_model_providers"]
    )


def _captured_stdout(events: list[object]) -> str:
    """Return the concatenated stdout carried by ansible-runner events."""
    return "\n".join(
        str(event.get("stdout", "")) for event in events if isinstance(event, dict)
    )


def _run_guards(
    tmp_path: Path, provider_keys: dict[str, object] | None
) -> tuple[RoleHarness, dict[str, object], str]:
    """Run the goose provider tasks through the ansible-runner role harness.

    Parameters
    ----------
    tmp_path : Path
        Per-test directory for the harness run and its recorded outcomes.
    provider_keys : dict[str, object] | None
        Value supplied for ``agent_tools_goose_provider_keys``; ``None`` leaves
        the role default, an empty mapping.

    Returns
    -------
    tuple[RoleHarness, dict[str, object], str]
        The harness instance, whose home directory holds the written files, the
        recorded register outcomes, and the runner's captured task output.
    """
    captured: list[object] = []

    def recording_runner(**kwargs: object) -> _RunnerLike:
        """Run ansible-runner and retain its events for the leak check."""
        runner = interface.run(**kwargs)
        captured.extend(typ.cast("cabc.Iterable[object]", runner.events))
        return typ.cast("_RunnerLike", runner)

    harness = RoleHarness(
        tmp_path,
        "df12.workstation.agent_tools",
        config=RoleHarnessConfig(
            collections_path=AGENT_TOOLS_COLLECTIONS,
            tasks_from=GOOSE_PROVIDER_TASKS_FROM,
            result_registers=(PROVIDER_KEY_TASK_REGISTER, PROVIDER_TASK_REGISTER),
            runner_run=recording_runner,
        ),
    )
    role_vars: dict[str, object] = {
        "agent_tools_run_runtime_config": True,
        "agent_tools_goose_models_enabled": True,
        "agent_tools_goose_model_providers": _provider_catalogue(),
    }
    if provider_keys is not None:
        role_vars["agent_tools_goose_provider_keys"] = provider_keys
    result = harness.converge(role_vars)
    assert result.is_successful(), f"role harness run failed: {result!r}"
    outcomes = harness.read_outcomes()
    assert outcomes is not None, "the harness must record the register outcomes"
    return harness, outcomes, _captured_stdout(captured)


def _skipped_flags(outcomes: dict[str, object], key: str) -> list[bool]:
    """Return the per-item skip flags recorded for a looped task."""
    task_result = typ.cast("dict[str, object]", outcomes[key])
    results = typ.cast("list[dict[str, object]]", task_result["results"])
    return [bool(result.get("skipped", False)) for result in results]


def _seed_existing_artefacts(home: Path) -> None:
    """Write an existing DeepSeek secret and provider document under *home*."""
    goose_dir = home / ".config/goose"
    providers_dir = goose_dir / "custom_providers"
    providers_dir.mkdir(parents=True)
    (goose_dir / "secrets.yaml").write_text(
        yaml.safe_dump({"DEEPSEEK_API_KEY": DEEPSEEK_VALUE}), encoding="utf-8"
    )
    (providers_dir / "deepseek.json").write_text(DEEPSEEK_DOCUMENT, encoding="utf-8")


def test_openrouter_only_token_skips_deepseek(tmp_path: Path) -> None:
    """A host with only the OpenRouter token provisions only OpenRouter."""
    home = tmp_path / "home"
    _seed_existing_artefacts(home)
    _harness, outcomes, output = _run_guards(tmp_path, {"openrouter": OPENROUTER_VALUE})

    assert _skipped_flags(outcomes, PROVIDER_KEY_TASK_REGISTER) == [True, False], (
        "the DeepSeek secret must skip while the OpenRouter secret is written"
    )
    assert _skipped_flags(outcomes, PROVIDER_TASK_REGISTER) == [True, False], (
        "the DeepSeek provider document must skip while OpenRouter is written"
    )

    secrets = yaml.safe_load(
        (home / ".config/goose/secrets.yaml").read_text(encoding="utf-8")
    )
    assert secrets == {
        "DEEPSEEK_API_KEY": DEEPSEEK_VALUE,
        "OPENROUTER_API_KEY": OPENROUTER_VALUE,
    }, f"the existing DeepSeek secret must survive, got: {secrets}"
    providers_dir = home / ".config/goose/custom_providers"
    assert (providers_dir / "openrouter.json").exists(), (
        "the OpenRouter provider document must be written"
    )
    assert (providers_dir / "deepseek.json").read_text(encoding="utf-8") == (
        DEEPSEEK_DOCUMENT
    ), "the skipped provider must leave its existing document unchanged"
    assert PROVIDER_KEY_TASK_TITLE in output, (
        "the leak check must see the secret task's captured output"
    )
    assert OPENROUTER_VALUE not in output, (
        "the provider token must not appear in captured task output"
    )


def test_empty_provider_keys_skip_all_providers(tmp_path: Path) -> None:
    """A host without provider keys leaves existing goose files untouched."""
    home = tmp_path / "home"
    _seed_existing_artefacts(home)
    _harness, outcomes, _output = _run_guards(tmp_path, None)

    assert _skipped_flags(outcomes, PROVIDER_KEY_TASK_REGISTER) == [True, True], (
        "every secret must skip when no provider keys are supplied"
    )
    assert _skipped_flags(outcomes, PROVIDER_TASK_REGISTER) == [True, True], (
        "every provider document must skip when no provider keys are supplied"
    )
    secrets = yaml.safe_load(
        (home / ".config/goose/secrets.yaml").read_text(encoding="utf-8")
    )
    assert secrets == {"DEEPSEEK_API_KEY": DEEPSEEK_VALUE}, (
        f"skipped providers must leave the existing secrets untouched, got: {secrets}"
    )
    providers_dir = home / ".config/goose/custom_providers"
    assert (providers_dir / "deepseek.json").read_text(encoding="utf-8") == (
        DEEPSEEK_DOCUMENT
    ), "skipped providers must leave existing provider documents unchanged"
    assert not (providers_dir / "openrouter.json").exists(), (
        "no provider document must be written when no provider keys are supplied"
    )
