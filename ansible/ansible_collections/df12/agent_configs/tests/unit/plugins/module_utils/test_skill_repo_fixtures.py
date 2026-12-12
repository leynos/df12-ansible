"""Create real local Git repositories for repository skill-pack contracts."""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)


def _git_environment() -> dict[str, str]:
    """Isolate fixture Git from host routing, configuration, hooks and signing.

    Returns
    -------
    dict[str, str]
        Clean inherited environment with private Git configuration settings.
    """
    excluded = {"GH_TOKEN", "GITHUB_TOKEN", "BASH_ENV"}
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in excluded
    }
    environment["PATH"] = os.pathsep.join(
        part
        for part in environment.get("PATH", "").split(os.pathsep)
        if ".lody" not in Path(part).parts
    )
    environment.update({
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        # Snapshot checks need the object directory to stay still while read.
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "gc.auto",
        "GIT_CONFIG_VALUE_0": "0",
        "GIT_CONFIG_KEY_1": "maintenance.auto",
        "GIT_CONFIG_VALUE_1": "false",
    })
    return environment


def git(repository: Path, *arguments: str) -> str:
    """Run Git in a fixture repository and return its text output.

    Parameters
    ----------
    repository
        Existing working repository.
    arguments
        Arguments passed to Git after the repository selection.

    Returns
    -------
    str
        Standard output with trailing whitespace removed.
    """
    return subprocess.check_output(
        [
            GitModule.get_bin_path("git", required=True),
            "-C",
            str(repository),
            *arguments,
        ],
        text=True,
        env=_git_environment(),
    ).strip()


def upstream(path: Path, root: str = "skills", name: str = "demo") -> str:
    """Create a committed pack with binary, nested, and executable support files.

    Parameters
    ----------
    path
        New working repository directory.
    root
        Root-level pack container, normally ``skills`` or ``skill``.
    name
        Immediate child pack name.

    Returns
    -------
    str
        Local ``file://`` repository URL.
    """
    path.mkdir(parents=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "fixture@example.test")
    git(path, "config", "user.name", "Skill fixture")
    pack = path / root / name
    (pack / "scripts").mkdir(parents=True)
    (pack / "SKILL.md").write_text("# Fixture\n", encoding="utf-8")
    (pack / "payload.bin").write_bytes(b"\x00\xff\x80\n")
    script = pack / "scripts" / "run"
    script.write_bytes(b"#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    commit(path)
    return path.as_uri()


def commit(path: Path) -> str:
    """Commit all fixture changes and return the new full object identifier.

    Parameters
    ----------
    path
        Fixture working repository containing changes.

    Returns
    -------
    str
        Commit object identifier.
    """
    git(path, "add", "--all")
    git(path, "commit", "-m", "Fixture update")
    return git(path, "rev-parse", "HEAD")


@dataclasses.dataclass
class GitModule(FakeModule):
    """Execute real Git while retaining the repository's FakeModule exits."""

    commands: list[list[str]] = dataclasses.field(default_factory=list)

    @staticmethod
    def get_bin_path(name: str, *, required: bool = False) -> str:
        """Resolve a fixture command from PATH.

        Parameters
        ----------
        name
            Executable basename.
        required
            Whether absence is a failure.

        Returns
        -------
        str
            Resolved executable path.

        Raises
        ------
        RuntimeError
            If a fixture executable is unavailable.
        """
        binary = shutil.which(name, path=_git_environment().get("PATH"))
        if binary is None:
            message = f"Missing executable {name}; required={required}"
            raise RuntimeError(message)
        return binary

    def run_command(self, arguments: list[str], **options: object) -> tuple:
        """Run an argument vector with Ansible-compatible binary output.

        Parameters
        ----------
        arguments
            Command argument vector.
        options
            Ansible command options, including encoding and environment updates.

        Returns
        -------
        tuple
            Exit status, standard output, and standard error.
        """
        self.commands.append(arguments)
        environment = _git_environment()
        updates = options.get("environ_update")
        if isinstance(updates, dict):
            environment.update(updates)
        process = subprocess.run(
            arguments, capture_output=True, check=False, env=environment
        )
        if options.get("encoding", "utf-8") is None:
            return process.returncode, process.stdout, process.stderr
        return (
            process.returncode,
            process.stdout.decode("utf-8"),
            process.stderr.decode("utf-8"),
        )


def snapshot(root: Path) -> dict[str, tuple[int, int, bytes | None]]:
    """Capture filesystem state relevant to repository-skill write checks.

    The root and every descendant returned by :meth:`Path.rglob` are included.
    Relative paths map to the entry's full mode, nanosecond modification time,
    and regular-file bytes. Directories and non-file entries have ``None`` for
    their bytes. A missing root produces an empty mapping.

    Read access times are intentionally excluded: reading file contents may
    update them on some filesystems, and they do not indicate a write by the
    operation under test.

    Parameters
    ----------
    root
        Filesystem root to inspect. The root itself is represented by ``.``
        when it exists.

    Returns
    -------
    dict[str, tuple[int, int, bytes | None]]
        Mapping from relative paths to ``(st_mode, st_mtime_ns, contents)``.
        Regular files, including file symlinks as reported by
        :meth:`Path.is_file`, contain their bytes; directories and other
        entries contain ``None``.

    Notes
    -----
    Including directories and the root detects changes to their modes and
    modification times as well as changes to file contents. File contents are
    read as bytes so binary fixtures compare exactly. Access times are not
    recorded, even though reading contents may affect them.
    """
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): (
            path.stat().st_mode,
            path.stat().st_mtime_ns,
            path.read_bytes() if path.is_file() else None,
        )
        for path in [root, *root.rglob("*")]
    }


def prepare_three_pack_update(tmp_path: Path) -> tuple[Path, GitModule, dict, bytes]:
    """Prepare installed originals and updated sources for rollback contracts.

    Parameters
    ----------
    tmp_path
        Isolated workspace containing the source, cache and destination.

    Returns
    -------
    tuple of Path, GitModule, dict and bytes
        Installed root, command module, engine options and original manifest.
        The upstream already contains committed replacement bytes for all packs.
    """
    source = tmp_path / "source"
    url = upstream(source, name="alpha")
    for name in ("beta", "gamma"):
        pack = source / "skills" / name
        pack.mkdir()
        (pack / "SKILL.md").write_text("# Fixture\n", encoding="utf-8")
    commit(source)
    root = tmp_path / "installed"
    module = GitModule()
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    manage_skill_repository_packs(module, str(root), "codex", **options)
    manifest = (root / ".agent-skills-git.json").read_bytes()
    for name in ("alpha", "beta", "gamma"):
        (source / "skills" / name / "SKILL.md").write_text("new", encoding="utf-8")
    commit(source)
    return root, module, options, manifest
