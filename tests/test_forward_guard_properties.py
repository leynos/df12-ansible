"""Hold forwarding to the guard over any sequence of steps and faults.

After each step of the guard (``on``, one pass of ``watch``, ``off``),
``ip_forward`` is ``1`` only while the ruleset holds the dropping table. A
change made from outside (a flush, an added rule, a sysctl run) is seen only at
the next step: that window is the documented exposure, so nothing is asserted
between the change and the step. ``nft`` is an in-process stand-in, so that a
hung call costs nothing.
"""

from __future__ import annotations

import contextlib
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from forward_guard_fakes import ALTERED, EMPTY, GOOD
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from test_forward_guard_script import forward_guard


class ForwardGuardMachine(RuleBasedStateMachine):
    """Drive the real guard against a ruleset that others may change."""

    def __init__(self) -> None:
        """Start with forwarding off, an empty ruleset and a working ``nft``."""
        super().__init__()
        # teardown removes it; a with block cannot span the rules.
        self.scratch = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        root = Path(self.scratch.name)
        self.control = root / "ip_forward"
        self.control.write_text("0\n", encoding="ascii")
        self.table: str | None = None
        self.hung = False
        self.broken: str | None = None
        self.window = False
        self.written: set[Path] = set()
        machine = self

        class FakedRuleset(forward_guard.Ruleset):
            """The real reader with ``nft`` answered by the machine."""

            def _nft(self, *arguments: str) -> subprocess.CompletedProcess[str]:
                """Let the machine answer."""
                return machine.answer(arguments)

        self.guard = forward_guard.Guard(
            FakedRuleset("nft"),
            forward_guard.ForwardingControl(self.control),
            root / "guard.nft",
        )
        real_write = Path.write_text

        def record(path: Path, data: str, encoding: str | None = None) -> int:
            """Note every file the guard writes."""
            machine.written.add(path)
            return real_write(path, data, encoding=encoding)

        self.recording = mock.patch.object(Path, "write_text", record)

    def teardown(self) -> None:
        """Remove the stand-in control."""
        self.scratch.cleanup()
        super().teardown()

    def answer(self, arguments: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
        """Answer one ``nft`` call from the modelled ruleset."""
        status, output = 0, ""
        if self.hung:
            status = 124
        elif arguments[0] == "-f":
            status = int(self.broken == "syntax")
            if not status:
                self.table = ALTERED[self.broken] if self.broken else GOOD
        elif arguments[0] == "-j":
            output = self.table or EMPTY
        else:
            self.table = None
        return subprocess.CompletedProcess(arguments, status, output, "")

    def _step(self, action: str) -> None:
        """Run one action of the guard, which may fail, and close the window."""
        with self.recording, contextlib.suppress(forward_guard.GuardError):
            getattr(self.guard, action)()
        self.window = False

    @rule()
    def on(self) -> None:
        """Start the unit."""
        self._step("enable")

    @rule()
    def watch(self) -> None:
        """Run one pass of the watcher."""
        self._step("restore")

    @rule()
    def off(self) -> None:
        """Stop the unit."""
        self._step("disable")

    @rule()
    def flush(self) -> None:
        """Another process flushes the ruleset."""
        self.table = None
        self.window = True

    @rule(change=st.sampled_from(sorted(ALTERED)))
    def alter(self, change: str) -> None:
        """Another process changes the table, as by adding an accept rule."""
        self.table = ALTERED[change]
        self.window = True

    @rule()
    def apply_sysctl(self) -> None:
        """Let a sysctl run turn forwarding on behind the guard's back."""
        self.control.write_text("1\n", encoding="ascii")
        self.window = True

    @rule(hung=st.booleans())
    def hang(self, *, hung: bool) -> None:
        """``nft`` stops or starts answering."""
        self.hung = hung

    @rule(broken=st.sampled_from([None, "syntax", "accept-rule", "dormant"]))
    def break_rules(self, broken: str | None) -> None:
        """Break or mend the rules file: it fails to load, or loads something else."""
        self.broken = broken

    @invariant()
    def forwarding_needs_the_guard(self) -> None:
        """Allow forwarding only behind the exact table."""
        if not self.window and self.control.read_text(encoding="ascii") == "1\n":
            assert self.table == GOOD, f"forwarding over {self.table!r}"

    @invariant()
    def only_ipv4_forwarding_is_written(self) -> None:
        """Write the one control given to the guard, never IPv6's."""
        assert self.written <= {self.control}, self.written


ForwardGuardMachine.TestCase.settings = settings(
    max_examples=200, stateful_step_count=20, deadline=None
)
TestForwardGuard = ForwardGuardMachine.TestCase
