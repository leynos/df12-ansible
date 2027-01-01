"""A scripted systemd 257 user manager and control group for user_unit tests."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

UNIT = "example.service"
FILES = ("memory.high", "memory.max", "memory.swap.max")
PROPERTIES = ("MemoryHigh", "MemoryMax", "MemorySwapMax")


class FakeManager:
    """A systemd 257 user manager with one running unit.

    Its properties are already those of a reloaded drop-in, and only
    `set-property` writes the control group.
    """

    def __init__(self, tmp_path: Path, limits: tuple[str, str, str]) -> None:
        """Run the unit without kernel limits, with *limits* as properties."""
        self.limits = dict(zip(PROPERTIES, limits, strict=True))
        self.cgroups = tmp_path / "cgroup"
        self.group = self.cgroups / "app.slice" / UNIT
        self.group.mkdir(parents=True)
        (self.group / "memory.stat").write_text("anon 4096\nshmem 0\n")
        for name in FILES:
            (self.group / name).write_text("max\n")
        self.runtime = tmp_path / "run"
        self.control = self.runtime / f"systemd/user.control/{UNIT}.d"
        self.calls: list[list[str]] = []
        self.control_group = f"/app.slice/{UNIT}"
        self.failing = ""
        self.writes_kernel = True
        self.stale = "no"
        self.loaded_by_reload: dict[str, str] = {}
        self.drop_ins = ""

    def __call__(
        self, argv: list[str], *, environ_update: dict[str, str]
    ) -> tuple[int, str, str]:
        """Answer one `systemctl --user` call.

        Returns
        -------
        tuple[int, str, str]
            The return code, output and error text.

        Raises
        ------
        AssertionError
            If the call does not name this unit's manager.
        """
        if environ_update != {"XDG_RUNTIME_DIR": str(self.runtime)}:
            msg = f"the call does not name the manager: {environ_update}"
            raise AssertionError(msg)
        verb = argv[2]
        self.calls.append(argv[2:])
        if verb == "set-property":
            self._set(argv[5:])
        if verb == "daemon-reload":
            self.limits |= self.loaded_by_reload
        if verb in self.failing.split():
            return 1, "", f"scripted {verb} failure"
        lines = [f"ControlGroup={self.control_group}", "OOMPolicy=stop"]
        lines += [f"NeedDaemonReload={self.stale}", f"DropInPaths={self.drop_ins}"]
        lines += [f"{name}={value}" for name, value in self.limits.items()]
        return 0, "\n".join(lines) + "\n", ""

    def _set(self, assignments: list[str]) -> None:
        """Write the runtime drop-ins and, unless told not to, the kernel."""
        self.control.mkdir(parents=True, exist_ok=True)
        for assignment, file_name in zip(assignments, FILES, strict=True):
            name, value = assignment.split("=")
            (self.control / f"50-{name}.conf").write_text(assignment)
            if self.writes_kernel:
                # The kernel prints max from its page counter's ceiling up.
                ceiling = (2**63 - 1) // 4096
                unlimited = value == "infinity" or int(value) // 4096 >= ceiling
                held = "max" if unlimited else str(int(value) // 4096 * 4096)
                (self.group / file_name).write_text(held + "\n")

    def arguments(self, **extra: object) -> dict[str, object]:
        """Return the module's arguments.

        Returns
        -------
        dict[str, object]
            The unit, its directories and *extra*.
        """
        return {
            "name": UNIT,
            "runtime_dir": str(self.runtime),
            "cgroup_root": str(self.cgroups),
            **extra,
        }

    def kernel(self) -> list[str]:
        """Return the control group's limits.

        Returns
        -------
        list[str]
            The high, max and swap files' contents.
        """
        return [(self.group / name).read_text().strip() for name in FILES]

    def verbs(self) -> list[str]:
        """Return the `systemctl` verbs called, in order.

        Returns
        -------
        list[str]
            One verb per call.
        """
        return [call[0] for call in self.calls]
