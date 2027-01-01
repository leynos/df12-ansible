"""Behaviour tests for the ``df12.buildlimits.handover`` role.

The role runs locally through the repository's role harness against files in
a temporary home, which is everything it touches: it plans with the
``compiler_wrappers`` module and writes with the structured-file modules.
"""

from __future__ import annotations

import json
import os
import tomllib
import typing as typ

import pytest
from handover_role_support import (
    handover_vars,
    make_harness,
    recorded_reloads,
    seed_home,
)
from role_harness import FailedRoleResult, RoleHarness, SuccessfulRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def harness(tmp_path: Path) -> RoleHarness:
    """Run the handover role from the repository's collections."""
    return make_harness(tmp_path)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Give a home the settings that the sccache role leaves behind."""
    return seed_home(tmp_path)


def _cargo(home: Path) -> dict[str, object]:
    """Parse the Cargo configuration.

    Returns
    -------
    dict[str, object]
        The parsed document.
    """
    return tomllib.loads((home / ".cargo/config.toml").read_text(encoding="utf-8"))


def _claude(home: Path) -> dict[str, object]:
    """Parse the Claude settings.

    Returns
    -------
    dict[str, object]
        The parsed document.
    """
    return json.loads((home / ".claude/settings.json").read_text(encoding="utf-8"))


def test_takeover_is_idempotent_and_reversible(
    harness: RoleHarness, home: Path
) -> None:
    """Admission takes the settings, a re-run changes nothing, and disabling restores."""
    before = (_cargo(home), _claude(home))
    adapter = str(home / ".local/bin/build-limits-rustc")

    taken = harness.converge(handover_vars(home))
    assert isinstance(taken, SuccessfulRoleResult), taken
    build = typ.cast("dict[str, object]", _cargo(home)["build"])
    assert build["rustc-wrapper"] == adapter, build
    assert build["jobs"] == 4, "unrelated Cargo settings are kept"
    claude_env = typ.cast("dict[str, object]", _claude(home)["env"])
    assert claude_env["RUSTC_WRAPPER"] == adapter, claude_env
    assert claude_env["SCCACHE_DIR"] == "/c", "unrelated agent settings are kept"
    shell = (home / ".bashrc.d/60-x").read_text(encoding="utf-8")
    assert f"export RUSTC_WRAPPER={adapter}" in shell, shell
    environment_d = (home / ".config/environment.d/60-x.conf").read_text("utf-8")
    assert f'RUSTC_WRAPPER="{adapter}"' in environment_d, environment_d

    runtime_dir = f"/run/user/{os.getuid()}"
    assert recorded_reloads(home) == [f"--user daemon-reload {runtime_dir}"], (
        "writing the environment.d drop-in reloads the user manager once"
    )

    again = harness.idempotence(handover_vars(home))
    assert again.is_successful(), again
    assert again.changed_count == 0, again
    assert len(recorded_reloads(home)) == 1, "an unchanged drop-in needs no reload"

    given_back = harness.converge(handover_vars(home, "absent"))
    assert isinstance(given_back, SuccessfulRoleResult), given_back
    assert (_cargo(home), _claude(home)) == before, "every setting is restored"
    assert not (home / ".local/state/handover.json").exists(), "record removed"
    assert not (home / ".bashrc.d/60-x").exists(), "shell fragment removed"
    assert not (home / ".config/environment.d/60-x.conf").exists(), "drop-in removed"

    assert len(recorded_reloads(home)) == 2, "removing the drop-in reloads the manager"

    settled = harness.idempotence(handover_vars(home, "absent"))
    assert settled.is_successful(), settled
    assert settled.changed_count == 0, settled
    assert len(recorded_reloads(home)) == 2, "nothing left to remove needs no reload"


@pytest.mark.parametrize(
    "prior", [None, "/opt/previous-wrapper"], ids=["absent-prior", "present-prior"]
)
def test_enabled_takeover_retires_a_moved_codex_setting(
    harness: RoleHarness, home: Path, prior: str | None
) -> None:
    """A moved Codex key is restored before its replacement is recorded."""
    adapter = str(home / ".local/bin/build-limits-rustc")
    codex_config = home / ".codex/config.toml"
    codex_config.parent.mkdir(parents=True)
    codex_config.write_text(
        f'[env]\nRUSTC_WRAPPER = "{adapter}"\n\n[features]\ngoals = true\n',
        encoding="utf-8",
    )
    role_vars = handover_vars(home)
    role_vars["handover_settings"] = [
        {
            "path": str(codex_config),
            "format": "toml",
            "key": "shell_environment_policy.set.RUSTC_WRAPPER",
            "value": adapter,
        }
    ]
    record_path = home / ".local/state/handover.json"
    record_path.parent.mkdir(parents=True)
    record_path.write_text(
        json.dumps({
            "version": 1,
            "entries": [
                {
                    "path": str(codex_config),
                    "format": "toml",
                    "key": "env.RUSTC_WRAPPER",
                    "prior": prior,
                    "managed": adapter,
                }
            ],
        }),
        encoding="utf-8",
    )

    migrated = harness.converge(role_vars)

    assert isinstance(migrated, SuccessfulRoleResult), migrated
    codex = tomllib.loads(codex_config.read_text(encoding="utf-8"))
    # Codex ignores ``env``, so no earlier value is given back to it.
    assert "RUSTC_WRAPPER" not in codex.get("env", {}), codex
    policy = typ.cast("dict[str, object]", codex["shell_environment_policy"])
    policy_set = typ.cast("dict[str, object]", policy["set"])
    assert policy_set["RUSTC_WRAPPER"] == adapter, policy_set
    assert codex["features"] == {"goals": True}, "unrelated settings survive"

    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert [(entry["path"], entry["key"]) for entry in record["entries"]] == [
        (str(codex_config), "shell_environment_policy.set.RUSTC_WRAPPER")
    ], record

    settled = harness.idempotence(role_vars)
    assert settled.is_successful(), settled
    assert settled.changed_count == 0, settled


def test_a_setting_for_the_table_codex_ignores_is_refused(
    harness: RoleHarness, home: Path
) -> None:
    """The takeover cannot be asked to write Codex's top-level ``env``."""
    codex_config = home / ".codex/config.toml"
    codex_config.parent.mkdir(parents=True)
    codex_config.write_text("[features]\ngoals = true\n", encoding="utf-8")
    cargo_before = (home / ".cargo/config.toml").read_bytes()
    role_vars = handover_vars(home)
    settings = typ.cast("list[object]", role_vars["handover_settings"])
    settings.append({
        "path": str(codex_config),
        "format": "toml",
        "key": "env.RUSTC_WRAPPER",
        "value": "/adapter",
    })

    result = harness.converge(role_vars)

    assert isinstance(result, FailedRoleResult), result
    assert codex_config.read_text("utf-8") == "[features]\ngoals = true\n", result
    assert (home / ".cargo/config.toml").read_bytes() == cargo_before, result
    assert not (home / ".local/state/handover.json").exists(), "nothing recorded"


def test_disabling_removes_a_recorded_codex_env_value(
    harness: RoleHarness, home: Path
) -> None:
    """Giving back removes the managed value and writes no earlier one."""
    codex_config = home / ".codex/config.toml"
    codex_config.parent.mkdir(parents=True)
    codex_config.write_text('[env]\nRUSTC_WRAPPER = "/adapter"\n', encoding="utf-8")
    record = home / ".local/state/handover.json"
    record.parent.mkdir(parents=True)
    entry = {
        "path": str(codex_config),
        "format": "toml",
        "key": "env.RUSTC_WRAPPER",
        "prior": "/opt/previous-wrapper",
        "managed": "/adapter",
    }
    record.write_text(json.dumps({"version": 1, "entries": [entry]}), encoding="utf-8")

    result = harness.converge(handover_vars(home) | {"handover_state": "absent"})

    assert isinstance(result, SuccessfulRoleResult), result
    written = tomllib.loads(codex_config.read_text(encoding="utf-8"))
    assert "RUSTC_WRAPPER" not in written.get("env", {}), written
    assert not record.exists(), "the record is complete and removed"


def test_an_unknown_wrapper_stops_the_takeover(
    harness: RoleHarness, home: Path
) -> None:
    """A wrapper the site did not declare is never silently replaced."""
    (home / ".cargo/config.toml").write_text(
        '[build]\nrustc-wrapper = "/opt/custom-wrapper"\n', encoding="utf-8"
    )
    result = harness.converge(handover_vars(home))
    assert isinstance(result, FailedRoleResult), result
    build = typ.cast("dict[str, object]", _cargo(home)["build"])
    assert build["rustc-wrapper"] == "/opt/custom-wrapper", "nothing was replaced"
    assert not (home / ".local/state/handover.json").exists(), "nothing recorded"


def test_check_mode_writes_nothing(harness: RoleHarness, home: Path) -> None:
    """A dry run reports the takeover and leaves every file alone."""
    before = (_cargo(home), _claude(home))
    result = harness.check(handover_vars(home))
    assert result.is_successful(), result
    assert result.changed_count > 0, "the takeover is reported"
    assert (_cargo(home), _claude(home)) == before, "no setting changed"
    assert not (home / ".local/state/handover.json").exists(), "nothing recorded"
    assert recorded_reloads(home) == [], "a dry run never reloads the user manager"


def test_environment_d_values_keep_their_literal_contents(
    harness: RoleHarness, home: Path
) -> None:
    """Spaces, dollars, backslashes and quotes survive environment.d parsing."""
    role_vars = handover_vars(home)
    role_vars["handover_environment"] = {"BUILD_LIMITS_X": 'a b$HOME\\c"d`e'}
    result = harness.converge(role_vars)
    assert isinstance(result, SuccessfulRoleResult), result
    environment_d = (home / ".config/environment.d/60-x.conf").read_text("utf-8")
    # systemd reads \\, \" and \` inside double quotes as the bare
    # character, and $$ as a literal dollar rather than an expansion.
    assert 'BUILD_LIMITS_X="a b$$HOME\\\\c\\"d\\`e"' in environment_d, environment_d


@pytest.mark.parametrize("value", ["", "two\nlines"], ids=["empty", "multi-line"])
def test_values_environment_d_cannot_hold_stop_the_takeover(
    harness: RoleHarness, home: Path, value: str
) -> None:
    """A value environment.d would drop or split is refused before any change."""
    before = (_cargo(home), _claude(home))
    role_vars = handover_vars(home)
    role_vars["handover_environment"] = {"BUILD_LIMITS_X": value}
    result = harness.converge(role_vars)
    assert isinstance(result, FailedRoleResult), result
    assert (_cargo(home), _claude(home)) == before, "no setting changed"
    assert not (home / ".local/state/handover.json").exists(), "nothing recorded"


def _with_mold_jobs(home: Path) -> dict[str, object]:
    """Add the optional ``MOLD_JOBS`` setting to the base role variables.

    Returns
    -------
    dict[str, object]
        The role variables with ``MOLD_JOBS=1`` in every target.
    """
    role_vars = handover_vars(home)
    settings = typ.cast("list[dict[str, object]]", role_vars["handover_settings"])
    role_vars["handover_settings"] = [
        *settings,
        {
            "path": str(home / ".claude/settings.json"),
            "format": "json",
            "key": "env.MOLD_JOBS",
            "value": "1",
        },
        {
            "path": str(home / ".codex/config.toml"),
            "format": "toml",
            "key": "shell_environment_policy.set.MOLD_JOBS",
            "value": "1",
        },
    ]
    environment = typ.cast("dict[str, str]", role_vars["handover_environment"])
    role_vars["handover_environment"] = {**environment, "MOLD_JOBS": "1"}
    return role_vars


def test_an_optional_setting_is_retired_while_admission_stays(
    harness: RoleHarness, home: Path
) -> None:
    """Dropping MOLD_JOBS removes it everywhere and keeps everything else."""
    adapter = str(home / ".local/bin/build-limits-rustc")
    shell_path = home / ".bashrc.d/60-x"
    environment_d_path = home / ".config/environment.d/60-x.conf"

    codex = home / ".codex/config.toml"
    codex.parent.mkdir()
    codex.write_text(
        'model = "m"\n[shell_environment_policy]\ninherit = "all"\n',
        encoding="utf-8",
    )

    taken = harness.converge(_with_mold_jobs(home))
    assert isinstance(taken, SuccessfulRoleResult), taken
    policy = tomllib.loads(codex.read_text("utf-8"))["shell_environment_policy"]
    assert policy["set"]["MOLD_JOBS"] == "1", policy
    assert "export MOLD_JOBS=1" in shell_path.read_text("utf-8"), "shell has it"
    assert 'MOLD_JOBS="1"' in environment_d_path.read_text("utf-8"), "drop-in"
    claude_env = typ.cast("dict[str, object]", _claude(home)["env"])
    assert claude_env["MOLD_JOBS"] == "1", claude_env
    again = harness.idempotence(_with_mold_jobs(home))
    assert again.is_successful(), again
    assert again.changed_count == 0, again

    reloads = len(recorded_reloads(home))
    retired = harness.converge(handover_vars(home))
    assert isinstance(retired, SuccessfulRoleResult), retired
    assert len(recorded_reloads(home)) == reloads + 1, (
        "dropping a variable from environment.d reloads the user manager"
    )
    assert "MOLD_JOBS" not in shell_path.read_text("utf-8"), "shell cleared"
    assert "MOLD_JOBS" not in environment_d_path.read_text("utf-8"), "drop-in"
    claude_env = typ.cast("dict[str, object]", _claude(home)["env"])
    assert "MOLD_JOBS" not in claude_env, claude_env
    assert claude_env["RUSTC_WRAPPER"] == adapter, "admission stays in place"
    assert claude_env["SCCACHE_DIR"] == "/c", "unrelated agent settings are kept"
    build = typ.cast("dict[str, object]", _cargo(home)["build"])
    assert build["rustc-wrapper"] == adapter, build
    assert build["jobs"] == 4, "unrelated Cargo settings are kept"
    codex_config = tomllib.loads(codex.read_text("utf-8"))
    assert codex_config["model"] == "m", "unrelated Codex settings are kept"
    policy = codex_config["shell_environment_policy"]
    assert policy["inherit"] == "all", policy
    assert "MOLD_JOBS" not in policy.get("set", {}), policy
    record = json.loads((home / ".local/state/handover.json").read_text("utf-8"))
    assert "env.MOLD_JOBS" not in json.dumps(record), record

    settled = harness.idempotence(handover_vars(home))
    assert settled.is_successful(), settled
    assert settled.changed_count == 0, settled
