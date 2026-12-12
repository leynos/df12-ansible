"""Verify that uv_tools pins the post-turn quality hook to one commit.

The hook is the only uv tool installed from a commit rather than floating. The
contract tests here check that one role variable names the commit and that the
install task derives everything from it. The behaviour tests run the role
through ``ansible-playbook`` against the fake uv fixture to prove that an
existing unpinned install is replaced exactly once and that a current install
is left alone.
"""

import json
import re
import subprocess
import typing as typ
from pathlib import Path

import pytest
import yaml
from test_uv_tools_role import REPO_ROOT, UV_TOOLS_DEFAULTS, UV_TOOLS_TASKS
from test_uv_tools_role_behaviour import (
    _prepare_uv_tools_integration_workspace,
    _require_ansible_playbook,
)
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

HOOK_NAME = "post-turn-quality-stop-hook"
HOOK_REPOSITORY = "https://github.com/leynos/post-turn-quality-stop-hook"
HOOK_TAG = "v0.1.0"
HOOK_COMMIT_RE = re.compile(r"\b[0-9a-f]{40}\b")
UNPINNED_SPEC = f"git+{HOOK_REPOSITORY}.git"


def _defaults() -> dict[str, str]:
    """Return the role defaults as a mapping."""
    loaded = yaml.safe_load(UV_TOOLS_DEFAULTS.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "expected uv_tools defaults to be a mapping"
    return loaded


def test_hook_is_pinned_to_a_full_commit_in_one_variable() -> None:
    """Name the repository and a full lower-case commit in the role defaults."""
    defaults = _defaults()

    assert defaults["uv_tools_post_turn_hook_repository"] == HOOK_REPOSITORY, (
        "the hook must be installed from its upstream repository"
    )
    assert HOOK_COMMIT_RE.fullmatch(defaults["uv_tools_post_turn_hook_rev"]), (
        "the hook pin must be a full 40-digit lower-case commit, not a tag"
    )


def test_pin_documents_its_release_tag_and_why_the_commit_is_pinned() -> None:
    """Keep the tag and the reason for pinning a commit next to the pin."""
    text = UV_TOOLS_DEFAULTS.read_text(encoding="utf-8")

    assert HOOK_TAG in text, "the pin must record the release tag it resolves"
    assert re.search(r"tag can be\s+(?:#\s+)?moved", text), (
        "the pin must explain why a commit is pinned instead of the mutable tag"
    )


def test_pinned_commit_is_named_only_by_the_role_default_and_its_spec() -> None:
    """Allow the commit only in the role default and its mirrored spec default.

    The role contract test requires the argument spec to repeat a literal
    default exactly, so a bump edits those two lines and nothing else.
    """
    pinned = _defaults()["uv_tools_post_turn_hook_rev"]
    offenders = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in (REPO_ROOT / "ansible").rglob("*")
        if path.is_file()
        and ".uv" not in path.parts
        and pinned in path.read_text(encoding="utf-8", errors="ignore")
    ]

    assert sorted(offenders) == [
        "ansible/ansible_collections/df12/workstation/roles/uv_tools/defaults/main.yml",
        "ansible/ansible_collections/df12/workstation/roles/uv_tools/meta/argument_specs.yml",
    ], (
        f"only the uv_tools default and spec may name the pinned commit, found {offenders}"
    )


def test_hook_install_task_derives_its_spec_from_the_pin() -> None:
    """Build the requirement from the role variables and request a reinstall."""
    task = find_yaml_task(
        load_yaml_tasks(UV_TOOLS_TASKS), "Install the pinned post-turn quality hook"
    )
    # YAML is untyped; the assertions below check the shape that the cast claims.
    module_args = typ.cast("dict[str, str]", task["df12.packaging.uv_tool"])

    assert module_args["name"] == HOOK_NAME, "the task must install the hook"
    assert " ".join(module_args["spec"].split()) == (
        f"{HOOK_NAME} @ git+{{{{ uv_tools_post_turn_hook_repository }}}}"
        "@{{ uv_tools_post_turn_hook_rev }}"
    ), "the spec must be a name-qualified Git requirement at the pinned commit"
    assert module_args["reinstall"] == "{{ uv_tools_hook_needs_install }}", (
        "the task must reinstall exactly when the receipt check says so"
    )


def _run_role_result(
    env: dict[str, str], playbook: Path, extra_vars: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the uv_tools role once and return the finished process."""
    command = [_require_ansible_playbook(), "-i", "localhost,", str(playbook)]
    if extra_vars is not None:
        command += ["--extra-vars", json.dumps(extra_vars)]
    return subprocess.run(
        command,
        check=False,
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=300,
    )


def _run_role(tmp_path: Path, env: dict[str, str], playbook: Path) -> None:
    """Run the uv_tools role once and require success."""
    result = _run_role_result(env, playbook)
    assert result.returncode == 0, (
        f"uv_tools role failed: stdout={result.stdout} stderr={result.stderr}"
    )


def _hook_reinstalls(tmp_path: Path) -> int:
    """Count forced hook reinstalls recorded by fake uv."""
    log = tmp_path / "commands.jsonl"
    argvs = [json.loads(line)["argv"] for line in log.read_text().splitlines()]
    return sum(1 for argv in argvs if "--reinstall" in argv and HOOK_NAME in argv[-1])


def _seed_hook(tmp_path: Path, env: dict[str, str], spec: str) -> None:
    """Install the hook through fake uv from an arbitrary requirement."""
    subprocess.run(
        [str(tmp_path / "bin" / "uv"), "tool", "install", spec],
        check=True,
        env=env,
        capture_output=True,
    )


def _seed_unpinned_hook(tmp_path: Path, env: dict[str, str]) -> None:
    """Install the hook as an earlier role version did, from the repository HEAD."""
    _seed_hook(tmp_path, env, UNPINNED_SPEC)


def _receipt(tmp_path: Path) -> str:
    """Return the hook's fake uv receipt."""
    return (tmp_path / "tools" / HOOK_NAME / "uv-receipt.toml").read_text()


def test_existing_unpinned_install_is_replaced_once_then_left_alone(
    tmp_path: Path,
) -> None:
    """Converge an unpinned host to the pin, in place, and stay idempotent."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    pinned = _defaults()["uv_tools_post_turn_hook_rev"]
    _seed_unpinned_hook(tmp_path, env)
    assert f"?rev={pinned}" not in _receipt(tmp_path), "fixture must start unpinned"

    _run_role(tmp_path, env, playbook)

    assert f'git = "{HOOK_REPOSITORY}?rev={pinned}"' in _receipt(tmp_path), (
        "the first run must record the pinned commit in the receipt"
    )
    assert _hook_reinstalls(tmp_path) == 1, "the unpinned install is replaced once"

    _run_role(tmp_path, env, playbook)

    assert _hook_reinstalls(tmp_path) == 1, "a current install must not be reinstalled"
    uninstalls = [
        line
        for line in (tmp_path / "commands.jsonl").read_text().splitlines()
        if f'"uninstall", "{HOOK_NAME}"' in line
    ]
    assert not uninstalls, "the hook must be replaced in place, never uninstalled"


@pytest.mark.parametrize("damage", ["missing", "not_executable"])
def test_broken_console_script_is_repaired(tmp_path: Path, damage: str) -> None:
    """Reinstall a pinned hook whose console script is missing or not runnable."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    _run_role(tmp_path, env, playbook)
    before = _hook_reinstalls(tmp_path)
    script = tmp_path / "shims" / HOOK_NAME
    if damage == "missing":
        script.unlink()
    else:
        script.chmod(0o644)

    _run_role(tmp_path, env, playbook)

    assert _hook_reinstalls(tmp_path) == before + 1, "a broken script is reinstalled"
    assert script.is_file(), "the repaired script must exist"
    assert script.stat().st_mode & 0o100, "the repaired script must be executable"


OTHER_COMMIT = "0123456789abcdef0123456789abcdef01234567"
OTHER_REPOSITORY = "https://github.com/example/post-turn-quality-stop-hook"


@pytest.mark.parametrize(
    ("repository", "commit"),
    [
        pytest.param(HOOK_REPOSITORY, OTHER_COMMIT, id="other-commit"),
        pytest.param(OTHER_REPOSITORY, None, id="other-repository-same-commit"),
    ],
)
def test_receipt_naming_another_source_is_replaced_once(
    tmp_path: Path, repository: str, commit: str | None
) -> None:
    """Reinstall exactly once when the receipt names another commit or repository."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    pinned = _defaults()["uv_tools_post_turn_hook_rev"]
    spec = f"{HOOK_NAME} @ git+{repository}@{commit or pinned}"
    _seed_hook(tmp_path, env, spec)
    assert f'git = "{HOOK_REPOSITORY}?rev={pinned}"' not in _receipt(tmp_path), (
        "fixture must start with a receipt that is not the pin"
    )

    _run_role(tmp_path, env, playbook)

    assert f'git = "{HOOK_REPOSITORY}?rev={pinned}"' in _receipt(tmp_path), (
        "the replacement must record the pinned repository and commit"
    )
    assert _hook_reinstalls(tmp_path) == 1, "a stale receipt is replaced once"

    _run_role(tmp_path, env, playbook)

    assert _hook_reinstalls(tmp_path) == 1, "the converged host is left alone"


def _hook_install_commands(tmp_path: Path) -> list[list[str]]:
    """Return every recorded fake uv invocation that names the hook."""
    log = tmp_path / "commands.jsonl"
    if not log.exists():
        return []
    argvs = [json.loads(line)["argv"] for line in log.read_text().splitlines()]
    return [argv for argv in argvs if "install" in argv and HOOK_NAME in argv[-1]]


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("rev", "v0.1.0", id="tag-name"),
        pytest.param("rev", "1b2879b", id="abbreviated-sha"),
        pytest.param("rev", "", id="empty"),
        pytest.param("rev", "main", id="branch-name"),
        pytest.param(
            "rev", "1B2879B1F5E63137B8A26CD2030F1C28F6AE5BE5", id="upper-case"
        ),
        pytest.param("rev", "1b2879b1f5e63137b8a26cd2030f1c28f6ae5be50", id="too-long"),
        pytest.param("rev", "g" * 40, id="non-hex"),
        pytest.param("rev", f"{OTHER_COMMIT}\n", id="trailing-newline"),
        pytest.param("repository", "http://github.com/leynos/hook", id="plain-http"),
        pytest.param(
            "repository", "https://user:token@github.com/leynos/hook", id="credentials"
        ),
        pytest.param(
            "repository", "https://github.com/leynos/hook?ref=x", id="query-string"
        ),
        pytest.param("repository", "", id="empty-repository"),
        pytest.param(
            "repository", "https://github.com/leynos/hook\n", id="repository-newline"
        ),
    ],
)
def test_invalid_pin_stops_the_role_before_uv_is_touched(
    tmp_path: Path, variable: str, value: str
) -> None:
    """Fail with the role's diagnostic and run no uv command for a bad pin."""
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)

    result = _run_role_result(
        env, playbook, {f"uv_tools_post_turn_hook_{variable}": value}
    )

    assert result.returncode != 0, "a movable or malformed pin must fail the run"
    assert "full 40-digit lower-case commit" in result.stdout, (
        f"the role's pin diagnostic is missing: {result.stdout}"
    )
    assert not (tmp_path / "commands.jsonl").exists(), (
        "no uv command may run before the pin is validated"
    )
    assert not _hook_install_commands(tmp_path), "the hook must not be installed"
