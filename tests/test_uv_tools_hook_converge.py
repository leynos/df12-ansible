"""Run the uv_tools role against fake uv through sequences of hook damage.

Each example converges a host, damages the hook, and converges again, checking
the real receipt and console script after every run instead of assuming what a
repair produces. Examples are few because every converge runs Ansible.
"""

import json
import os
import tempfile
import typing as typ
from pathlib import Path

import pytest
from hypothesis import HealthCheck, Phase, example, given, settings
from hypothesis import strategies as st
from test_uv_tools_hook_pin import (
    HOOK_NAME,
    HOOK_REPOSITORY,
    OTHER_COMMIT,
    _defaults,
    _hook_reinstalls,
    _prepare_uv_tools_integration_workspace,
    _receipt,
    _run_role,
    _run_role_result,
    _seed_hook,
)

PINNED = _defaults()["uv_tools_post_turn_hook_rev"]

type Damage = typ.Literal["none", "missing", "not_executable", "other_rev"]
DAMAGES: tuple[Damage, ...] = typ.get_args(Damage.__value__)


def _apply(tmp_path: Path, env: dict[str, str], damage: Damage) -> None:
    """Damage the installed hook the way a host can drift."""
    script = tmp_path / "shims" / HOOK_NAME
    match damage:
        case "missing":
            script.unlink()
        case "not_executable":
            script.chmod(0o644)
        case "other_rev":
            spec = f"{HOOK_NAME} @ git+{HOOK_REPOSITORY}@{OTHER_COMMIT}"
            _seed_hook(tmp_path, env, spec)
        case _:
            pass


def _assert_converged(tmp_path: Path) -> None:
    """Require the receipt to name the pin and the script to be runnable."""
    assert f'git = "{HOOK_REPOSITORY}?rev={PINNED}"' in _receipt(tmp_path), (
        "the receipt must record the pinned repository and commit"
    )
    script = tmp_path / "shims" / HOOK_NAME
    assert script.is_file(), "the console script must exist"
    assert script.stat().st_mode & 0o100, "the console script must be executable"


def _uninstalls(tmp_path: Path) -> list[list[str]]:
    """Return every recorded uv invocation that removes a tool."""
    lines = (tmp_path / "commands.jsonl").read_text().splitlines()
    return [a for a in (json.loads(line)["argv"] for line in lines) if "uninstall" in a]


# Every converge runs Ansible (about ten seconds), so the sequences are a small
# explicit set that together cover each damage kind and the no-damage step,
# rather than generated ones; the whole state space is covered in
# test_uv_tools_hook_decision.
@settings(
    deadline=None,
    phases=[Phase.explicit],
    suppress_health_check=[HealthCheck.too_slow],
)
@example(damages=["missing", "other_rev"])
@example(damages=["not_executable", "none"])
@given(damages=st.lists(st.sampled_from(DAMAGES), min_size=1, max_size=2))
def test_role_repairs_each_damage_once_and_then_settles(
    damages: list[Damage],
) -> None:
    """Repair every real damage with one reinstall, uninstall nothing, then idle."""
    with tempfile.TemporaryDirectory(prefix="hook-converge-") as raw:
        tmp_path = Path(raw)
        playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
        _run_role(tmp_path, env, playbook)
        _assert_converged(tmp_path)
        expected = _hook_reinstalls(tmp_path)

        for damage in damages:
            _apply(tmp_path, env, damage)
            _run_role(tmp_path, env, playbook)

            expected += 0 if damage == "none" else 1
            assert _hook_reinstalls(tmp_path) == expected, (
                f"{damage} must cost exactly {0 if damage == 'none' else 1} reinstall"
            )
            _assert_converged(tmp_path)

        _run_role(tmp_path, env, playbook)

        assert _hook_reinstalls(tmp_path) == expected, "a repaired host is a no-op"
        assert not _uninstalls(tmp_path), "nothing is ever uninstalled"


def test_unreadable_receipt_fails_the_role_without_reinstalling(
    tmp_path: Path,
) -> None:
    """Fail on a receipt that exists but cannot be read, rather than replace it."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    _run_role(tmp_path, env, playbook)
    before = _hook_reinstalls(tmp_path)
    receipt = tmp_path / "tools" / HOOK_NAME / "uv-receipt.toml"
    receipt.unlink()
    # A directory cannot be slurped, even by root, so this holds on any runner.
    receipt.mkdir()

    result = _run_role_result(env, playbook)

    assert result.returncode != 0, "an unreadable receipt must fail the run"
    assert "post-turn quality hook receipt" in result.stdout, (
        f"the failure must come from the receipt read: {result.stdout}"
    )
    assert _hook_reinstalls(tmp_path) == before, "the role must not reinstall"
    assert receipt.is_dir(), "the damaged receipt must be left for the operator"


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores mode 000; the directory case covers it"
)
def test_receipt_file_ansible_cannot_read_fails_the_role_without_reinstalling(
    tmp_path: Path,
) -> None:
    """Fail on a regular receipt with mode 000, rather than replace the hook."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    _run_role(tmp_path, env, playbook)
    before = _hook_reinstalls(tmp_path)
    receipt = tmp_path / "tools" / HOOK_NAME / "uv-receipt.toml"
    original = receipt.read_text()
    receipt.chmod(0o000)
    try:
        result = _run_role_result(env, playbook)
    finally:
        receipt.chmod(0o644)

    assert result.returncode != 0, "an unreadable receipt must fail the run"
    assert "post-turn quality hook receipt" in result.stdout, (
        f"the failure must come from the receipt read: {result.stdout}"
    )
    assert _hook_reinstalls(tmp_path) == before, "the role must not reinstall"
    assert receipt.read_text() == original, "the receipt must be left untouched"
