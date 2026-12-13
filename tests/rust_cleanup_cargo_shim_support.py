"""Run the rendered Cargo lease shim against stand-in launcher and proxy.

The shim is a POSIX shell script that the ``rust_cleanup`` role renders over
rustup's ``cargo`` proxy. Its behaviour is decided by what the launcher says,
so the tests render the real template, point it at scripted stand-ins inside a
temporary home, and read back what each stand-in was asked to do.

The stand-in launcher mirrors the real launcher's two entry points: with
``--print-units`` it answers whether the command shape is supported, and
otherwise it runs the command after ``--``. Every stand-in appends one line to
a shared log, which is the evidence the tests assert on.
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

_LAUNCHER_SCRIPT = """#!/bin/sh
printf 'launcher %s\\n' "$*" >>"$FAKE_LOG"
if [ "$1" = --print-units ]; then
    if [ -n "${FAKE_REFUSAL:-}" ]; then
        printf 'rust-cleanup-lease: %s\\n' "$FAKE_REFUSAL" >&2
        exit 2
    fi
    exit "${FAKE_PRINT_STATUS:-0}"
fi
shift
if [ -n "${FAKE_RUN_STATUS:-}" ]; then
    exit "$FAKE_RUN_STATUS"
fi
exec "$@"
"""

_PROXY_SCRIPT = """#!/bin/sh
printf 'proxy %s\\n' "$*" >>"$FAKE_LOG"
exit "${FAKE_PROXY_STATUS:-0}"
"""

_RUSTUP_SCRIPT = """#!/bin/sh
printf 'rustup %s toolchain=%s\\n' "$*" "${RUSTUP_TOOLCHAIN:-}" >>"$FAKE_LOG"
printf '%s\\n' "$FAKE_TOOLCHAIN_CARGO"
"""

_TOOLCHAIN_CARGO_SCRIPT = """#!/bin/sh
printf 'toolchain-cargo %s toolchain=%s\\n' "$*" "${RUSTUP_TOOLCHAIN:-}" >>"$FAKE_LOG"
"""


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
        """Unleased-cargo journal the shim writes by default."""
        return self.home / ".local/state/rust-cleanup/unleased-cargo.log"

    def calls(self) -> list[str]:
        """Return the stand-in log lines in order.

        Returns
        -------
        list[str]
            One entry per stand-in call, oldest first.
        """
        if not self.log.exists():
            return []
        return self.log.read_text(encoding="utf-8").splitlines()

    def run(
        self, *arguments: str, environment: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run the shim with ``arguments`` and a minimal environment.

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

    Returns
    -------
    list[str]
        The kinds, one per journalled unleased run.
    """
    if not host.journal.exists():
        return []
    kinds: list[str] = []
    for line in host.journal.read_text(encoding="utf-8").splitlines():
        fields = dict(item.split("=", 1) for item in line.split(" ") if "=" in item)
        kinds.append(fields["kind"])
    return kinds
