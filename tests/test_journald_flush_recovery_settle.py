"""Tests for waiting out journald's free-space cache before a flush.

journald caches the free space of the journal file system for 30 seconds, and a
flush vacuums archived persistent files down to the limit that cache implies.
A flush right after space was freed can therefore delete older persistent
entries although the disk has room. The script only flushes once it has seen
the room for longer than that: the first run to see it records a ``room``
stamp, and a later run at least 31 seconds on flushes if the room is still there.
"""

from __future__ import annotations

import typing as typ

import pytest
from journald_flush_recovery_support import FakeHost, load_script

if typ.TYPE_CHECKING:
    from pathlib import Path

SCRIPT = load_script()
POLICY = SCRIPT.Policy(max_runtime=512 * 1024 * 1024, oversize="refuse", backoff=3600.0)
SHED = SCRIPT.Policy(max_runtime=512 * 1024 * 1024, oversize="shed", backoff=3600.0)
NOTICE = 5
SETTLE = 31.0


@pytest.fixture
def host(tmp_path: Path) -> FakeHost:
    """Build a host in the memory-only state with room to flush.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.

    Returns
    -------
    FakeHost
        The host.
    """
    fake = FakeHost(root=tmp_path)
    fake.stick()
    return fake


def _run(host: FakeHost, policy: object = POLICY) -> int:
    """Run the script against *host*.

    Returns
    -------
    int
        The script's exit status.
    """
    return SCRIPT.run(host.environment(SCRIPT), policy)


class TestRoomMustHaveBeenThere:
    """A flush needs room that has lasted longer than journald's cache."""

    def test_the_first_sight_of_room_does_not_flush(self, host: FakeHost) -> None:
        """The first run records when room appeared and leaves journald alone.

        Parameters
        ----------
        host : FakeHost
            A host with room and no earlier run.
        """
        assert _run(host) == 0, "settling is not a failure"

        assert host.calls_to("journalctl", "--flush") == [], "no flush yet"
        assert (host.state / "room").exists(), "the time room appeared is recorded"
        notes = host.messages(NOTICE)
        assert len(notes) == 1, f"one note expected, got {notes}"
        assert "31" in notes[0], "the note says how long it waits"

    def test_a_run_inside_the_window_stays_quiet_and_does_not_flush(
        self, host: FakeHost
    ) -> None:
        """Ten seconds on is too soon, and says nothing more.

        Parameters
        ----------
        host : FakeHost
            A host with room.
        """
        _run(host)
        host.lines.clear()
        host.now += 10

        assert _run(host) == 0, "still settling"
        assert host.calls_to("journalctl", "--flush") == [], "still no flush"
        assert host.lines == [], "and no second line"

    def test_a_run_after_the_window_flushes_and_forgets_the_stamp(
        self, host: FakeHost
    ) -> None:
        """At 31 seconds the room has outlasted the cache and the flush runs.

        Parameters
        ----------
        host : FakeHost
            A host with room.
        """
        _run(host)
        host.now += SETTLE

        assert _run(host) == 0, "the flush works"
        assert host.calls_to("journalctl", "--flush"), "the flush ran"
        assert not (host.state / "room").exists(), "the stamp is forgotten"

    def test_a_run_just_inside_the_window_does_not_flush(self, host: FakeHost) -> None:
        """Thirty seconds is not longer than the cache lasts.

        Parameters
        ----------
        host : FakeHost
            A host with room.
        """
        _run(host)
        host.now += SETTLE - 0.5

        assert _run(host) == 0, "still settling"
        assert host.calls_to("journalctl", "--flush") == [], "no flush at 30.5 s"

    def test_losing_the_room_starts_the_wait_again(self, host: FakeHost) -> None:
        """A run that finds the room gone forgets when it appeared.

        Parameters
        ----------
        host : FakeHost
            A host whose room the test takes away and gives back.
        """
        _run(host)
        host.free = 1
        host.now += 60
        _run(host)
        assert not (host.state / "room").exists(), "no room, no stamp"

        host.free = 500 * 1024**3
        host.now += 60
        assert _run(host) == 0, "room is back"
        assert host.calls_to("journalctl", "--flush") == [], "so the wait starts over"

    def test_shedding_waits_too(self, host: FakeHost) -> None:
        """Deleting archived files is held back until the room has settled.

        Parameters
        ----------
        host : FakeHost
            A host with archived files above the limit.
        """
        host.stick(runtime_bytes=64 * 1024**2)
        for index in range(4):
            host.add_archived(f"system@0000-{index:016x}-0000.journal", 256 * 1024**2)

        assert _run(host, SHED) == 0, "settling"

        assert host.calls_to("journalctl", "--vacuum-size") == [], "nothing deleted yet"
        host.now += SETTLE
        assert _run(host, SHED) == 0, "after the window it sheds and flushes"
        assert host.calls_to("journalctl", "--vacuum-size"), "now it sheds"

    def test_a_refusal_is_not_delayed(self, host: FakeHost) -> None:
        """Refusing flushes nothing, so it need not wait for the cache.

        Parameters
        ----------
        host : FakeHost
            A host whose journal is above the limit.
        """
        host.stick(runtime_bytes=1024**3)

        assert _run(host) == 1, "refused at once"
