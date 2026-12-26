"""Property tests for the Cargo lease role's replace and restore transitions.

Whatever sits at the Cargo entry, and whatever order the operator switches
leasing on, off and into a dry run, the role may replace only rustup's own proxy
or its own shim, may restore only its own shim, and must leave anything else
byte for byte as it was. The expected outcome comes from a four-state model
written here, not from the task file: the entry is the proxy, the shim,
something foreign, or missing. Rustup's own relinking and the sweep's repair
are transitions too, and the model says when the repair is armed.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import tempfile
import typing as typ
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st
from rust_cleanup_cargo_shim_support import SHIM_MARKER
from rust_cleanup_lease_cargo_support import (
    Home,
    build_home,
    is_shim,
    write_executable,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_PROPERTY_SETTINGS = settings(max_examples=8, deadline=None, database=None)
_KINDS = (
    "proxy-link",
    "proxy-hard-link",
    "managed-shim",
    "foreign-file",
    "foreign-link",
    "missing",
)
_STATE_OF_KIND = {
    "proxy-link": "proxy",
    "proxy-hard-link": "proxy",
    "managed-shim": "shim",
    "foreign-file": "foreign",
    "foreign-link": "foreign",
    "missing": "missing",
}
_REPLACEABLE = {"proxy", "shim"}
_OPERATIONS = ("enable", "disable", "check", "toolchain", "self-update", "repair")


def _install_kind(home: Home, kind: str) -> None:
    """Put an entry of ``kind`` at the Cargo path.

    Parameters
    ----------
    home : Home
        The temporary home, with Cargo linked to rustup.
    kind : str
        One of ``_KINDS``.
    """
    home.cargo.unlink()
    other = home.root / "opt/other/tool"
    match kind:
        case "proxy-link":
            home.cargo.symlink_to("rustup")
        case "proxy-hard-link":
            os.link(home.rustup, home.cargo)
        case "managed-shim":
            write_executable(home.cargo, f"#!/bin/sh\n{SHIM_MARKER}\nexit 0\n")
        case "foreign-file":
            shutil.copy(home.rustup, home.cargo)
            home.cargo.write_text(
                "#!/bin/sh\necho operator wrapper\n", encoding="utf-8"
            )
        case "foreign-link":
            write_executable(other)
            home.cargo.symlink_to(other)
        case _:
            pass


def _observe(home: Home) -> str:
    """Classify the Cargo entry from the files, not from the role's facts.

    Parameters
    ----------
    home : Home
        The temporary home.

    Returns
    -------
    str
        ``missing``, ``shim``, ``proxy`` (the same file as rustup) or
        ``foreign``.
    """
    if not os.path.lexists(home.cargo):
        return "missing"
    if is_shim(home.cargo):
        return "shim"
    if home.cargo.exists() and home.cargo.samefile(home.rustup):
        return "proxy"
    return "foreign"


def _snapshot(path: Path) -> tuple[bool, str]:
    """Return whether ``path`` is a link and what it names or holds."""
    if path.is_symlink():
        return True, str(path.readlink())
    return False, path.read_text(encoding="utf-8") if path.exists() else ""


@dataclasses.dataclass(frozen=True, slots=True)
class _Model:
    """What the model expects of the host.

    Attributes
    ----------
    entry : str
        ``proxy``, ``shim``, ``foreign`` or ``missing``.
    armed : bool
        Whether the role has installed the repair and not since removed it.
    mode : str or None
        Rustup's stored automatic self-update mode.
    """

    entry: str
    armed: bool = False
    mode: str | None = None


def _relinked(model: _Model, operation: str) -> _Model:
    """Apply what rustup or the repair does to the entry.

    Returns
    -------
    _Model
        The state afterwards.
    """
    if operation == "repair":
        repairs = model.armed and model.entry == "proxy"
        return dataclasses.replace(model, entry="shim") if repairs else model
    relinks = operation == "self-update" or model.mode in {None, "enable"}
    return dataclasses.replace(model, entry="proxy") if relinks else model


def _step(model: _Model, operation: str) -> tuple[_Model, bool]:
    """Apply one operation to the model.

    Parameters
    ----------
    model : _Model
        The state before the operation.
    operation : str
        ``enable``, ``disable`` or ``check`` (a dry run with leasing on) for the
        role; ``toolchain`` or ``self-update`` for rustup; ``repair`` for the
        sweep's service.

    Returns
    -------
    tuple[_Model, bool]
        The next state and whether a role run succeeds.
    """
    accepted = model.entry in _REPLACEABLE
    match operation:
        case "disable":
            restored = "enable" if model.armed else model.mode
            entry = "proxy" if model.entry == "shim" else model.entry
            return _Model(entry, mode=restored), True
        case "enable":
            enabled = _Model("shim", armed=True, mode="disable")
            return (enabled if accepted else model), accepted
        case "check":
            return model, accepted
        case _:
            return _relinked(model, operation), True


def _run(home: Home, operation: str) -> bool:
    """Perform ``operation`` and say whether a role run succeeded."""
    match operation:
        case "toolchain" | "self-update":
            # Rustup runs from its own directory, so a foreign or missing
            # entry is replaced by its proxy, as rustup's relinking does.
            words = ("toolchain", "install", "stable")
            home.run_rustup(
                *(words if operation == "toolchain" else ("self", "update"))
            )
            return True
        case "repair":
            home.run_repair()
            return True
        case _:
            variables = home.variables(rust_cleanup_lease_cargo=operation != "disable")
            if operation == "check":
                return home.harness.check(variables).is_successful()
            return home.harness.converge(variables).is_successful()


def _with_home(body: cabc.Callable[[Home], None]) -> None:
    """Run ``body`` against a fresh home in a throwaway directory."""
    with tempfile.TemporaryDirectory() as directory:
        body(build_home(Path(directory)))


@given(
    kind=st.sampled_from(_KINDS),
    operations=st.lists(st.sampled_from(_OPERATIONS), min_size=1, max_size=5),
)
@example(kind="proxy-link", operations=["enable", "toolchain", "self-update", "repair"])
@example(kind="proxy-link", operations=["enable", "disable", "self-update", "repair"])
@_PROPERTY_SETTINGS
def test_only_the_proxy_and_the_shim_are_ever_replaced_or_restored(
    kind: str, operations: list[str]
) -> None:
    """Follow the model over any order of role runs, rustup commands and repairs.

    Parameters
    ----------
    kind : str
        Generated starting entry.
    operations : list[str]
        Generated sequence of operations.
    """

    def check(home: Home) -> None:
        """Assert the model's verdict and the files after every operation."""
        _install_kind(home, kind)
        rustup_before = home.rustup.read_text(encoding="utf-8")
        foreign_before = _snapshot(home.cargo)
        model = _Model(_STATE_OF_KIND[kind])
        for operation in operations:
            model, succeeds = _step(model, operation)
            context = (kind, operations, operation)
            assert _run(home, operation) == succeeds, context
            assert _observe(home) == model.entry, context
            assert home.self_update_mode() == model.mode, context
            assert home.rustup.read_text(encoding="utf-8") == rustup_before, (
                "rustup itself is never rewritten"
            )
            if model.entry == "foreign":
                assert _snapshot(home.cargo) == foreign_before, (
                    "a foreign entry must be left exactly as it was"
                )

    _with_home(check)
