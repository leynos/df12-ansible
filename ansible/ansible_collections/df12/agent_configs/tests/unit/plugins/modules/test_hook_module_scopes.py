"""Test hook module scope declarations and resolution."""

from __future__ import annotations

import dataclasses
import types
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_hooks as _config_hooks,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_paths as _config_paths,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_hook,
    factory_droid_hook,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)


@dataclasses.dataclass(frozen=True, slots=True)
class HookSpecCase:
    """One CLI's own hook file at each scope it can resolve.

    The module and its three paths travel together: they are the facts that
    make one CLI's declaration different from another's, and all three paths
    are plain strings, so a case listed positionally could transpose the
    project path with the local one without the type checker objecting. The
    two hook modules group their selection fields this way already.
    """

    module: types.ModuleType
    user_path: str
    project_relative_path: str
    local_relative_path: str


# The two CLI-canonical hook modules share one run sequence. Each still owns
# the facts that make it a different module, so these pin the facts rather than
# the sequence: a regression here would otherwise let one CLI silently copy the
# other's file layout or scope support.
_HOOK_SPEC_CASES = [
    pytest.param(
        HookSpecCase(
            module=claude_code_hook,
            user_path="~/.claude/settings.json",
            project_relative_path=".claude/settings.json",
            local_relative_path=".claude/settings.local.json",
        ),
        id="claude-code",
    ),
    pytest.param(
        HookSpecCase(
            module=factory_droid_hook,
            user_path="~/.factory/settings.json",
            project_relative_path=".factory/settings.json",
            local_relative_path=".factory/settings.local.json",
        ),
        id="factory-droid",
    ),
]


@pytest.mark.parametrize("case", _HOOK_SPEC_CASES)
def test_each_hook_module_declares_its_own_settings_file(case: HookSpecCase) -> None:
    """The modules must retain their distinct settings-file declarations.

    The explicit-path cases in the module tests cannot detect one CLI being
    wired to another CLI's defaults. Pinning each declaration covers the
    scope-derived paths used on managed hosts.
    """
    locations = case.module.SPEC.locations

    assert locations.user_path == case.user_path, "user scope must name this CLI's file"
    assert locations.project_relative_path == case.project_relative_path, (
        "project scope must name this CLI's file"
    )
    assert locations.local_relative_path == case.local_relative_path, (
        "local scope must name this CLI's file"
    )


@pytest.mark.parametrize("case", _HOOK_SPEC_CASES)
def test_a_hook_module_resolves_each_of_its_scopes(
    tmp_path: Path,
    case: HookSpecCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every declared scope resolves to the file the CLI documents.

    ``scope`` is derived from the declaration rather than written out, so this
    exercises the derivation end to end: the resolution the operator's play
    depends on is the one the argument spec now advertises.
    """
    for scope, relative in (
        ("project", case.project_relative_path),
        ("local", case.local_relative_path),
    ):
        result = run_module(
            case.module,
            {
                "agent_executable": "/bin/sh",
                "project_dir": str(tmp_path),
                "scope": scope,
                "event": "Stop",
                "command": "run-checks",
            },
        )

        assert result["path"] == str(tmp_path / relative), (
            f"{scope} scope must resolve to {relative}"
        )

    # User scope is the one resolution that reads the environment rather than
    # the play, so it is asserted by running the module under a known home
    # rather than by inspecting the test's own declared path.
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    user_result = run_module(
        case.module,
        {
            "agent_executable": "/bin/sh",
            "scope": "user",
            "event": "Stop",
            "command": "run-checks",
        },
    )
    expected_user = str(home / Path(case.user_path).relative_to("~"))
    assert user_result["path"] == expected_user, (
        f"user scope must resolve to {case.user_path} under the caller's home"
    )


@pytest.mark.parametrize(
    ("module", "expected_choices"),
    [
        pytest.param(claude_code_hook, ["user", "project", "local"], id="claude-code"),
        pytest.param(factory_droid_hook, ["user", "project", "local"], id="factory"),
    ],
)
def test_a_hook_module_only_offers_the_scopes_it_can_resolve(
    module: types.ModuleType,
    expected_choices: list[str],
) -> None:
    """The advertised scope choices must match the declared locations.

    A CLI with no local file once advertised ``local`` in its documentation
    and then failed at run time. Deriving the choices from the declaration
    removes that class of drift; this pins the derivation.
    """
    spec = module.SPEC
    choices = _config_hooks.build_hook_argument_spec(spec)["scope"]["choices"]

    assert choices == expected_choices, (
        f"expected scope choices {expected_choices!r}, got {choices!r}"
    )


def test_a_local_scope_without_a_local_file_is_not_offered() -> None:
    """A CLI naming no local file must not advertise ``local``.

    This is the regression for the drift the derivation exists to prevent: a
    declaration with no ``local_relative_path`` has no file to write, so the
    scope is absent from the schema rather than accepted and then refused.
    """
    spec = _config_hooks.HookModuleSpec(
        locations=_config_paths.ScopedConfigLocations(
            user_path="~/.example/settings.json",
            project_relative_path=".example/settings.json",
            subject="Example hook path",
        ),
        fields={"command": "command"},
    )

    spec_schema = _config_hooks.build_hook_argument_spec(spec)

    assert spec_schema["scope"]["choices"] == ["user", "project"], (
        "a CLI without a local file must not offer local scope"
    )


def test_hook_arguments_cannot_shadow_the_shared_schema() -> None:
    """A CLI redeclaring a standard argument is a module-authoring error.

    The assertion fires when the argument spec is built, which every module
    does inside its run rather than at import. Left unchecked, a CLI adding
    ``command`` to its own arguments would replace the shared entry and
    quietly change the parameter every caller passes.
    """
    spec = _config_hooks.HookModuleSpec(
        locations=_config_paths.ScopedConfigLocations(
            user_path="~/.example/settings.json",
            project_relative_path=".example/settings.json",
            subject="Example hook path",
        ),
        fields={"command": "command"},
        optional_arguments={"command": {"type": "int"}},
    )

    with pytest.raises(AssertionError, match="shadow the shared schema"):
        _config_hooks.build_hook_argument_spec(spec)
