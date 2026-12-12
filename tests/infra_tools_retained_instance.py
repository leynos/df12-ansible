"""Observe a Molecule-retained infrastructure fixture container out of band.

The retained-preparation experiment addresses a live container by name. This
module executes commands inside it and reads the fixture marker, both published
archives and their root members, and the installed executables' exact bytes and
version output. Every observation records the container id and a `/var/tmp`
sentinel, so a phase that silently recreated the container cannot be mistaken
for a rerun on the same one.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - reaches the operator's container runtime.

from infra_tools_retained_state import (
    ARCHIVES,
    EXEC_TIMEOUT_SECONDS,
    FIXTURE_ROOT,
    INSTALLED_ROOT,
    MARKER_PATH,
    SENTINEL_PATH,
    TOOL_NAMES,
    Archive,
    ArchiveState,
    Snapshot,
    ToolState,
)


class RetainedInstance:
    """A running Molecule container observed out of band.

    Parameters
    ----------
    runtime:
        Resolved container runtime binary.
    name:
        Container name the scenario retained.
    """

    def __init__(self, runtime: str, name: str) -> None:
        """Record the container runtime binary and the container name."""
        self.runtime = runtime
        self.name = name

    def run(self, *argv: str) -> subprocess.CompletedProcess[str]:
        """Execute *argv* inside the container and return the completed process.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished command, with captured text output.

        Raises
        ------
        AssertionError
            If the command does not finish inside the execution bound.
        """
        try:
            return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - runs an operator-selected container runtime, never a shell string.
                [self.runtime, "exec", self.name, *argv],
                check=False,
                capture_output=True,
                text=True,
                timeout=EXEC_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            message = (
                f"{' '.join(argv)} did not complete within "
                f"{EXEC_TIMEOUT_SECONDS} seconds in {self.name}"
            )
            raise AssertionError(message) from exc

    @staticmethod
    def _require_success(
        result: subprocess.CompletedProcess[str], message: str
    ) -> None:
        """Raise *message* when *result* failed.

        Raises
        ------
        AssertionError
            When the command did not succeed.
        """
        if result.returncode != 0:
            raise AssertionError(message)

    def _host(self, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        """Run *arguments* through the container runtime on the host.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished runtime command, with captured text output.
        """
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - runs an operator-selected container runtime, never a shell string.
            [self.runtime, *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=EXEC_TIMEOUT_SECONDS,
        )

    def _run_checked(self, argv: tuple[str, ...], description: str) -> str:
        """Run *argv* and return its standard output.

        Returns
        -------
        str
            The command's standard output.

        Raises
        ------
        AssertionError
            When the command failed; *description* names the operation.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        result = self.run(*argv)
        self._require_success(result, f"{description}: {result.stderr.strip()}")
        return result.stdout

    def read_text(self, path: str) -> str:
        """Return the text of *path* inside the container.

        Returns
        -------
        str
            The file's text.
        """
        return self._run_checked(("cat", path), f"cannot read {path}")

    def remove(self, path: str) -> None:
        """Remove *path* inside the container."""
        self.run("rm", "-f", path)

    def exists(self, path: str) -> bool:
        """Report whether *path* exists inside the container.

        Returns
        -------
        bool
            Whether the path exists.
        """
        return self.run("test", "-e", path).returncode == 0

    def sha256(self, path: str) -> str:
        """Return the hex SHA-256 digest of *path* inside the container.

        Returns
        -------
        str
            Hexadecimal digest of the file's bytes.
        """
        digests = self._run_checked(("sha256sum", path), f"cannot hash {path}")
        return digests.partition(" ")[0]

    def write_text(self, path: str, content: str) -> None:
        """Replace *path* inside the container with *content*.

        Raises
        ------
        AssertionError
            If the file cannot be written.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        # The content and destination travel as positional arguments, so a
        # path or value containing shell metacharacters is never parsed.
        self._run_checked(
            ("sh", "-c", 'printf %s "$1" > "$2"', "sh", content, path),
            f"cannot write {path}",
        )

    def container_id(self) -> str:
        """Return the container's immutable runtime id.

        Returns
        -------
        str
            The runtime's own identifier for this container.

        Raises
        ------
        AssertionError
            If the container is not running.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        result = self._host(["container", "inspect", "--format", "{{.Id}}", self.name])
        self._require_success(
            result,
            f"{self.name} is not a running {self.runtime} container: "
            f"{result.stderr.strip() or result.stdout.strip()}",
        )
        return result.stdout.strip()

    def confirm_running(self) -> None:
        """Fail unless the configured container is running.

        Raises
        ------
        AssertionError
            If the container is absent or stopped.
        """
        result = self._host([
            "container",
            "inspect",
            "--format",
            "{{.State.Running}}",
            self.name,
        ])
        if result.returncode != 0 or result.stdout.strip() != "true":
            message = (
                f"{self.name} is not a running {self.runtime} container: "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
            raise AssertionError(message)

    def file_identity(self, path: str) -> str:
        """Return *path*'s inode, size and modification time.

        Returns
        -------
        str
            The ``stat -c '%i %s %Y'`` rendering of the file's identity.

        Raises
        ------
        AssertionError
            If the file cannot be stat-ed.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        rendered = self._run_checked(
            ("stat", "-c", "%i %s %Y", path), f"cannot stat {path}"
        )
        return rendered.strip()

    def sentinel_state(self) -> str:
        """Return the sentinel's inode, size, mtime and digest.

        Returns
        -------
        str
            Two lines describing the sentinel and its digest.

        Raises
        ------
        AssertionError
            If the sentinel has disappeared.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        return self._run_checked(
            (
                "sh",
                "-c",
                f"stat -c '%i %s %Y' {SENTINEL_PATH} && sha256sum {SENTINEL_PATH}",
            ),
            f"the retained instance lost its {SENTINEL_PATH} sentinel",
        )

    def create_sentinel(self) -> None:
        """Write the sentinel that proves the container was not recreated."""
        self.write_text(SENTINEL_PATH, "retained\n")

    def member_text(self, archive: Archive) -> str:
        """Return the archive's root member as text.

        Returns
        -------
        str
            The member's contents.

        Raises
        ------
        AssertionError
            If the member cannot be read from the archive.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        return self._run_checked(
            archive.reader, f"cannot read {archive.member} from {archive.path}"
        )

    def member_sha256(self, archive: Archive) -> str:
        """Return the archive root member's SHA-256 digest.

        Returns
        -------
        str
            Hexadecimal digest of the member's bytes.

        Raises
        ------
        AssertionError
            If the member cannot be hashed.
        """  # ruff: ignore[docstring-extraneous-exception] - the failure contract is delegated to _require_success.
        command = f"{' '.join(archive.reader)} | sha256sum"
        result = self.run("/bin/bash", "-o", "pipefail", "-c", command)
        self._require_success(
            result,
            f"cannot hash {archive.member} in {archive.path}: {result.stderr.strip()}",
        )
        return result.stdout.split()[0]

    def tool_state(self, name: str) -> ToolState:
        """Return the installed executable's existence, output and digest.

        Returns
        -------
        ToolState
            The executable's observed state.
        """
        path = f"{INSTALLED_ROOT}/{name}"
        if not self.exists(path):
            return ToolState(exists=False, output="", sha256="")
        probe = self.run(path, "--version")
        return ToolState(
            exists=True,
            output=probe.stdout.strip(),
            sha256=self.sha256(path),
        )

    def archive_states(self, root: str) -> dict[str, ArchiveState]:
        """Return each declared archive's digest and identity under *root*.

        Parameters
        ----------
        root:
            Fixture root holding the published archives. It may contain
            spaces, because every path travels as an argument.

        Returns
        -------
        dict[str, ArchiveState]
            Digest and inode/size/mtime rendering keyed by archive name.
        """
        return {
            archive.name: ArchiveState(
                sha256=self.sha256(f"{root}/{archive.name}"),
                identity=self.file_identity(f"{root}/{archive.name}"),
            )
            for archive in ARCHIVES
        }

    def observe(self) -> Snapshot:
        """Return a full observation of the fixture's observable state.

        Returns
        -------
        Snapshot
            One consistent reading of the container's fixture state.
        """
        states = self.archive_states(FIXTURE_ROOT)
        return Snapshot(
            container_id=self.container_id(),
            sentinel=self.sentinel_state(),
            marker=self.read_text(MARKER_PATH).strip(),
            archives={name: state.sha256 for name, state in states.items()},
            archive_identity={name: state.identity for name, state in states.items()},
            members={archive.name: self.member_text(archive) for archive in ARCHIVES},
            member_sha256={
                archive.name: self.member_sha256(archive) for archive in ARCHIVES
            },
            tools={name: self.tool_state(name) for name in TOOL_NAMES},
        )
