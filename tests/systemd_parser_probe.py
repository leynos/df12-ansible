"""Provide a scripted systemd parser boundary for in-process module tests.

The recorder answers ``systemd-analyze`` invocations from a table and reads the
probe unit each one names, so a test can assert what a module wrote without
starting the host parser. Every answer is test data: the recorder never reaches
a real process boundary, which is what keeps ordinary pytest free of host
systemd verification.
"""

from __future__ import annotations

import dataclasses as dc
import importlib.util
import stat
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

VERSION_257 = (0, "systemd 257 (257.4-1)\n", "")
C_LOCALE = {"LC_ALL": "C", "LANG": "C"}
BINARY = "/usr/bin/systemd-analyze"
PARSER_MODULE = (
    Path(__file__).resolve().parent.parent
    / (
        "ansible/ansible_collections/df12/workstation/roles/agent_tools"
        "/molecule/rocky10-codegraph-daemon/library"
    )
    / "codegraph_quota_parser_info.py"
)


def load_parser_module(
    name: str = "codegraph_quota_parser_info_under_test",
) -> types.ModuleType:
    """Load the scenario-owned parser observation module by path.

    Parameters
    ----------
    name
        The ``sys.modules`` key the loaded module registers under.

    Returns
    -------
    types.ModuleType
        A freshly executed copy of the fixture module, so one test's
        monkeypatching cannot leak into another.

    Raises
    ------
    RuntimeError
        Raised when the fixture module cannot be loaded from its path.
    """
    spec = importlib.util.spec_from_file_location(name, PARSER_MODULE)
    if spec is None:
        msg = f"cannot build an import spec for {PARSER_MODULE}"
        raise RuntimeError(msg)
    if spec.loader is None:
        msg = f"{PARSER_MODULE} has no import loader"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    # Registering the module is what lets its string annotations resolve: the
    # ``dataclass`` decorator looks its own module up in ``sys.modules``.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@dc.dataclass(frozen=True, slots=True)
class UnitEvidence:
    """What the parser was shown for one case, read at invocation time."""

    name: str
    content: str
    mode: int
    directory_mode: int
    argv: list[str]


class ProbeRecorder:
    """Answer parser invocations from a table and record the unit evidence."""

    def __init__(
        self,
        answers: cabc.Sequence[tuple[int, str, str]] = (),
        *,
        version: tuple[int, str, str] = VERSION_257,
        fail_on: int | None = None,
        error: OSError | None = None,
    ) -> None:
        """Queue one answer per probe, optionally failing one invocation."""
        self._answers = list(answers)
        self._version = version
        self._fail_on = fail_on
        self._error = error or OSError(2, "No such file or directory")
        self.calls: list[list[str]] = []
        self.options: list[dict[str, object]] = []
        self.evidence: list[UnitEvidence] = []

    def __call__(
        self, argv: cabc.Sequence[str], **options: object
    ) -> tuple[int, str, str]:
        """Answer one invocation, recording the argv and its options.

        Returns
        -------
        tuple[int, str, str]
            The scripted ``(returncode, stdout, stderr)`` for this invocation.
        """
        invoked = [str(word) for word in argv]
        self.calls.append(invoked)
        self.options.append(options)
        if invoked[1:] == ["--version"]:
            return self._version
        return self._answer(invoked)

    def _answer(self, invoked: list[str]) -> tuple[int, str, str]:
        """Read the probe unit the parser was shown, then answer it.

        Returns
        -------
        tuple[int, str, str]
            The next scripted answer, or a clean run once the table is spent.
        """
        index = len(self.evidence)
        unit = Path(invoked[-1])
        self.evidence.append(
            UnitEvidence(
                name=unit.name,
                content=unit.read_text(encoding="utf-8"),
                mode=stat.S_IMODE(unit.stat().st_mode),
                directory_mode=stat.S_IMODE(unit.parent.stat().st_mode),
                argv=invoked,
            )
        )
        if index == self._fail_on:
            raise self._error
        return self._answers[index] if index < len(self._answers) else (0, "", "")
