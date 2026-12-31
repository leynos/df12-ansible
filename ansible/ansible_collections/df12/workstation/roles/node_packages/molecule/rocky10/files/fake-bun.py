#!/usr/bin/env python3
"""Fake Bun executable used by the node_packages Molecule scenario.

The fixture simulates the Bun commands that the role needs for deterministic
tests: global installs, package trust metadata, command logging, and the
Chromium cache markers created by the css-view post-install path.

Molecule installs this script as ``/root/.bun/bin/bun`` and calls it through
Ansible tasks. For local checks, provide the same environment variables the
module sets, for example:

    BUN_INSTALL_GLOBAL_DIR=/tmp/bun/global BUN_INSTALL_BIN=/tmp/bun/bin \
        BUN_FAKE_LOG=/tmp/fake-bun-log/bun-commands.jsonl \
        python fake-bun.py install -g markdownlint-cli2

The Rocky 10 Molecule tests rely on the JSONL command log and the generated
package metadata to assert install, trust, PATH, and browser-cache behaviour.
"""

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

# The lifecycle scripts each published package declares, read from the npm
# registry and, for css-view, from the revision the role pins. A package that is
# not listed declares none, so it has nothing to trust.
PUBLISHED_SCRIPTS: dict[str, dict[str, str]] = {
    "@anthropic-ai/claude-code": {
        "prepare": "node -e 'process.exit(process.env.AUTHORIZED ? 0 : 1)'",
        "postinstall": "node -e \"require('./install.cjs')\"",
    },
    "@astudioplus/codegraph-mcp": {"postinstall": "node bin/postinstall.js"},
    "@asyncapi/cli": {"postinstall": "node ./scripts/enableAutoComplete.js"},
    "@ataraxy-labs/sem": {"postinstall": "node ./scripts/postinstall.mjs"},
    "@mermaid-js/mermaid-cli": {"prepare": "tsc && vite build"},
    "agent-browser": {"postinstall": "node scripts/postinstall.js"},
    "css-view": {"postinstall": "bunx playwright install chromium firefox webkit"},
    "droid": {"postinstall": "node install.js"},
    "firecrawl-mcp": {"prepare": "npm run build"},
    "pnpm": {"preinstall": "node install.js", "postinstall": "node install.js"},
    "puppeteer": {"postinstall": "node install.mjs"},
    "typescript-language-server": {"prepare": "husky"},
}


def _default_log_path() -> Path:
    """Return the per-process command log path under the runtime directory."""
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", tempfile.gettempdir()))
    return runtime_dir / f"fake-bun-{os.getuid()}" / f"bun-commands-{os.getpid()}.jsonl"


def _resolve_log_path() -> Path:
    """Return the log path requested by the environment, else the default."""
    requested = os.environ.get("BUN_FAKE_LOG") or os.environ.get("BUN_LOG_PATH")
    return Path(requested) if requested else _default_log_path()


def _append_log_line(log_path: Path, line: str) -> None:
    """Append one line to the log, refusing to write through a symlink."""
    parent = log_path.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if log_path.is_symlink():
        msg = f"refusing to write fake Bun log through symlink: {log_path}"
        print(msg, file=sys.stderr)
        raise SystemExit(2)

    flags = os.O_APPEND | os.O_WRONLY | os.O_CREAT
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(log_path, flags, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as log:
        log.write(line)


def _require_env_path(name: str) -> Path:
    """Return the path in environment variable ``name``, exiting if it is unset."""
    value = os.environ.get(name)
    if not value:
        print(f"fake bun requires {name} to be set", file=sys.stderr)
        raise SystemExit(2)
    return Path(value)


def package_from_target(target: str) -> tuple[str, str]:
    """Parse an npm target string into a package name and version.

    Parameters
    ----------
    target : str
        Package target passed to ``bun install -g``.

    Returns
    -------
    tuple[str, str]
        Package name and version. Defaults to ``"0.0.0"`` when no version is
        found, treats ``git+https`` css-view targets as ``css-view``, and
        preserves scoped package names that start with ``@``.
    """
    if target.startswith("git+https://github.com/leynos/css-view"):
        return "css-view", "0.0.0"

    if target.startswith("@"):
        package_part, _, version = target.rpartition("@")
        if "/" in package_part and version:
            return package_part, version
        return target, "0.0.0"

    package_part, separator, version = target.rpartition("@")
    if separator and package_part and version:
        return package_part, version
    return target, "0.0.0"


def package_json_path(global_dir: Path, package_name: str) -> Path:
    """Build the fake global package metadata path.

    Parameters
    ----------
    global_dir : Path
        Bun global installation directory.
    package_name : str
        Package name to locate under ``node_modules``.

    Returns
    -------
    Path
        Path to the package's ``package.json`` file, including scoped package
        path components.
    """
    return global_dir / "node_modules" / Path(*package_name.split("/")) / "package.json"


def write_json(path: Path, data: dict[str, object]) -> None:
    """Write formatted JSON after creating parent directories.

    Parameters
    ----------
    path : Path
        Destination file path.
    data : dict[str, object]
        JSON-serializable mapping to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def append_log(argv: list[str]) -> None:
    """Append a fake Bun invocation record to the JSONL command log.

    Parameters
    ----------
    argv : list[str]
        Command-line arguments passed to the fake Bun executable.
    """
    entry = {
        "argv": argv,
        "cwd": os.getcwd(),
        "BUN_INSTALL_GLOBAL_DIR": os.environ.get("BUN_INSTALL_GLOBAL_DIR"),
        "BUN_INSTALL_BIN": os.environ.get("BUN_INSTALL_BIN"),
        "PATH": os.environ.get("PATH"),
    }
    _append_log_line(_resolve_log_path(), json.dumps(entry, sort_keys=True) + "\n")


def record_installed_target(global_dir: Path, package_name: str, target: str) -> None:
    """Record the requested target in the fake global manifest.

    Parameters
    ----------
    global_dir : Path
        Bun global installation directory.
    package_name : str
        Package name installed under ``node_modules``.
    target : str
        Install target as the fake Bun received it.

    Raises
    ------
    TypeError
        If the manifest records a ``dependencies`` value that is not a JSON
        object, which no assignment could extend.

    Notes
    -----
    Real Bun records the requested target in the ``dependencies`` map of the
    global ``package.json``: a git or URL spec in the form it was given, a
    pinned version as that version and a bare name as a caret range. The module
    reads that entry to decide whether a pinned spec moved,
    so the fixture records it to keep the scenario faithful.
    """
    manifest = global_dir / "package.json"
    data: dict[str, object] = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    )
    dependencies = data.get("dependencies")
    if dependencies is None:
        dependencies = {}
        data["dependencies"] = dependencies
    if not isinstance(dependencies, dict):
        msg = f"{manifest} records a dependencies value that is not an object"
        raise TypeError(msg)
    if target == package_name:
        dependencies[package_name] = "^0.0.0"
    else:
        dependencies[package_name] = target.removeprefix(f"{package_name}@")
    write_json(manifest, data)


def install_package(argv: list[str]) -> int:
    """Install a fake global package and executable shim.

    Parameters
    ----------
    argv : list[str]
        Bun install arguments, with the target package specifier as the last
        item.

    Returns
    -------
    int
        Process exit code. Returns ``0`` after writing package metadata and
        executable shims.
    """
    target = argv[-1]
    package_name, version = package_from_target(target)
    global_dir = _require_env_path("BUN_INSTALL_GLOBAL_DIR")
    global_bin_dir = _require_env_path("BUN_INSTALL_BIN")

    write_json(
        package_json_path(global_dir, package_name),
        {
            "name": package_name,
            "version": version,
            "bin": {package_name.split("/")[-1]: "bin/tool.js"},
            "scripts": PUBLISHED_SCRIPTS.get(package_name, {}),
        },
    )
    record_installed_target(global_dir, package_name, target)
    global_bin_dir.mkdir(parents=True, exist_ok=True)

    binary_name = package_name.split("/")[-1]
    binary = global_bin_dir / binary_name
    if package_name == "agent-browser":
        binary.write_text(
            "#!/usr/bin/env sh\n"
            'test "$1" = install || exit 2\n'
            "touch /tmp/agent-browser-install-ran\n",
            encoding="utf-8",
        )
    else:
        binary.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if package_name == "@typescript/native-preview":
        tsgo = global_bin_dir / "tsgo"
        tsgo.write_text(
            "#!/usr/bin/env sh\n"
            'test "$1" = --version && echo "Version 7.0.0-fake"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        tsgo.chmod(tsgo.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return 0


def trust_package(argv: list[str]) -> int:
    """Mark a fake package as trusted for postinstall scripts.

    Parameters
    ----------
    argv : list[str]
        Bun trust arguments, with the package name as the last item.

    Returns
    -------
    int
        Process exit code. Returns ``0`` after updating trusted dependency
        metadata and creating css-view browser cache markers when applicable.
    """
    package_name = argv[-1]
    global_dir = _require_env_path("BUN_INSTALL_GLOBAL_DIR")
    package_json = global_dir / "package.json"

    if package_json.exists():
        data = json.loads(package_json.read_text(encoding="utf-8"))
    else:
        data = {}
    trusted = data.setdefault("trustedDependencies", [])
    if package_name not in trusted:
        trusted.append(package_name)
    write_json(package_json, data)

    if package_name == "css-view":
        cache = Path.home() / ".cache" / "ms-playwright"
        for browser_dir in ("chromium-1217", "chromium_headless_shell-1217"):
            (cache / browser_dir).mkdir(parents=True, exist_ok=True)

    return 0


def main() -> int:
    """Dispatch supported fake Bun subcommands.

    Parameters
    ----------
    None
        Reads command-line arguments from ``sys.argv``.

    Returns
    -------
    int
        Process exit code. Returns ``2`` for unsupported fake Bun invocations.
    """
    argv = sys.argv[1:]
    append_log(argv)

    if argv == ["--version"]:
        print("1.4.2")
        return 0

    if len(argv) >= 3 and argv[:2] == ["install", "-g"]:
        return install_package(argv)
    if len(argv) == 3 and argv[:2] == ["pm", "trust"]:
        return trust_package(argv)
    if len(argv) == 3 and argv[:2] == ["remove", "-g"]:
        return 0

    print(f"unsupported fake bun invocation: {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
