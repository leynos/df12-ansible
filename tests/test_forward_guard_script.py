"""Exercise the forwarding guard script against a recording ``nft``."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
import time
import typing as typ
from pathlib import Path

import pytest
from forward_guard_fakes import ALTERED, BESIDE_OTHERS, EMPTY, FAKE_NFT, GOOD

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

# A time limit short enough to cut off a hung nft soon.
SHORT = ("--timeout", "2")
NAME_LINE = "inet df12_forward_guard {\n"
REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/files/forward_guard.py"
)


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

    def run(
        self,
        action: str,
        *extra: str,
        guarded: bool = True,
        sleep: cabc.Callable[[float], None] = time.sleep,
    ) -> int:
        """Run the script and return its exit status."""
        rules = ["--rules", str(self.root / "guard.nft")] if guarded else []
        arguments = [
            action,
            "--nft",
            str(self.root / "nft"),
            "--control",
            str(self.root / "ip_forward"),
            "--interval",
            "0",
            # Generous: only the hung-call tests shorten it.
            "--timeout",
            "10",
            *rules,
            *extra,
        ]
        return forward_guard.main(arguments, sleep=sleep)

    def guard(self, *, guarded: bool = True) -> typ.Any:  # ruff: ignore[any-type] - file-loaded class
        """Return the guard object behind the script."""
        rules = self.root / "guard.nft" if guarded else None
        return forward_guard.Guard(
            forward_guard.Ruleset(str(self.root / "nft"), 2),
            forward_guard.ForwardingControl(self.root / "ip_forward"),
            rules,
        )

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
    (tmp_path / "loads").write_text(GOOD, encoding="utf-8")
    (tmp_path / "empty").write_text(EMPTY, encoding="utf-8")
    nft = tmp_path / "nft"
    nft.write_text(FAKE_NFT.format(root=tmp_path), encoding="utf-8")
    nft.chmod(0o755)
    return Guest(tmp_path)


def test_the_guard_is_verified_before_forwarding_comes_on(guest: Guest) -> None:
    """Load, read back, and only then write the value."""
    assert guest.run("on") == 0, "enabling must succeed"

    assert guest.calls == ["-f forwarding=0", "list forwarding=0"], guest.calls
    assert guest.forwarding == "1", "forwarding must be on"


@pytest.mark.parametrize("fault", ["bad-rules", "fail-list", *ALTERED])
@pytest.mark.parametrize("before", ["0", "1"])
def test_an_unverified_guard_leaves_forwarding_off(
    guest: Guest, fault: str, before: str
) -> None:
    """A guard that does not load, or does not drop, never permits forwarding."""
    if fault in ALTERED:
        (guest.root / "loads").write_text(ALTERED[fault], encoding="utf-8")
    else:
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

    assert guest.run("watch", "--checks", "1", *SHORT) == 1, "the watcher must fail"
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

    assert guest.run(action, *SHORT) == 1, "the action must fail"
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


def test_enabling_turns_forwarding_off_before_it_loads(guest: Guest) -> None:
    """Even a guard already in place is reloaded with forwarding off."""
    guest.run("on")
    (guest.root / "calls").write_text("", encoding="utf-8")

    assert guest.run("on") == 0, "enabling again must succeed"

    assert guest.calls[0] == "-f forwarding=0", guest.calls
    assert guest.forwarding == "1", "forwarding must be on"


@pytest.mark.parametrize("fault", ALTERED)
def test_an_altered_guard_is_reloaded_with_forwarding_off(
    guest: Guest, fault: str
) -> None:
    """Anything listed beyond, or short of, the rules file is not the guard."""
    guest.run("on")
    (guest.root / "table").write_text(ALTERED[fault], encoding="utf-8")
    (guest.root / "calls").write_text("", encoding="utf-8")
    # Output that is not JSON is a failed query: off, and nothing reloaded.
    failed = fault == "not-json"

    assert guest.run("watch", "--checks", "1") == int(failed), guest.calls

    loads = [call for call in guest.calls if call.startswith("-f")]
    assert loads == ([] if failed else ["-f forwarding=0"]), guest.calls
    assert guest.forwarding == ("0" if failed else "1"), "the end state is wrong"


def test_the_watch_keeps_checking_and_repairing(guest: Guest) -> None:
    """Each pass sleeps for the interval and then repairs a lost guard."""
    guest.run("on")
    (guest.root / "calls").write_text("", encoding="utf-8")
    slept: list[float] = []

    def flush(seconds: float) -> None:
        """Lose the guard while the watcher sleeps."""
        slept.append(seconds)
        (guest.root / "table").unlink(missing_ok=True)

    assert guest.run("watch", "--checks", "3", sleep=flush) == 0, guest.calls

    assert slept == [0.0, 0.0, 0.0], slept
    assert len([c for c in guest.calls if c.startswith("-f")]) == 3, guest.calls
    assert guest.forwarding == "1", "forwarding must be restored"


@pytest.mark.parametrize("fault", ["fail-list", "hang-list", "missing-nft"])
def test_a_failed_query_is_an_error_and_writes_nothing(
    guest: Guest, fault: str
) -> None:
    """A ruleset that cannot be read is not reported as an absent guard."""
    guest.run("on")
    if fault == "missing-nft":
        (guest.root / "nft").unlink()
    else:
        (guest.root / fault).touch()

    with pytest.raises(forward_guard.GuardError):
        guest.guard().ruleset.is_loaded()

    assert guest.forwarding == "1", "a query writes nothing"
    assert guest.run("watch", "--checks", "1") == 1, "the watcher must fail"
    assert guest.forwarding == "0", "and leave forwarding off"


def test_the_query_reports_the_kernel_even_when_declined(guest: Guest) -> None:
    """Declining the guard is the commands' business, not the query's."""
    assert guest.guard(guarded=False).ruleset.is_loaded() is False, "no table is listed"
    assert guest.guard(guarded=False).restore() is False, "nothing to repair"
    guest.run("on")
    assert guest.guard().ruleset.is_loaded() is True, "the loaded table is reported"
    declined = guest.guard(guarded=False).ruleset.is_loaded()
    assert declined is True, "a loaded table is reported to a declined guard too"


def test_other_tables_on_the_host_do_not_count_against_the_guard(
    guest: Guest,
) -> None:
    """Only the guard's own table is compared."""
    (guest.root / "loads").write_text(BESIDE_OTHERS, encoding="utf-8")

    assert guest.run("on") == 0, "enabling must succeed"
    assert guest.run("check") == 0, "and the guard is verified"
    assert guest.forwarding == "1", "forwarding must be on"


@pytest.mark.parametrize("listed", ["good", *ALTERED])
def test_the_check_action_judges_the_whole_table_and_writes_nothing(
    guest: Guest, listed: str
) -> None:
    """The role's verification uses the same comparison as the watcher."""
    (guest.root / "table").write_text(ALTERED.get(listed, GOOD), encoding="utf-8")
    (guest.root / "ip_forward").write_text("1\n", encoding="ascii")

    assert guest.run("check") == int(listed != "good"), "the verdict is wrong"

    assert guest.forwarding == "1", "a check writes nothing"
    assert guest.calls == ["list forwarding=1"], guest.calls


def test_the_rules_file_declares_what_the_script_expects() -> None:
    """A change to the template must change the expected listing with it."""
    template = SCRIPT.parents[1] / "templates/df12-forward-guard.nft.j2"
    body = template.read_text(encoding="utf-8").split("table " + NAME_LINE)[-1]
    statements = [
        line.strip()
        for line in body.splitlines()
        if line.strip() not in {"", "}"} and not line.strip().startswith("#")
    ]

    table, chain, rule = forward_guard.EXPECTED
    declared = chain["chain"]
    priority = {0: "filter"}[declared["prio"]]
    hook = f"type {declared['type']} hook {declared['hook']} priority {priority};"
    expressions = [next(iter(entry)) for entry in rule["rule"]["expr"]]
    expected = [f"chain {declared['name']} {{", f"{hook} policy {declared['policy']};"]
    assert statements[:2] == expected, statements
    assert statements[2:] == expressions, statements
    assert table["table"]["name"] == forward_guard.NAME, table
    assert json.loads(GOOD)["nftables"][1:], "the listing holds the table"
    assert forward_guard._table_objects(GOOD) == forward_guard.EXPECTED, (
        "the captured listing is the expected one"
    )
