"""Test the CodeRabbit CLI Ansible module boundary."""

from __future__ import annotations

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install import (
    InstallConfig,
    InstallerError,
)
from ansible_collections.df12.agent_configs.plugins.modules import coderabbit_cli
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_module_fails,
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.test_coderabbit_cli_module_utils import (
    module_args as _module_args,
)


def test_coderabbit_cli_skips_an_existing_executable(tmp_path: Path) -> None:
    """Keep an existing user-managed CodeRabbit binary unchanged."""
    args = _module_args(tmp_path)
    binary = Path(str(args["install_dir"])) / "coderabbit"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | 0o100)

    result = run_module(coderabbit_cli, args)

    assert result["changed"] is False, "expected result['changed'] to be False"
    assert result["binary_path"] == str(binary), (
        "expected result['binary_path'] to equal str(binary)"
    )


def test_coderabbit_cli_reports_a_change_in_check_mode(tmp_path: Path) -> None:
    """Report installation without downloading or writing in check mode."""
    args = _module_args(tmp_path)
    args["_ansible_check_mode"] = True

    result = run_module(coderabbit_cli, args)

    assert result["changed"] is True, "expected result['changed'] to be True"
    assert result["channel"] == "stable", "expected result['channel'] to equal 'stable'"
    assert not Path(str(result["binary_path"])).exists(), (
        "expected Path(str(result['binary_path'])) not to exist"
    )


def test_coderabbit_cli_returns_an_explicit_channel(tmp_path: Path) -> None:
    """Return an explicit channel when the caller supplies one."""
    args = _module_args(tmp_path)
    args["channel"] = "nightly"
    args["_ansible_check_mode"] = True

    result = run_module(coderabbit_cli, args)

    assert result["channel"] == "nightly", (
        "expected result['channel'] to equal 'nightly'"
    )


def test_coderabbit_cli_installs_a_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Delegate platform and archive installation through the module boundary."""
    args = _module_args(tmp_path)
    install_dir = Path(str(args["install_dir"]))
    calls: list[str] = []

    monkeypatch.setattr(
        coderabbit_cli, "check_required_tools", lambda: calls.append("tools")
    )
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(
        coderabbit_cli,
        "_prepare_install_dir",
        lambda path: (path.mkdir(parents=True, exist_ok=True), calls.append("prepare")),
    )

    def install(path: Path, _platform: tuple[str, str], *, config: object) -> None:
        """Record the install and write an executable stand-in binary."""
        del config
        calls.append("install")
        binary = path / "coderabbit"
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(binary.stat().st_mode | 0o100)

    monkeypatch.setattr(coderabbit_cli, "install_cli", install)

    result = run_module(coderabbit_cli, args)

    assert result["changed"] is True, "expected result['changed'] to be True"
    assert calls == ["tools", "prepare", "install"], (
        "expected calls to match expected output"
    )
    assert (install_dir / "coderabbit").is_file(), (
        "expected install_dir / 'coderabbit' to be a file"
    )


def test_coderabbit_cli_passes_requested_install_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pass non-default release settings to the installer unchanged."""
    args = _module_args(tmp_path)
    args.update({
        "download_url": "https://mirror.example.invalid/coderabbit",
        "version": "v1.2.3",
        "download_retries": 2,
        "download_timeout": 45.5,
    })
    received_configs: list[InstallConfig] = []
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(
        coderabbit_cli,
        "_prepare_install_dir",
        lambda path: path.mkdir(parents=True, exist_ok=True),
    )

    def install(
        path: Path, _platform: tuple[str, str], *, config: InstallConfig
    ) -> None:
        """Record the install configuration and write a stand-in binary."""
        received_configs.append(config)
        binary = path / "coderabbit"
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(binary.stat().st_mode | 0o100)

    monkeypatch.setattr(coderabbit_cli, "install_cli", install)

    result = run_module(coderabbit_cli, args)

    assert result["changed"] is True, "expected result['changed'] to be True"
    assert received_configs == [
        InstallConfig(
            base_url="https://mirror.example.invalid/coderabbit",
            version="v1.2.3",
            max_attempts=2,
            timeout_seconds=45.5,
            use_colour=False,
        )
    ], "expected received_configs to match expected output"


@pytest.mark.parametrize(
    ("parameter", "value", "message"),
    [
        (
            "download_retries",
            0,
            "CodeRabbit CLI download retries must be greater than zero",
        ),
        (
            "download_retries",
            -1,
            "CodeRabbit CLI download retries must be greater than zero",
        ),
        (
            "download_timeout",
            0.0,
            "CodeRabbit CLI download timeout must be greater than zero",
        ),
        (
            "download_timeout",
            -1.0,
            "CodeRabbit CLI download timeout must be greater than zero",
        ),
    ],
)
def test_coderabbit_cli_rejects_non_positive_download_settings(
    tmp_path: Path, parameter: str, value: int | float, message: str
) -> None:
    """Reject invalid retry and timeout values before installation starts."""
    args = _module_args(tmp_path)
    args[parameter] = value

    assert_module_fails(coderabbit_cli, args, message)


@pytest.mark.parametrize(
    "case",
    [
        (
            "download_retries",
            0,
            "CodeRabbit CLI download retries must be greater than zero",
            "existing_executable",
        ),
        (
            "download_retries",
            -1,
            "CodeRabbit CLI download retries must be greater than zero",
            "existing_executable",
        ),
        (
            "download_timeout",
            0.0,
            "CodeRabbit CLI download timeout must be greater than zero",
            "existing_executable",
        ),
        (
            "download_timeout",
            -1.0,
            "CodeRabbit CLI download timeout must be greater than zero",
            "existing_executable",
        ),
        (
            "download_retries",
            0,
            "CodeRabbit CLI download retries must be greater than zero",
            "check_mode",
        ),
        (
            "download_retries",
            -1,
            "CodeRabbit CLI download retries must be greater than zero",
            "check_mode",
        ),
        (
            "download_timeout",
            0.0,
            "CodeRabbit CLI download timeout must be greater than zero",
            "check_mode",
        ),
        (
            "download_timeout",
            -1.0,
            "CodeRabbit CLI download timeout must be greater than zero",
            "check_mode",
        ),
    ],
)
def test_coderabbit_cli_rejects_non_positive_download_settings_before_fast_paths(
    tmp_path: Path,
    case: tuple[str, int | float, str, str],
) -> None:
    """Reject invalid download settings before executable and check-mode exits."""
    parameter, value, message, fast_path = case
    args = _module_args(tmp_path)
    args[parameter] = value
    if fast_path == "existing_executable":
        binary = Path(str(args["install_dir"])) / "coderabbit"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(binary.stat().st_mode | 0o100)
    else:
        args["_ansible_check_mode"] = True

    assert_module_fails(coderabbit_cli, args, message)


def test_executable_file_state_propagates_filesystem_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Do not misreport inaccessible filesystem paths as absent binaries."""
    binary_path = tmp_path / "coderabbit"

    def deny_stat(_path: Path) -> object:
        """Raise a permission error in place of ``Path.stat``."""
        message = "permission denied"
        raise PermissionError(message)

    monkeypatch.setattr(Path, "stat", deny_stat)

    with pytest.raises(PermissionError, match="permission denied"):
        coderabbit_cli._executable_file_state(binary_path)


def test_coderabbit_cli_reports_path_resolution_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return a module failure when resolving managed paths fails."""

    def fail_resolution(_path: str) -> Path:
        """Raise a path resolution error."""
        message = "path resolution error"
        raise OSError(message)

    monkeypatch.setattr(
        coderabbit_cli,
        "expand_home_dir",
        fail_resolution,
    )

    assert_module_fails(
        coderabbit_cli,
        _module_args(tmp_path),
        "path resolution error",
    )


def test_coderabbit_cli_reports_pre_install_executable_probe_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return structured module failures for pre-install filesystem errors."""
    args = _module_args(tmp_path)

    def fail_probe(_path: Path) -> coderabbit_cli._ExecutableFileState:
        """Raise a filesystem error from the pre-install probe."""
        message = "pre-install filesystem error"
        raise OSError(message)

    monkeypatch.setattr(coderabbit_cli, "_executable_file_state", fail_probe)

    with pytest.raises(AnsibleFailJsonError) as exc:
        run_module(coderabbit_cli, args)

    result = exc.value.args[0]
    assert (
        result["msg"]
        == "CodeRabbit CLI installation failed: pre-install filesystem error"
    ), "expected result['msg'] to match expected output"
    assert result["binary_path"] == str(
        Path(str(args["install_dir"])) / "coderabbit"
    ), "expected result['binary_path'] to match expected output"


def test_coderabbit_cli_reports_post_install_executable_probe_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return structured module failures for post-install filesystem errors."""
    args = _module_args(tmp_path)
    probe_calls = 0
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(coderabbit_cli, "_prepare_install_dir", lambda _path: None)
    monkeypatch.setattr(coderabbit_cli, "install_cli", lambda *_args, **_kwargs: None)

    def probe(_path: Path) -> coderabbit_cli._ExecutableFileState:
        """Report a missing binary, then fail the post-install probe."""
        nonlocal probe_calls
        probe_calls += 1
        if probe_calls == 1:
            return coderabbit_cli._ExecutableFileState.MISSING
        message = "post-install filesystem error"
        raise OSError(message)

    monkeypatch.setattr(coderabbit_cli, "_executable_file_state", probe)

    with pytest.raises(AnsibleFailJsonError) as exc:
        run_module(coderabbit_cli, args)

    result = exc.value.args[0]
    assert (
        result["msg"]
        == "CodeRabbit CLI installation failed: post-install filesystem error"
    ), "expected result['msg'] to match expected output"
    assert result["binary_path"] == str(
        Path(str(args["install_dir"])) / "coderabbit"
    ), "expected result['binary_path'] to match expected output"


def test_coderabbit_cli_reports_installer_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return a bounded Ansible failure when installation cannot complete."""
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(coderabbit_cli, "_prepare_install_dir", lambda _path: None)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise an installer error."""
        message = "download HTTP error"
        raise InstallerError(message)

    monkeypatch.setattr(coderabbit_cli, "install_cli", fail)

    assert_module_fails(
        coderabbit_cli,
        _module_args(tmp_path),
        "CodeRabbit CLI installation failed: download HTTP error",
    )


def test_coderabbit_cli_rejects_installation_without_an_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail when the installer completes without publishing CodeRabbit CLI."""
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(coderabbit_cli, "_prepare_install_dir", lambda _path: None)
    monkeypatch.setattr(coderabbit_cli, "install_cli", lambda *_args, **_kwargs: None)

    assert_module_fails(
        coderabbit_cli,
        _module_args(tmp_path),
        "CodeRabbit CLI installation did not create an executable binary",
    )
