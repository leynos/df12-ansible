"""Exercise the forwarding guard script against a recording ``nft``."""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import time
import typing as typ
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:
    import types

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/files/forward_guard.py"
)
# Records each call with the forwarding value the kernel would have had then.
FAKE_NFT = """#!/bin/sh
echo "$1 forwarding=$(cat {root}/ip_forward)" >> {root}/calls
# A hung nft replaces the shell, so that killing it closes the pipes.
[ -e "{root}/hang-$1" ] && exec sleep 30
[ -e {root}/hang-all ] && exec sleep 30
case "$1" in
  -f)
    [ -e {root}/bad-rules ] && {{ echo "syntax error" >&2; exit 1; }}
    touch {root}/table ;;
  list)
    [ -e {root}/table ] || exit 1
    [ -e {root}/accepting ] && {{ echo "hook forward policy accept;"; exit 0; }}
    [ -e {root}/drops-elsewhere ] && {{
      echo "type filter hook forward priority filter; policy accept;"
      echo "type filter hook input priority filter; policy drop;"; exit 0; }}
    echo "type filter hook forward priority filter; policy drop;" ;;
  *) rm -f {root}/table ;;
esac
"""


def _load_script() -> types.ModuleType:
    """Import the role file as a module."""
    spec = importlib.util.spec_from_file_location("forward_guard", SCRIPT)
    assert spec is not None, "the script must be importable"
    assert spec.loader is not None, "the script must have a loader"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


forward_guard = _load_script()


@dataclasses.dataclass(frozen=True, slots=True)
class Guest:
    """A fake forwarding control and ``nft``."""

    root: Path

    def run(self, action: str, *extra: str, guarded: bool = True) -> int:
        """Run the script and return its exit status."""
        rules = ["--rules", str(self.root / "guard.nft")] if guarded else []
        return forward_guard.main([
            action,
            "--nft",
            str(self.root / "nft"),
            "--control",
            str(self.root / "ip_forward"),
            "--interval",
            "0",
            "--timeout",
            "0.5",
            *rules,
            *extra,
        ])

    @property
    def forwarding(self) -> str:
        """Current forwarding value."""
        return (self.root / "ip_forward").read_text(encoding="ascii").strip()

    @property
    def calls(self) -> list[str]:
        """Calls made to ``nft``."""
        return (self.root / "calls").read_text(encoding="utf-8").splitlines()


@pytest.fixture
def guest(tmp_path: Path) -> Guest:
    """Start with forwarding off and no guard."""
    (tmp_path / "ip_forward").write_text("0\n", encoding="ascii")
    (tmp_path / "calls").touch()
    nft = tmp_path / "nft"
    nft.write_text(FAKE_NFT.format(root=tmp_path), encoding="utf-8")
    nft.chmod(0o755)
    return Guest(tmp_path)


def test_the_guard_is_verified_before_forwarding_comes_on(guest: Guest) -> None:
    """Load, read back, and only then write the value."""
    assert guest.run("on") == 0, "enabling must succeed"

    assert guest.calls == [
        "list forwarding=0",
        "-f forwarding=0",
        "list forwarding=0",
    ], guest.calls
    assert guest.forwarding == "1", "forwarding must be on"


@pytest.mark.parametrize("fault", ["bad-rules", "accepting", "drops-elsewhere"])
@pytest.mark.parametrize("before", ["0", "1"])
def test_an_unverified_guard_leaves_forwarding_off(
    guest: Guest, fault: str, before: str
) -> None:
    """A guard that does not load, or does not drop, never permits forwarding."""
    (guest.root / fault).touch()
    (guest.root / "ip_forward").write_text(before, encoding="ascii")

    assert guest.run("on") == 1, "the action must fail"
    assert guest.forwarding == "0", "forwarding must be off"


@pytest.mark.parametrize("fault", [None, "bad-rules"])
def test_an_absent_guard_is_never_loaded_with_forwarding_on(
    guest: Guest, fault: str | None
) -> None:
    """Forwarding found on is turned off before the guard is loaded."""
    if fault:
        (guest.root / fault).touch()
    (guest.root / "ip_forward").write_text("1\n", encoding="ascii")

    guest.run("on")

    loads = [call for call in guest.calls if call.startswith("-f")]
    assert loads == ["-f forwarding=0"], guest.calls
    assert guest.forwarding == ("0" if fault else "1"), "the end state is wrong"


def test_a_flushed_guard_is_reloaded_with_forwarding_off(guest: Guest) -> None:
    """Forwarding goes off before the repair and returns after verification."""
    guest.run("on")
    (guest.root / "table").unlink()
    (guest.root / "calls").write_text("", encoding="utf-8")

    assert guest.run("watch", "--checks", "1") == 0, "the repair must succeed"

    assert guest.calls == [
        "list forwarding=1",
        "list forwarding=0",
        "-f forwarding=0",
        "list forwarding=0",
    ], guest.calls
    assert guest.forwarding == "1", "forwarding must be restored"


def test_a_guard_that_cannot_come_back_leaves_forwarding_off(guest: Guest) -> None:
    """The watcher fails closed."""
    guest.run("on")
    (guest.root / "table").unlink()
    (guest.root / "bad-rules").touch()

    assert guest.run("watch", "--checks", "1") == 1, "the watcher must fail"
    assert guest.forwarding == "0", "forwarding must be off"


@pytest.mark.parametrize("hung", ["-f", "list"])
def test_a_hung_nft_turns_forwarding_off(guest: Guest, hung: str) -> None:
    """A check that never answers is a guard that is not there."""
    guest.run("on")
    (guest.root / "table").unlink()
    (guest.root / f"hang-{hung}").touch()
    started = time.monotonic()

    assert guest.run("watch", "--checks", "1") == 1, "the watcher must fail"
    # The fake hangs for 30 seconds, so only the time limit ends it sooner.
    assert time.monotonic() - started < 15, "the hung call must be cut off"
    assert guest.forwarding == "0", "forwarding must be off"


@pytest.mark.parametrize("action", ["on", "off"])
def test_a_hung_nft_fails_an_action_with_forwarding_off(
    guest: Guest, action: str
) -> None:
    """Neither enabling nor disabling waits for ever, or leaves forwarding on."""
    guest.run("on")
    (guest.root / "hang-all").touch()
    started = time.monotonic()

    assert guest.run(action) == 1, "the action must fail"
    assert time.monotonic() - started < 15, "the hung call must be cut off"
    assert guest.forwarding == "0", "forwarding must be off"


def test_forwarding_is_off_before_the_guard_is_removed(guest: Guest) -> None:
    """Disabling runs in the reverse order."""
    guest.run("on")
    (guest.root / "calls").write_text("", encoding="utf-8")

    assert guest.run("off") == 0, "disabling must succeed"

    assert len(guest.calls) == 1, guest.calls
    assert guest.calls[0].endswith(
        "delete table inet df12_forward_guard forwarding=0"
    ), guest.calls
    assert not (guest.root / "table").exists(), "the guard must be gone"


def test_a_declined_guard_touches_no_ruleset(guest: Guest) -> None:
    """A host with its own policy gets forwarding and nothing else."""
    assert guest.run("on", guarded=False) == 0, "enabling must succeed"
    assert guest.forwarding == "1", "forwarding must be on"
    assert guest.run("off", guarded=False) == 0, "disabling must succeed"
    assert (guest.forwarding, guest.calls) == ("0", []), guest.calls
