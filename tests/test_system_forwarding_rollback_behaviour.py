"""Switching forwarding off after a first install that stopped part-way.

The marker, the script and the rules are written before the unit, so a run can
leave any of them behind with no unit. The host is built by
``system_forwarding_host_fixtures``.
"""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from system_forwarding_host_fixtures import Host

ON = {"system_ipv4_forwarding": True}
OFF = {"system_ipv4_forwarding": False}
MARKER, SCRIPT, RULES = "libexec/restart-pending", "libexec/guard.py", "guard.nft"
UNIT = "units/df12-forward-guard.service"
# The task to stop after, and the files such a run leaves.
STOPS = {
    "marker": ("Record the restart the guard unit is owed", [MARKER]),
    "script": ("Install the forwarding guard script", [MARKER, SCRIPT]),
    "rules": ("Write the forwarding guard rules", [MARKER, SCRIPT, RULES]),
}


def _present(host: Host) -> list[str]:
    """Return the managed files present, relative to the tree."""
    return [
        name for name in (MARKER, SCRIPT, RULES, UNIT) if (host.root / name).exists()
    ]


def _stop_after(host: Host, task: str) -> None:
    """Install, but have the run fail right after the named task."""
    roles = host.root / "ansible_collections/dev_env_rocky_tests/role_harness/roles"
    stop = (
        "- name: Stop the run here\n"
        "  ansible.builtin.fail:\n"
        "    msg: stopped\n"
        # The files are also looked over in check mode, before this is decided.
        "  when: system_ipv4_forwarding_restart_due is defined\n\n"
    )
    originals: dict[Path, str] = {}
    for name in ("ipv4_forwarding_guard.yml", "ipv4_forwarding_guard_files.yml"):
        path = roles / "forward_fixture/tasks" / name
        text = path.read_text(encoding="utf-8")
        start = text.find(f"- name: {task}\n")
        if start < 0:
            continue
        following = text.find("\n- name: ", start + 1)
        cut = len(text) if following < 0 else following + 1
        originals[path] = text
        path.write_text(
            text[:cut].rstrip() + "\n\n" + stop + text[cut:], encoding="utf-8"
        )
    assert len(originals) == 1, f"one task file must hold {task!r}"
    host.converge(succeeds=False, **ON)
    for path, text in originals.items():
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("stop", list(STOPS))
def test_switching_off_removes_what_a_stopped_install_left(
    host: Host, stop: str
) -> None:
    """With no unit, nothing of ours ran, so only the files go."""
    task, left = STOPS[stop]
    _stop_after(host, task)
    assert _present(host) == left, "the run must stop where it was told to"
    # Somebody else's setting, which our unit never touched.
    (host.root / "ip_forward").write_text("1\n", encoding="ascii")

    calls = host.converge(**OFF)

    assert _present(host) == [], "every left-over file must go"
    assert host.forwarding == "1", "the forwarding value is not ours to change"
    assert calls == ["nft list forwarding=1"], calls
    assert host.converge(**OFF) == [], "nothing is left to do"


@pytest.mark.parametrize(
    "left",
    [[MARKER], [SCRIPT], [RULES], [MARKER, SCRIPT, RULES]],
    ids=["marker", "script", "rules", "all"],
)
def test_each_left_over_file_alone_marks_the_host_as_managed(
    host: Host, left: list[str]
) -> None:
    """Any one of the files is enough to have it removed."""
    for name in left:
        (host.root / name).parent.mkdir(parents=True, exist_ok=True)
        (host.root / name).write_text("left over\n", encoding="utf-8")

    dry = host.harness.check(host.variables(**OFF))

    assert dry.is_successful(), dry
    assert dry.changed_count > 0, "the removal must be predicted"
    assert _present(host) == left, "check mode removes nothing"
    host.converge(**OFF)
    assert _present(host) == [], "the left-over files must go"


def test_a_loaded_guard_without_its_unit_is_not_removed(host: Host) -> None:
    """Somebody removed the unit by hand: fail before changing anything."""
    host.converge(**ON)
    (host.root / UNIT).unlink()

    calls = host.converge(succeeds=False, **OFF)

    assert calls == ["nft list forwarding=1"], calls
    assert (host.forwarding, (host.root / "table").exists()) == ("1", True), calls
    assert _present(host) == [SCRIPT, RULES], "the guard's files must stay"
    # What the message tells the operator to do works.
    host.converge(**ON)
    host.converge(**OFF)
    assert (host.forwarding, (host.root / "table").exists()) == ("0", False), "off"


# Ways for the state of the guard table to be unknown.
UNKNOWN = {
    "nft-missing": lambda host: (host.root / "bin/nft").unlink(),
    "nft-fails": lambda host: (host.root / "nft-fails").touch(),
    "unreadable": lambda host: (host.root / "nft-garbled").touch(),
}


@pytest.mark.parametrize("fault", list(UNKNOWN))
def test_an_unknown_table_state_keeps_every_file(
    make_forwarding_host: cabc.Callable[..., Host], fault: str
) -> None:
    """Unknown is not absent: the run fails and changes nothing."""
    host = make_forwarding_host("system_ipv4_forwarding_left_in_place")
    _stop_after(host, STOPS["rules"][0])
    (host.root / "ip_forward").write_text("1\n", encoding="ascii")
    UNKNOWN[fault](host)

    host.converge(succeeds=False, **OFF)

    assert _present(host) == STOPS["rules"][1], "every file must stay"
    assert host.forwarding == "1", "forwarding is untouched"
    assert not host.harness.check(host.variables(**OFF)).is_successful(), (
        "a dry run must not predict a removal"
    )
    host.converge(system_ipv4_forwarding_apply=False, **OFF)
    assert _present(host) == STOPS["rules"][1], "the files must stay"
    report = str(host.harness.read_outcomes())
    assert "has not been checked" in report, report


def test_without_apply_the_left_over_files_are_reported_and_kept(
    make_forwarding_host: cabc.Callable[..., Host],
) -> None:
    """Nothing is read from the kernel and nothing changes."""
    host = make_forwarding_host("system_ipv4_forwarding_left_in_place")
    _stop_after(host, STOPS["rules"][0])

    calls = host.converge(system_ipv4_forwarding_apply=False, **OFF)

    assert calls == [], calls
    assert _present(host) == STOPS["rules"][1], "the files must stay"
    report = str(host.harness.read_outcomes())
    assert "system_ipv4_forwarding_apply true" in report, report
    dry = host.harness.check(host.variables(system_ipv4_forwarding_apply=False, **OFF))
    assert dry.is_successful(), dry
    assert dry.changed_count == 0, "a dry run predicts no change either"
    assert _present(host) == STOPS["rules"][1], "the files must stay"


def test_check_mode_predicts_the_removal_and_the_refusal(host: Host) -> None:
    """A dry run removes nothing, and fails where a real run would."""
    _stop_after(host, STOPS["rules"][0])

    result = host.harness.check(host.variables(**OFF))

    assert result.is_successful(), result
    assert result.changed_count > 0, "the removal must be predicted"
    assert _present(host) == STOPS["rules"][1], "check mode removes nothing"
    (host.root / "table").write_text("loaded", encoding="utf-8")
    assert not host.harness.check(host.variables(**OFF)).is_successful(), "refused"


def test_a_host_the_role_never_ran_on_is_only_looked_at(host: Host) -> None:
    """No file, so no kernel query and no change."""
    (host.root / "calls.log").write_text("", encoding="utf-8")

    result = host.harness.converge(host.variables(**OFF))

    assert result.is_successful(), result
    assert (result.changed_count, host.calls) == (0, []), result
