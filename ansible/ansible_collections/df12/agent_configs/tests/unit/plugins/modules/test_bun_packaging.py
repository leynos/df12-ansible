"""Test Bun metadata, environment, and path resolution helpers."""

from __future__ import annotations

import getpass
import json
import os
import re
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.bun_test_support import (
    BunPathResolverCase,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_paths,
)


def test_bun_package_json_path_handles_scoped_packages() -> None:
    """Verify scoped package names resolve beneath ``node_modules``."""
    assert_equal(
        bun_common.package_json_path(Path("/global"), "@scope/tool"),
        Path("/global/node_modules/@scope/tool/package.json"),
        "bun_common.package_json_path should handle scoped package paths",
    )


def test_bun_read_installed_version(tmp_path: Path) -> None:
    """Verify the installed version is read from package metadata when present."""
    package_json = tmp_path / "package.json"

    assert_is(
        bun_common.read_installed_version(package_json),
        None,
        "bun_common.read_installed_version should return None for missing metadata",
    )

    package_json.write_text(json.dumps({"version": "1.2.3"}))

    assert_equal(
        bun_common.read_installed_version(package_json),
        "1.2.3",
        "bun_common.read_installed_version should read package version",
    )


def test_bun_is_trusted_dependency(tmp_path: Path) -> None:
    """Verify trust detection reads ``trustedDependencies`` from the global manifest."""
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    package_json = global_dir / "package.json"

    assert_is(
        bun_common.is_trusted_dependency(global_dir, "@scope/tool"),
        False,
        "bun_common.is_trusted_dependency should return False without package metadata",
    )

    package_json.write_text(json.dumps({"trustedDependencies": ["@scope/tool"]}))

    assert_is(
        bun_common.is_trusted_dependency(global_dir, "@scope/tool"),
        True,
        "bun_common.is_trusted_dependency should detect trusted package",
    )


@pytest.mark.parametrize("payload", [b"{not json", b"\xff"])
def test_bun_manifest_decode_errors_name_the_file(
    tmp_path: Path, payload: bytes
) -> None:
    """Report a malformed manifest as a domain error naming the file.

    Parameters
    ----------
    tmp_path : Path
        Directory holding the manifests under test.

    Asserted behaviour
    ------------------
    Every reader that decodes a ``package.json`` raises ``ValueError`` rather
    than letting ``json.JSONDecodeError`` escape with a position but no file name.
    ``main()`` therefore reports which manifest needs repairing. Both the
    package metadata and the global manifest are covered.
    """
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    manifest = global_dir / "package.json"
    manifest.write_bytes(payload)
    package_json = tmp_path / "package.json"
    package_json.write_bytes(payload)

    for path, reader in (
        (package_json, lambda: bun_common.read_installed_version(package_json)),
        (manifest, lambda: bun_common.read_installed_target(global_dir, "css-view")),
        (manifest, lambda: bun_common.is_trusted_dependency(global_dir, "@scope/tool")),
    ):
        with pytest.raises(ValueError, match=re.escape(str(path))) as exc:
            reader()
        assert_is(
            type(exc.value),
            ValueError,
            f"the error for {path} should be the domain ValueError",
        )


def test_bun_build_env_adds_global_bin_dir_to_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the Bun environment prepends the global bin directory to ``PATH``."""
    controlled_path = "/usr/local/bin:/usr/bin"
    monkeypatch.setenv("PATH", controlled_path)
    global_bin_dir = tmp_path / "bin"

    env = bun_common.build_bun_env(tmp_path / "global", global_bin_dir)

    assert_equal(
        env["PATH"],
        f"{global_bin_dir!s}:{controlled_path}",
        "bun_global should expose Bun shims to package lifecycle scripts",
    )


def test_bun_expand_home_uses_home_for_tilde(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify tilde paths expand against ``HOME``."""
    home = str(tmp_path)
    monkeypatch.setenv("HOME", home)

    assert_equal(
        bun_paths.expand_home("~"),
        home,
        "bun_paths.expand_home should expand bare tilde",
    )
    assert_equal(
        bun_paths.expand_home("~/projects"),
        str(Path(home) / "projects"),
        "bun_paths.expand_home should expand tilde-prefixed paths",
    )


def test_bun_expand_home_uses_system_home_when_home_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify tilde paths fall back to the system home when ``HOME`` is unset."""
    monkeypatch.delenv("HOME", raising=False)
    system_home = Path.home()

    assert_equal(
        bun_paths.expand_home("~"),
        str(system_home),
        "bun_paths.expand_home should use system home when HOME is missing",
    )
    assert_equal(
        bun_paths.expand_home("~/projects"),
        str(system_home / "projects"),
        "bun_paths.expand_home should expand child path without HOME",
    )


def test_bun_expand_home_preserves_expanduser_user_lookup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify ``~user`` paths keep ``expanduser`` semantics."""
    monkeypatch.setenv("HOME", str(tmp_path))
    user_path = f"~{getpass.getuser()}/projects"

    assert_equal(
        bun_paths.expand_home(user_path),
        # Keep an independent oracle for the Path-based implementation.
        # See site issue 281.
        os.path.expanduser(user_path),  # ruff: ignore[os-path-expanduser]
        "bun_paths.expand_home should preserve expanduser user lookup",
    )


def test_bun_expand_home_returns_original_unknown_user_path() -> None:
    """Verify ``~user`` paths for unknown users are returned unchanged."""
    user_path = "~definitely-no-such-user-xyz/projects"

    assert_equal(
        bun_paths.expand_home(user_path),
        user_path,
        "bun_paths.expand_home should preserve unknown user paths",
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            BunPathResolverCase(
                resolver=bun_paths.resolve_global_dir,
                env_var_name="BUN_INSTALL_GLOBAL_DIR",
                env_value="~/bun-global",
                explicit_param=None,
                expected_suffix="bun-global",
            ),
            id="global-dir-from-env",
        ),
        pytest.param(
            BunPathResolverCase(
                resolver=bun_paths.resolve_global_dir,
                env_var_name="BUN_INSTALL_GLOBAL_DIR",
                env_value="~/ignored-global",
                explicit_param="~/explicit-global",
                expected_suffix="explicit-global",
            ),
            id="global-dir-explicit-overrides-env",
        ),
        pytest.param(
            BunPathResolverCase(
                resolver=bun_paths.resolve_global_bin_dir,
                env_var_name="BUN_INSTALL_BIN",
                env_value="~/bun-bin",
                explicit_param=None,
                expected_suffix="bun-bin",
            ),
            id="global-bin-dir-from-env",
        ),
        pytest.param(
            BunPathResolverCase(
                resolver=bun_paths.resolve_global_bin_dir,
                env_var_name="BUN_INSTALL_BIN",
                env_value="~/ignored-bin",
                explicit_param="~/explicit-bin",
                expected_suffix="explicit-bin",
            ),
            id="global-bin-dir-explicit-overrides-env",
        ),
    ],
)
def test_bun_path_resolvers_follow_precedence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: BunPathResolverCase,
) -> None:
    """Verify Bun path resolvers prefer explicit values over the environment."""
    home = str(tmp_path)
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv(case.env_var_name, case.env_value)

    assert_equal(
        case.resolver(case.explicit_param),
        str(Path(home) / case.expected_suffix),
        f"{case.resolver.__name__} should prefer explicit value, then {case.env_var_name}",
    )
