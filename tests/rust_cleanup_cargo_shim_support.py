"""Run the rendered Cargo lease shim against stand-in launcher and proxy.

The shim is a POSIX shell script that the ``rust_cleanup`` role renders over
rustup's ``cargo`` proxy. Its behaviour is decided by what the launcher says,
so the tests render the real template, point it at scripted stand-ins inside a
temporary home, and read back what each stand-in was asked to do.

The stand-in launcher mirrors what the shim asks of the real one: ``--help``
names the options it has, and ``--unleased-on-refusal JOURNAL -- COMMAND`` runs
the command, first journalling a refusal when ``FAKE_REFUSAL`` asks for one.
Every stand-in appends one line to a shared log, which is the evidence the
tests assert on.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the rendered shim.
import typing as typ

from rust_cleanup_role_support import render_template

if typ.TYPE_CHECKING:
    from pathlib import Path

SHIM_MARKER = "# rust-cleanup-lease cargo shim: managed by Ansible, do not edit"

# Each stand-in logs its argument count and every argument in brackets, so a
# shim that joined its arguments into one would not match the expected line.
_LOG_CALL = """log_call() {
    printf '%s argc=%s' "$1" "$(($# - 1))" >>"$FAKE_LOG"
    shift
    for word in "$@"; do printf ' [%s]' "$word" >>"$FAKE_LOG"; done
    printf '%s\\n' "$LOG_SUFFIX" >>"$FAKE_LOG"
}
"""

_LAUNCHER_SCRIPT = (
    """#!/bin/sh
"""
    + _LOG_CALL
    + """LOG_SUFFIX= log_call launcher "$@"
if [ "$1" = --help ]; then
    if [ -n "${FAKE_HELP_STATUS:-}" ]; then
        printf '%s\\n' "${FAKE_HELP_OUTPUT:-broken launcher}" >&2
        exit "$FAKE_HELP_STATUS"
    fi
    printf 'usage: rust-cleanup-lease [-h] [--no-wait]\\n'
    if [ -z "${FAKE_OLD_LAUNCHER:-}" ]; then
        printf '       [--unleased-on-refusal JOURNAL]\\n'
    fi
    exit 0
fi
if [ "$1" != --unleased-on-refusal ] || [ "$3" != -- ]; then
    exit 2
fi
journal=$2
shift 3
if [ -n "${FAKE_REFUSAL:-}" ]; then
    mkdir -p -- "${journal%/*}"
    printf '2026-01-01T00:00:00Z kind=refused pid=%s class=unresolved detail=%s\\n' \\
        "$$" "$FAKE_REFUSAL" >>"$journal"
fi
if [ -n "${FAKE_RUN_STATUS:-}" ]; then
    exit "$FAKE_RUN_STATUS"
fi
exec "$@"
"""
)

_PROXY_SCRIPT = (
    """#!/bin/sh
"""
    + _LOG_CALL
    + """LOG_SUFFIX= log_call proxy "$@"
exit "${FAKE_PROXY_STATUS:-0}"
"""
)

_RUSTUP_SCRIPT = (
    """#!/bin/sh
"""
    + _LOG_CALL
    + """LOG_SUFFIX=" toolchain=${RUSTUP_TOOLCHAIN:-}" log_call rustup "$@"
printf '%s\\n' "$FAKE_TOOLCHAIN_CARGO"
"""
)

_TOOLCHAIN_CARGO_SCRIPT = (
    """#!/bin/sh
"""
    + _LOG_CALL
    + """LOG_SUFFIX=" toolchain=${RUSTUP_TOOLCHAIN:-}" log_call toolchain-cargo "$@"
"""
)


def log_lines(path: Path) -> list[str]:
    """Return the lines of a stand-in log or journal, split on newline only.

    ``str.splitlines`` would also split on U+2028, U+2029 and other separators
    that can sit inside a word, and universal-newline reading would turn a
    carriage return into a line break, so neither is used.

    Parameters
    ----------
    path : pathlib.Path
        The log to read.

    Returns
    -------
    list[str]
        One entry per newline-terminated line; empty when the file is missing.

    Examples
    --------
    >>> import pathlib
    >>> log_lines(pathlib.Path("no-such-log"))
    []
    """
    if not path.exists():
        return []
    text = path.read_bytes().decode("utf-8")
    return text.removesuffix("\n").split("\n") if text else []


def format_call(name: str, *arguments: str, suffix: str = "") -> str:
    """Return the log line a stand-in writes for one call.

    Parameters
    ----------
    name : str
        Stand-in name: ``launcher``, ``proxy``, ``rustup`` or ``toolchain-cargo``.
    *arguments : str
        The arguments the stand-in was given, each kept as its own element.
    suffix : str, optional
        Text the stand-in appends, such as `` toolchain=nightly``.

    Returns
    -------
    str
        The line, with the argument count and each argument in brackets.
    """
    words = "".join(f" [{word}]" for word in arguments)
    return f"{name} argc={len(arguments)}{words}{suffix}"


@dataclasses.dataclass(frozen=True, slots=True)
class ShimHost:
    """A temporary home holding the rendered shim and its stand-ins.

    Attributes
    ----------
    home : pathlib.Path
        Home directory the shim runs with.
    shim : pathlib.Path
        The rendered shim.
    launcher : pathlib.Path
        The stand-in lease launcher.
    proxy : pathlib.Path
        The stand-in rustup proxy.
    rustup : pathlib.Path
        The stand-in rustup binary.
    log : pathlib.Path
        Log every stand-in appends to.
    """

    home: Path
    shim: Path
    launcher: Path
    proxy: Path
    rustup: Path
    log: Path

    @property
    def journal(self) -> Path:
        """Unleased-cargo journal the shim writes by default.

        Returns
        -------
        pathlib.Path
            ``~/.local/state/rust-cleanup/unleased-cargo.log`` under the host's
            home.
        """
        return self.home / ".local/state/rust-cleanup/unleased-cargo.log"

    def leased_calls(self, *arguments: str) -> list[str]:
        """Return the stand-in calls a leased run of ``arguments`` makes.

        Parameters
        ----------
        *arguments : str
            The arguments the shim was given.

        Returns
        -------
        list[str]
            The launcher health check, the leased start and the proxy.
        """
        return [
            format_call("launcher", "--help"),
            format_call(
                "launcher",
                "--unleased-on-refusal",
                str(self.journal),
                "--",
                str(self.proxy),
                *arguments,
            ),
            format_call("proxy", *arguments),
        ]

    def calls(self) -> list[str]:
        """Return the stand-in log lines in order.

        Returns
        -------
        list[str]
            One entry per stand-in call, oldest first.
        """
        return log_lines(self.log)

    def run(
        self, *arguments: str, environment: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run the shim with ``arguments`` and a minimal environment.

        Parameters
        ----------
        *arguments : str
            Arguments passed to the shim, as Cargo would receive them.
        environment : dict[str, str] | None, optional
            Variables merged over the defaults (``PATH``, ``HOME``, the stand-in
            log and toolchain paths). A key here replaces the default, so a test
            can set ``XDG_STATE_HOME``, ``DF12_CARGO_LEASE_BYPASS`` or the
            ``FAKE_*`` switches that steer the stand-ins.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished process, with text output captured.
        """
        merged = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "FAKE_LOG": str(self.log),
            "FAKE_TOOLCHAIN_CARGO": str(self.home / "toolchain-cargo"),
            **(environment or {}),
        }
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
            [str(self.shim), *arguments],
            env=merged,
            capture_output=True,
            text=True,
            check=False,
            cwd=self.home,
        )


def _write_script(path: Path, text: str) -> None:
    """Write an executable stand-in script."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def build_host(
    home: Path,
    *,
    with_launcher: bool = True,
    with_proxy: bool = True,
    with_rustup: bool = False,
) -> ShimHost:
    """Render the shim and plant the requested stand-ins under ``home``.

    Parameters
    ----------
    home : pathlib.Path
        Directory used as the shim's home.
    with_launcher : bool, optional
        Plant the stand-in lease launcher; ``False`` leaves it missing.
    with_proxy : bool, optional
        Plant the stand-in rustup proxy; ``False`` leaves it missing.
    with_rustup : bool, optional
        Plant a stand-in rustup and toolchain Cargo for the proxy-less fallback.

    Returns
    -------
    ShimHost
        The host layout, ready to run.
    """
    host = ShimHost(
        home=home,
        shim=home / ".cargo/bin/cargo",
        launcher=home / ".local/bin/rust-cleanup-lease",
        proxy=home / ".local/libexec/rust-cleanup/rustup-proxy/cargo",
        rustup=home / ".cargo/bin/rustup",
        log=home / "calls.log",
    )
    rendered = render_template(
        "cargo-lease-shim.sh.j2",
        rust_cleanup_cargo_shim_marker=SHIM_MARKER,
        rust_cleanup_lease_launcher=str(host.launcher),
        rust_cleanup_cargo_proxy=str(host.proxy),
        rust_cleanup_rustup=str(host.rustup),
    )
    _write_script(host.shim, rendered)
    if with_launcher:
        _write_script(host.launcher, _LAUNCHER_SCRIPT)
    if with_proxy:
        _write_script(host.proxy, _PROXY_SCRIPT)
    if with_rustup:
        _write_script(host.rustup, _RUSTUP_SCRIPT)
        _write_script(home / "toolchain-cargo", _TOOLCHAIN_CARGO_SCRIPT)
    return host


def journal_kinds(host: ShimHost) -> list[str]:
    """Return the ``kind`` of every journal line, oldest first.

    Parameters
    ----------
    host : ShimHost
        The host whose journal is read.

    Returns
    -------
    list[str]
        The kinds, one per journalled unleased run.
    """
    # The shim writes ``kind`` before the free-text detail, so the first
    # ``kind=`` field is the shim's own, whatever the reason spells.
    return [
        next(
            field.removeprefix("kind=")
            for field in line.split(" ")
            if field.startswith("kind=")
        )
        for line in log_lines(host.journal)
    ]
