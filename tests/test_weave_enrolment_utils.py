"""Localhost harness for converging the Weave role's enrolment tasks.

The ``weave`` role keeps its global-attributes policy in ``tasks/legacy.yml``
and ``tasks/attributes.yml``, which use the collection's typed cleanup module
and builtin modules. This harness applies both task files, in the role's
order, through ``ansible-playbook``
against a scratch owner home, so the behaviour tests observe what real Git
resolves rather than re-deriving the role's Jinja. It never touches the
invoking user's configuration: ``HOME``, the optional ``XDG_CONFIG_HOME`` and
every Git invocation are confined to the test's temporary directory, and system
Git configuration is ignored.

Examples
--------
>>> from pathlib import Path
>>> owner = OwnerHome(Path("/tmp/example"))
>>> owner.default_attributes.relative_to(owner.home).as_posix()
'.config/git/attributes'
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import sys
import typing as typ
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLES_PATH = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"
COLLECTIONS_PATH = REPO_ROOT / "ansible/ansible_collections"
PLAYBOOK_TIMEOUT_SECONDS = 180
MANAGED_BEGIN = "# BEGIN ANSIBLE MANAGED BLOCK - weave user-wide enrolment"
MANAGED_END = "# END ANSIBLE MANAGED BLOCK - weave user-wide enrolment"
_RECAP_CHANGED = re.compile(r"^localhost\s*:\s*ok=\d+\s+changed=(\d+)", re.MULTILINE)
_PLAYBOOK = """---
- name: Converge user-wide Weave enrolment
  hosts: localhost
  connection: local
  gather_facts: true
  gather_subset:
    - min
  tasks:
    - name: Remove legacy Weave activation
      ansible.builtin.include_role:
        name: weave
        tasks_from: legacy

    - name: Apply the Weave enrolment tasks
      ansible.builtin.include_role:
        name: weave
        tasks_from: attributes
"""


@dataclasses.dataclass(frozen=True, slots=True)
class ConvergeResult:
    """Outcome of one enrolment converge.

    Parameters
    ----------
    returncode : int
        The ``ansible-playbook`` exit status.
    output : str
        Combined standard output and error, kept for failure diagnostics.
    """

    returncode: int
    output: str

    @property
    def changed_count(self) -> int:
        """The ``changed`` total from the play recap."""
        match = _RECAP_CHANGED.search(self.output)
        assert match is not None, f"the play recap is missing:\n{self.output}"
        return int(match.group(1))


@dataclasses.dataclass(slots=True)
class OwnerHome:
    """A scratch owner account whose Git state the role may manage.

    Parameters
    ----------
    root : Path
        Temporary directory holding the home and every scratch repository.
    xdg_config_home : Path | None, default=None
        Value exported as ``XDG_CONFIG_HOME``; ``None`` leaves it unset.
    """

    root: Path
    xdg_config_home: Path | None = None

    @property
    def home(self) -> Path:
        """The owner's home directory."""
        return self.root / "home"

    @property
    def default_attributes(self) -> Path:
        """Git's default global attributes path without XDG overrides."""
        return self.home / ".config/git/attributes"

    def environment(self) -> dict[str, str]:
        """Return the isolated process environment for Ansible and Git."""
        environment = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "ANSIBLE_ROLES_PATH": str(ROLES_PATH),
            # The legacy task calls the agent_configs cleanup module, so the
            # harness must expose the repository's own collections.
            "ANSIBLE_COLLECTIONS_PATH": str(COLLECTIONS_PATH),
            "ANSIBLE_NOCOLOR": "true",
            "ANSIBLE_FORCE_COLOR": "false",
            "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-tmp"),
            "TMPDIR": str(self.root),
        }
        if self.xdg_config_home is not None:
            environment["XDG_CONFIG_HOME"] = str(self.xdg_config_home)
        return environment

    def converge(
        self,
        *,
        extensions: object = None,
        check_mode: bool = False,
    ) -> ConvergeResult:
        """Apply ``tasks/legacy.yml`` and ``tasks/attributes.yml`` to this home.

        ``extensions`` may be any value an inventory could supply, including
        an invalid one, so a test can prove cleanup still precedes validation.
        """
        self.home.mkdir(parents=True, exist_ok=True)
        playbook = self.root / "weave-enrolment.yml"
        playbook.write_text(_PLAYBOOK, encoding="utf-8")
        extra: dict[str, object] = {"ansible_python_interpreter": sys.executable}
        if extensions is not None:
            extra["weave_global_merge_extensions"] = extensions
        argv = [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            "-e",
            json.dumps(extra),
            str(playbook),
        ]
        if check_mode:
            argv.append("--check")
        try:
            completed = subprocess.run(
                argv,
                check=False,
                # A relative attributes path resolves against this directory, so
                # a stray write would land inside the scratch root, not the repo.
                cwd=self.root,
                env=self.environment(),
                text=True,
                capture_output=True,
                timeout=PLAYBOOK_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            msg = f"the enrolment converge exceeded {PLAYBOOK_TIMEOUT_SECONDS} seconds"
            raise AssertionError(msg) from exc
        return ConvergeResult(completed.returncode, completed.stdout + completed.stderr)

    def git(
        self, *arguments: str, cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run Git as the owner without raising on a non-zero status."""
        return subprocess.run(
            ["git", *arguments],
            check=False,
            cwd=cwd or self.root,
            env=self.environment(),
            text=True,
            capture_output=True,
        )

    def repository(self, name: str) -> Path:
        """Create an empty repository with no attributes and a commit identity."""
        path = self.root / "repositories" / name
        self._must(
            self.git(
                "init", "--quiet", "--template=", "--initial-branch=main", str(path)
            )
        )
        for key, value in (
            ("user.name", "Weave fixture"),
            ("user.email", "weave@example.invalid"),
            ("commit.gpgsign", "false"),
        ):
            self._must(self.git("config", key, value, cwd=path))
        return path

    def merge_attribute(self, repository: Path, path: str) -> str:
        """Query the merge attribute Git resolves for *path* in *repository*.

        This only reads: build the repository with :meth:`repository` first.

        Parameters
        ----------
        repository : Path
            An existing repository, usually without attributes of its own.
        path : str
            The path whose ``merge`` attribute to resolve.

        Returns
        -------
        str
            ``weave``, ``text``, ``unspecified``, ``unset`` or another value.
        """
        result = self._must(self.git("check-attr", "merge", "--", path, cwd=repository))
        prefix = f"{path}: merge: "
        assert result.stdout.startswith(prefix), (
            f"unexpected check-attr output {result.stdout!r}"
        )
        return result.stdout.removeprefix(prefix).strip()

    @staticmethod
    def _must(
        result: subprocess.CompletedProcess[str],
    ) -> subprocess.CompletedProcess[str]:
        """Fail the test with Git's diagnostics when *result* failed."""
        assert result.returncode == 0, f"{result.args} failed: {result.stderr.strip()}"
        return result


DEFAULT_EXTENSIONS = tuple(
    typ.cast(
        "list[str]",
        yaml.safe_load(
            (
                REPO_ROOT
                / "ansible/ansible_collections/df12/workstation/roles/weave/defaults/main.yml"
            ).read_text(encoding="utf-8")
        )["weave_global_merge_extensions"],
    )
)
LEGACY_EXTENSIONS = ("ts", "tsx", "py", "rs", "json", "md")
OPERATOR_BEFORE = "# Operator-owned before\n*.txt text eol=lf\n"
OPERATOR_AFTER = "# Operator-owned after\n*.bin binary\n*.txt merge=weave-custom\n"
LEGACY_BEGIN = "# BEGIN ANSIBLE MANAGED BLOCK - weave merge driver\n"
LEGACY_END = "# END ANSIBLE MANAGED BLOCK - weave merge driver\n"


def seed_owner(root: Path) -> OwnerHome:
    """Return a scratch owner home whose Git configuration is empty."""
    owner = OwnerHome(root)
    owner.home.mkdir(parents=True)
    return owner


def legacy_lines(extensions: tuple[str, ...]) -> str:
    """Return the historical activation lines for *extensions*."""
    return "".join(f"*.{extension} merge=weave\n" for extension in extensions)


def commit(owner: OwnerHome, repository: Path, content: str) -> None:
    """Commit *content* as ``lib.rs`` on the current branch."""
    (repository / "lib.rs").write_text(f"{content}\n", encoding="utf-8")
    owner.git("add", "--all", cwd=repository)
    committed = owner.git("commit", "--quiet", "-m", content, cwd=repository)
    assert committed.returncode == 0, committed.stderr


def checkout(owner: OwnerHome, repository: Path, *arguments: str) -> None:
    """Switch branches in *repository*, failing the test if Git refuses."""
    switched = owner.git("checkout", "--quiet", *arguments, cwd=repository)
    assert switched.returncode == 0, switched.stderr


def link_target(owner: OwnerHome) -> Path:
    """Return where a dotfile manager would keep the real attributes file."""
    return owner.home / "dotfiles/git/attributes"


def read_text(path: Path) -> str:
    """Return a text file's content."""
    return path.read_text(encoding="utf-8")


def legacy_attributes() -> str:
    """Return a global attributes file holding legacy activation and operator lines.

    The activation appears three times: once inside intact Ansible markers and
    twice without them, as an interrupted conversion can leave it. Every
    obsolete duplicate must be removed, not just the first one found.
    """
    return (
        OPERATOR_BEFORE
        + LEGACY_BEGIN
        + legacy_lines(LEGACY_EXTENSIONS)
        + LEGACY_END
        + legacy_lines(LEGACY_EXTENSIONS)
        + legacy_lines(LEGACY_EXTENSIONS)
        + OPERATOR_AFTER
    )


def migrated_attributes() -> str:
    """Return what a converge leaves of ``legacy_attributes``."""
    surviving = tuple(e for e in LEGACY_EXTENSIONS if e in DEFAULT_EXTENSIONS)
    return (
        OPERATOR_BEFORE
        + legacy_lines(surviving)
        + legacy_lines(surviving)
        + OPERATOR_AFTER
        + managed_block(DEFAULT_EXTENSIONS)
    )


def managed_block(extensions: tuple[str, ...]) -> str:
    """Return the managed block the role writes for *extensions*.

    Parameters
    ----------
    extensions : tuple[str, ...]
        Enrolled extensions in role order.

    Returns
    -------
    str
        The marker-delimited block, newline-terminated.

    Examples
    --------
    >>> print(managed_block(("rs",)), end="")
    # BEGIN ANSIBLE MANAGED BLOCK - weave user-wide enrolment
    *.rs merge=weave
    # END ANSIBLE MANAGED BLOCK - weave user-wide enrolment
    """
    lines = [MANAGED_BEGIN, *(f"*.{extension} merge=weave" for extension in extensions)]
    return "\n".join([*lines, MANAGED_END]) + "\n"


def remove_managed_block(content: str) -> str:
    """Return *content* without the managed block, as an operator's edit would."""
    lines = content.splitlines(keepends=True)
    begin = next(
        i for i, line in enumerate(lines) if line.rstrip("\n") == MANAGED_BEGIN
    )
    end = next(i for i, line in enumerate(lines) if line.rstrip("\n") == MANAGED_END)
    return "".join(lines[:begin] + lines[end + 1 :])
