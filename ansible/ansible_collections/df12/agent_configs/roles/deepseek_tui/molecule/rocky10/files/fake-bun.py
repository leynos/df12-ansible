#!/usr/bin/env python3
"""Fake Bun executable for the DeepSeek-TUI Molecule scenario."""

import fcntl
import json
import os
import stat
import sys
from pathlib import Path

EXPECTED_PACKAGE_SPEC = "deepseek-tui"
PACKAGE_VERSION = "0.8.24"
INSTALL_ARGUMENT_COUNT = 3


def _append_log(argv: list[str]) -> None:
    """Append one fake Bun invocation to the configured JSONL log."""
    log_path = Path(os.environ["BUN_FAKE_LOG"])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "argv": argv,
        "BUN_INSTALL_GLOBAL_DIR": os.environ.get("BUN_INSTALL_GLOBAL_DIR"),
        "BUN_INSTALL_BIN": os.environ.get("BUN_INSTALL_BIN"),
        "PATH": os.environ.get("PATH"),
    }
    with log_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _write_executable(path: Path) -> None:
    """Write a minimal executable shell shim."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _install_package(argv: list[str]) -> int:
    """Install fake DeepSeek-TUI package metadata and command shims.

    Returns
    -------
    int
        Exit code 0 on success, or 2 when the invocation is unsupported.
    """
    if len(argv) != INSTALL_ARGUMENT_COUNT or argv[:2] != ["install", "-g"]:
        print(f"unsupported fake bun install invocation: {argv}", file=sys.stderr)
        return 2
    if argv[2] != EXPECTED_PACKAGE_SPEC:
        print(f"unsupported fake bun package spec: {argv[2]!r}", file=sys.stderr)
        return 2
    global_dir = Path(os.environ["BUN_INSTALL_GLOBAL_DIR"])
    global_bin_dir = Path(os.environ["BUN_INSTALL_BIN"])
    package_json = global_dir / "node_modules" / "deepseek-tui" / "package.json"
    package_json.parent.mkdir(parents=True, exist_ok=True)
    package_json.write_text(
        json.dumps(
            {
                "name": "deepseek-tui",
                "version": PACKAGE_VERSION,
                # As published for this version; without it there is no trust.
                "scripts": {"postinstall": "node scripts/install.js --optional"},
                "bin": {
                    "deepseek": "bin/deepseek.js",
                    "deepseek-tui": "bin/deepseek-tui.js",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _write_executable(global_bin_dir / "deepseek")
    _write_executable(global_bin_dir / "deepseek-tui")
    return 0


def _trust_package() -> int:
    """Record fake trusted dependency metadata.

    Returns
    -------
    int
        Always returns 0.
    """
    global_dir = Path(os.environ["BUN_INSTALL_GLOBAL_DIR"])
    package_json = global_dir / "package.json"
    package_json.parent.mkdir(parents=True, exist_ok=True)
    package_json.write_text(
        json.dumps({"trustedDependencies": ["deepseek-tui"]}, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


def _validate_install_env() -> int | None:
    """Validate environment variables required for the install -g command.

    Returns
    -------
    int | None
        Exit code 2 on the first validation failure, or None when all required
        variables are present.
    """
    missing = [
        name
        for name in ("BUN_INSTALL_GLOBAL_DIR", "BUN_INSTALL_BIN")
        if name not in os.environ
    ]
    if missing:
        print(
            f"missing required environment variables: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 2
    return None


def _validate_trust_env() -> int | None:
    """Validate environment variables required for the pm trust command.

    Returns
    -------
    int | None
        Exit code 2 when BUN_INSTALL_GLOBAL_DIR is absent, or None when it is
        present.
    """
    if "BUN_INSTALL_GLOBAL_DIR" not in os.environ:
        print(
            "missing required environment variable: BUN_INSTALL_GLOBAL_DIR",
            file=sys.stderr,
        )
        return 2
    return None


def _validate_command_env(argv: list[str]) -> int | None:
    """Validate command-specific environment variables.

    Returns
    -------
    int | None
        An exit code on failure, or None when all required variables are
        present.
    """
    if argv[:2] == ["install", "-g"]:
        return _validate_install_env()
    if argv == ["pm", "trust", "deepseek-tui"]:
        return _validate_trust_env()
    return None


def main() -> int:
    """Dispatch supported fake Bun commands.

    Returns
    -------
    int
        Exit code for the selected command, or 2 for an unsupported invocation.
    """
    argv = sys.argv[1:]
    if "BUN_FAKE_LOG" not in os.environ:
        print("missing required environment variable: BUN_FAKE_LOG", file=sys.stderr)
        return 2
    env_error = _validate_command_env(argv)
    if env_error is not None:
        return env_error
    _append_log(argv)
    if argv[:2] == ["install", "-g"]:
        return _install_package(argv)
    if argv == ["pm", "trust", "deepseek-tui"]:
        return _trust_package()
    print(f"unsupported fake bun invocation: {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
