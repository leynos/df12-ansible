#!/usr/bin/python3
"""Keep IPv4 forwarding on only while a drop-all forward guard is loaded.

The one place that turns forwarding on. ``on`` loads the nftables guard, checks
that the kernel's ruleset holds it and only then sets ``ip_forward``. ``watch``
turns forwarding off as soon as the guard goes, for instance after a ruleset
flush, and puts both back in the same order. ``off`` turns forwarding off before
it removes the guard. IPv6 forwarding is never touched.
"""

from __future__ import annotations

import argparse
import dataclasses
import subprocess  # ruff: ignore[suspicious-subprocess-import]  # runs nft only
import sys
import time
from pathlib import Path

TABLE = ("inet", "df12_forward_guard")


class GuardError(RuntimeError):
    """The guard or the forwarding value is not in the state required."""


@dataclasses.dataclass(frozen=True, slots=True)
class Guard:
    """The guard table and the forwarding control that depends on it.

    Parameters
    ----------
    nft
        Path of the ``nft`` program.
    rules
        File that declares the guard table, or none when the operator has
        declined the guard.
    control
        The ``ip_forward`` control of the current network namespace.
    timeout
        Seconds one ``nft`` call may take before it counts as failed.
    """

    nft: str
    rules: Path | None
    control: Path
    timeout: float = 5.0

    def _nft(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run nft without raising, so that callers can fail closed.

        Returns
        -------
        subprocess.CompletedProcess
            The finished command, or a failed one if it did not finish in time:
            a hung ``nft`` must never leave forwarding on and unchecked.
        """
        command = [self.nft, *arguments]
        try:
            return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - nft argv, no shell.
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            message = f"nft did not answer within {self.timeout} seconds"
            return subprocess.CompletedProcess(command, 124, "", message)

    def is_loaded(self) -> bool:
        """Say whether the kernel's ruleset holds a dropping forward chain.

        Returns
        -------
        bool
            True when the guard was declined, or is listed with its forward
            hook and drop policy.
        """
        if self.rules is None:
            return True
        listed = self._nft("list", "table", *TABLE)
        # Hook and policy belong to one chain only when they share its line.
        return listed.returncode == 0 and any(
            "hook forward" in line and "policy drop" in line
            for line in listed.stdout.splitlines()
        )

    def forwarding(self) -> str:
        """Read the forwarding value.

        Returns
        -------
        str
            ``0`` or ``1``.
        """
        return self.control.read_text(encoding="ascii").strip()

    def set_forwarding(self, value: str) -> None:
        """Write the forwarding value and confirm that the kernel took it.

        Raises
        ------
        GuardError
            If the value read back differs.
        """
        if self.forwarding() != value:
            self.control.write_text(f"{value}\n", encoding="ascii")
        if self.forwarding() != value:
            message = f"ip_forward could not be set to {value}"
            raise GuardError(message)

    def load(self) -> None:
        """Load the guard, leaving forwarding off if it cannot be verified.

        Raises
        ------
        GuardError
            If the guard does not load or cannot be verified.
        """
        if self.rules is not None:
            # Nothing may be forwarded while an absent guard is being loaded.
            if not self.is_loaded():
                self.set_forwarding("0")
            loaded = self._nft("-f", str(self.rules))
            if loaded.returncode != 0 or not self.is_loaded():
                self.set_forwarding("0")
                message = f"the forward guard did not load: {loaded.stderr.strip()}"
                raise GuardError(message)

    def enable(self) -> None:
        """Load and verify the guard, then turn forwarding on.

        Notes
        -----
        A guard that cannot be verified stops this before forwarding comes on.
        """
        self.load()
        self.set_forwarding("1")

    def restore(self) -> bool:
        """Repair a missing guard, with forwarding off while it is missing.

        Returns
        -------
        bool
            Whether a repair was needed.

        Notes
        -----
        A guard that cannot be put back fails here with forwarding off.
        """
        if self.is_loaded():
            return False
        was = self.forwarding()
        self.set_forwarding("0")
        self.load()
        self.set_forwarding(was)
        return True

    def disable(self) -> None:
        """Turn forwarding off, then remove the guard.

        Raises
        ------
        GuardError
            If forwarding stays on or the table cannot be removed.
        """
        self.set_forwarding("0")
        if self.rules is None:
            return
        # Adding first lets a flushed table be removed without an error.
        table = " ".join(TABLE)
        removed = self._nft(f"add table {table}; delete table {table}")
        if removed.returncode != 0:
            message = f"the forward guard was not removed: {removed.stderr.strip()}"
            raise GuardError(message)


def main(arguments: list[str] | None = None) -> int:
    """Run one action of the guard.

    Parameters
    ----------
    arguments
        Command-line arguments; the process's own when none.

    Returns
    -------
    int
        Zero on success.

    Examples
    --------
    The unit runs ``forward_guard.py on --rules /etc/df12-forward-guard.nft``.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("on", "watch", "off"))
    parser.add_argument("--nft", default="/usr/sbin/nft")
    parser.add_argument("--rules", type=Path)
    parser.add_argument(
        "--control", type=Path, default=Path("/proc/sys/net/ipv4/ip_forward")
    )
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--checks", type=int, help="stop watching after this many")
    options = parser.parse_args(arguments)
    guard = Guard(options.nft, options.rules, options.control, options.timeout)
    try:
        match options.action:
            case "on":
                guard.enable()
            case "off":
                guard.disable()
            case _:
                _watch(guard, options.interval, options.checks)
    except (GuardError, OSError) as error:
        sys.stderr.write(f"FAILED: {error}\n")
        return 1
    return 0


def _watch(guard: Guard, interval: float, checks: int | None) -> None:
    """Check the guard until stopped, or for a bounded number of checks."""
    done = 0
    while checks is None or done < checks:
        time.sleep(interval)
        if guard.restore():
            sys.stderr.write("the forward guard was missing and is loaded again\n")
        done += 1


if __name__ == "__main__":
    sys.exit(main())
