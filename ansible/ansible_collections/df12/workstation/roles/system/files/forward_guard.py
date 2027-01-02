#!/usr/bin/python3
"""Keep IPv4 forwarding on only while a drop-all forward guard is loaded.

The one place that turns forwarding on. ``on`` loads the nftables guard, checks
that the kernel's ruleset holds it and only then sets ``ip_forward``. ``watch``
looks one second after its last check ended; if the guard has gone or changed,
as after a ruleset flush or an added ``accept`` rule, it turns forwarding off
and puts both back in the same order. A change is thus seen after about one
second plus the time of the check. ``off`` turns forwarding off before it
removes the guard. ``check`` succeeds only if the guard is loaded exactly as
its rules say, and writes nothing. IPv6 forwarding is never touched.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import]  # runs nft only
import sys
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

FAMILY, NAME = "inet", "df12_forward_guard"
TABLE = (FAMILY, NAME)
# What the kernel lists for the guard's rules file, handles and packet counts
# aside. Keep it and the rules template in step: a difference reads as no guard.
EXPECTED: list[dict[str, object]] = [
    {"table": {"family": FAMILY, "name": NAME}},
    {
        "chain": {
            "family": FAMILY,
            "table": NAME,
            "name": "forward",
            "type": "filter",
            "hook": "forward",
            "prio": 0,
            "policy": "drop",
        }
    },
    {
        "rule": {
            "family": FAMILY,
            "table": NAME,
            "chain": "forward",
            "expr": [{"counter": None}],
        }
    },
]


class GuardError(RuntimeError):
    """The guard or the forwarding value is not in the state required."""


def _table_objects(listing: str) -> list[dict[str, object]]:
    """Pick the guard table's objects out of a JSON ruleset listing.

    Parameters
    ----------
    listing
        Output of ``nft -j list ruleset``.

    Returns
    -------
    list of dict
        Every object of the guard's table in the order listed, without handles
        and packet counts.
    """
    found: list[dict[str, object]] = []
    for entry in json.loads(listing)["nftables"]:
        ((kind, body),) = entry.items()
        owner = "name" if kind == "table" else "table"
        if body.get("family") != FAMILY or body.get(owner) != NAME:
            continue
        kept = {key: value for key, value in body.items() if key != "handle"}
        if "expr" in kept:
            kept["expr"] = [
                {"counter": None} if isinstance(e.get("counter"), dict) else e
                for e in kept["expr"]
            ]
        found.append({kind: kept})
    return found


@dataclasses.dataclass(frozen=True, slots=True)
class Ruleset:
    """The guard table in the kernel's ruleset, reached through ``nft``.

    One call that takes longer than ``timeout`` seconds counts as failed.
    """

    nft: str
    timeout: float = 5.0

    def _nft(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run nft without raising, so that callers can fail closed.

        Returns
        -------
        subprocess.CompletedProcess
            The finished command, or a failed one if it did not start or did not
            finish in time: a hung ``nft`` must never leave forwarding on and
            unchecked.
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
        except OSError as error:
            return subprocess.CompletedProcess(command, 127, "", str(error))

    def is_loaded(self) -> bool:
        """Say whether the kernel holds the guard table exactly as expected.

        Reads the ruleset and writes nothing.

        Returns
        -------
        bool
            True when the table holds the dropping forward chain and its
            counter and nothing else; false when it is absent or differs.

        Raises
        ------
        GuardError
            If ``nft`` fails, times out or prints something unreadable.
        """
        listed = self._nft("-j", "list", "ruleset", FAMILY)
        if listed.returncode != 0:
            message = f"nft could not list the ruleset: {listed.stderr.strip()}"
            raise GuardError(message)
        try:
            return _table_objects(listed.stdout) == EXPECTED
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            message = f"nft printed an unreadable ruleset: {error}"
            raise GuardError(message) from error

    def load(self, rules: Path) -> str:
        """Apply a rules file.

        Returns
        -------
        str
            What ``nft`` complained of, or nothing when it applied the file.
        """
        loaded = self._nft("-f", str(rules))
        if loaded.returncode == 0:
            return ""
        return loaded.stderr.strip() or f"nft exited with {loaded.returncode}"

    def remove(self) -> None:
        """Delete the guard table, present or not.

        Raises
        ------
        GuardError
            If the table cannot be removed.
        """
        # Adding first lets a flushed table be removed without an error.
        table = " ".join(TABLE)
        removed = self._nft(f"add table {table}; delete table {table}")
        if removed.returncode != 0:
            message = f"the forward guard was not removed: {removed.stderr.strip()}"
            raise GuardError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class ForwardingControl:
    """The ``ip_forward`` control of the current network namespace, at ``path``."""

    path: Path

    def read(self) -> str:
        """Read the forwarding value.

        Returns
        -------
        str
            ``0`` or ``1``.

        Notes
        -----
        A control that cannot be read raises ``OSError``.
        """
        return self.path.read_text(encoding="ascii").strip()

    def set(self, value: str) -> None:
        """Write the forwarding value and confirm that the kernel took it.

        Raises
        ------
        GuardError
            If the value read back differs.
        """
        if self.read() != value:
            self.path.write_text(f"{value}\n", encoding="ascii")
        if self.read() != value:
            message = f"ip_forward could not be set to {value}"
            raise GuardError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class Guard:
    """Keep forwarding and the guard table in the only safe order.

    ``rules`` declares the guard table, or is none when the operator has
    declined the guard.
    """

    ruleset: Ruleset
    forwarding: ForwardingControl
    rules: Path | None

    def _verify_or_disable_forwarding(self) -> bool:
        """Check the guard, turning forwarding off if the check itself fails.

        Returns
        -------
        bool
            What the query found.

        Raises
        ------
        GuardError
            If the query fails, once forwarding is off.
        """
        try:
            return self.ruleset.is_loaded()
        except GuardError:
            self.forwarding.set("0")
            raise

    def require_loaded(self) -> None:
        """Fail unless the kernel holds the guard exactly, writing nothing.

        Raises
        ------
        GuardError
            If the guard is absent or differs, or cannot be read.
        """
        if not self.ruleset.is_loaded():
            message = "the forward guard is not loaded as expected"
            raise GuardError(message)

    def load(self) -> None:
        """Load the guard, leaving forwarding off if it cannot be verified.

        Raises
        ------
        GuardError
            If the guard does not load or cannot be verified.
        """
        if self.rules is None:
            return
        problem = self.ruleset.load(self.rules)
        if problem or not self._verify_or_disable_forwarding():
            self.forwarding.set("0")
            reason = problem or "the kernel lists something else"
            message = f"the forward guard did not load: {reason}"
            raise GuardError(message)

    def enable(self) -> None:
        """Load and verify the guard, then turn forwarding on.

        Notes
        -----
        Forwarding is off while the guard loads, whatever set it before, and a
        guard that cannot be verified stops this before it comes on again.
        """
        if self.rules is not None:
            self.forwarding.set("0")
        self.load()
        self.forwarding.set("1")

    def restore(self) -> bool:
        """Repair a lost or altered guard, with forwarding off meanwhile.

        Returns
        -------
        bool
            Whether a repair was needed; never when the guard was declined.

        Notes
        -----
        A guard that cannot be checked or put back fails here with forwarding
        off.
        """
        if self.rules is None or self._verify_or_disable_forwarding():
            return False
        was = self.forwarding.read()
        self.forwarding.set("0")
        self.load()
        self.forwarding.set(was)
        return True

    def disable(self) -> None:
        """Turn forwarding off, then remove the guard."""
        self.forwarding.set("0")
        if self.rules is not None:
            self.ruleset.remove()


def main(
    arguments: list[str] | None = None,
    sleep: cabc.Callable[[float], None] = time.sleep,
) -> int:
    """Run one action of the guard.

    Parameters
    ----------
    arguments
        Command-line arguments; the process's own when none.
    sleep
        How the watcher waits between checks.

    Returns
    -------
    int
        Zero on success.

    Examples
    --------
    The unit runs ``forward_guard.py on --rules /etc/df12-forward-guard.nft``.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("on", "watch", "off", "check"))
    parser.add_argument("--nft", default="/usr/sbin/nft")
    parser.add_argument("--rules", type=Path)
    parser.add_argument(
        "--control", type=Path, default=Path("/proc/sys/net/ipv4/ip_forward")
    )
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--checks", type=int, help="stop watching after this many")
    options = parser.parse_args(arguments)
    guard = Guard(
        Ruleset(options.nft, options.timeout),
        ForwardingControl(options.control),
        options.rules,
    )
    try:
        match options.action:
            case "on":
                guard.enable()
            case "off":
                guard.disable()
            case "check":
                guard.require_loaded()
            case _:
                _watch(guard, options.interval, options.checks, sleep)
    except (GuardError, OSError) as error:
        sys.stderr.write(f"FAILED: {error}\n")
        return 1
    return 0


def _watch(
    guard: Guard,
    interval: float,
    checks: int | None,
    sleep: cabc.Callable[[float], None],
) -> None:
    """Check the guard until stopped, or for a bounded number of checks."""
    done = 0
    while checks is None or done < checks:
        sleep(interval)
        if guard.restore():
            sys.stderr.write("the forward guard was lost or altered; loaded again\n")
        done += 1


if __name__ == "__main__":
    sys.exit(main())
