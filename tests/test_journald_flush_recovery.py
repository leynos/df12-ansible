"""Tests for the journald flush recovery script's decisions.

journald falls back to ``/run`` when it cannot create a new system journal file,
removes its ``flushed`` flag, and never retries by itself. The script notices
that state and flushes once the persistent file system has room. These tests
cover what it concludes from what it observes; ``test_journald_flush_recovery_run``
covers what it does about it.
"""

from __future__ import annotations

import pytest
from journald_flush_recovery_support import GIB, MIB, load_script

SCRIPT = load_script()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", 0),
        ("512", 512),
        ("512K", 512 * 1024),
        ("32M", 32 * MIB),
        ("100G", 100 * GIB),
        ("2T", 2 * 1024 * GIB),
        (" 1G ", GIB),
        ("1.5G", GIB + 512 * MIB),
        ("0.5M", 512 * 1024),
        ("1G 512M", GIB + 512 * MIB),
        ("1G512M", GIB + 512 * MIB),
        ("2B", 2),
        ("1.G", GIB),
        ("\t1\r\nG\n", GIB),
    ],
)
def test_parse_size_reads_journald_sizes(text: str, expected: int) -> None:
    """Sizes use journald's binary suffixes and a bare number is bytes."""
    assert SCRIPT.parse_size(text) == expected, f"{text!r} parses to {expected}"


@pytest.mark.parametrize(
    "text",
    [
        *["", "  ", "G", "-1G", "ten", "1X", ".5G", "1G!", "1,5G", "1 G X"],
        # Python's str.strip() and \s take these for spaces; systemd does not.
        *["0\x0b", "0\x0c", "0\x1c", "0\x1f", "0\xa0", "1\x1fG", "\x1c1", "\x0b"],
        # str.isdigit(), \d and Decimal take these for digits; systemd does not.
        *["\u0661G", "1\u0661", "1.\u0661", "\uff11"],
    ],
)
def test_parse_size_rejects_anything_else(text: str) -> None:
    """A malformed size is an error, not zero."""
    with pytest.raises(ValueError, match="size"):
        SCRIPT.parse_size(text)


def test_a_size_setting_that_is_not_a_size_names_the_directive() -> None:
    """The error says which directive held the value, not just that one failed."""
    config = "[Journal]\nSystemMaxFileSize=huge\n"

    with pytest.raises(SCRIPT.SizeError, match="SystemMaxFileSize=huge"):
        SCRIPT.effective_settings(config, filesystem_bytes=GIB)


def test_fractional_settings_are_read_as_journald_reads_them() -> None:
    """A drop-in may use fractions and several terms, as systemd's parser allows."""
    config = "[Journal]\nSystemKeepFree=1.5G\nSystemMaxFileSize=1G 512M\n"

    settings = SCRIPT.effective_settings(config, filesystem_bytes=GIB)

    assert settings.keep_free == GIB + 512 * MIB, "fractions are accepted"
    assert settings.file_size == GIB + 512 * MIB, "terms are added"


@pytest.mark.parametrize(
    "assignment",
    [
        "SystemKeepFree=1G\x1f",
        "SystemKeepFree=\xa01G",
        # One line to systemd, two to str.splitlines().
        "SystemKeepFree=1G\x0cSystemMaxFileSize=2G",
        "SystemKeepFree=1G\u2028SystemMaxFileSize=2G",
    ],
)
def test_a_setting_keeps_the_characters_systemd_would(assignment: str) -> None:
    """Only systemd's line ends and whitespace are taken off a value."""
    with pytest.raises(SCRIPT.SizeError, match="SystemKeepFree"):
        SCRIPT.effective_settings(f"[Journal]\n{assignment}\n", filesystem_bytes=GIB)


@pytest.mark.parametrize("line_end", ["\n", "\r", "\0", "\r\n"])
def test_each_of_systemds_line_ends_separates_settings(line_end: str) -> None:
    """A newline, a carriage return and a NUL each end a line, alone or together."""
    lines = ["[Journal]", "SystemKeepFree=1G", "SystemMaxFileSize=2G", ""]

    settings = SCRIPT.effective_settings(line_end.join(lines), filesystem_bytes=GIB)

    assert settings.keep_free == GIB, "the first setting was misread"
    assert settings.file_size == 2 * GIB, "the second setting was misread"


def test_a_key_that_only_looks_indented_is_not_the_setting() -> None:
    """A key behind a no-break space is one that journald does not know."""
    config = "[Journal]\n\xa0SystemMaxFileSize=1G\n\tSystemKeepFree = 2G \r\n"

    settings = SCRIPT.effective_settings(config, filesystem_bytes=GIB)

    assert settings.keep_free == 2 * GIB, "systemd's own whitespace is taken off"
    assert settings.file_size == 128 * MIB, "the unknown key was applied"


def test_effective_settings_take_the_last_assignment() -> None:
    """A later drop-in overrides an earlier one, as journald reads them."""
    config = (
        "# /etc/systemd/journald.conf\n[Journal]\nStorage=auto\nSystemKeepFree=2G\n"
        "# /etc/systemd/journald.conf.d/60.conf\n[Journal]\n"
        "SystemKeepFree=100G\nSystemMaxFileSize=1G\n"
    )

    settings = SCRIPT.effective_settings(config, filesystem_bytes=1024 * GIB)

    assert settings.storage == "auto", "a setting left alone keeps its value"
    assert settings.keep_free == 100 * GIB, "the last SystemKeepFree wins"
    assert settings.file_size == GIB, "SystemMaxFileSize is read"


def test_unset_limits_use_journalds_own_defaults() -> None:
    """With nothing configured, the reserve is 15% of the file system, at most 4G."""
    small = SCRIPT.effective_settings("[Journal]\n", filesystem_bytes=10 * GIB)
    large = SCRIPT.effective_settings("[Journal]\n", filesystem_bytes=1024 * GIB)

    assert small.storage == "auto", "journald defaults to auto storage"
    assert small.keep_free == int(1.5 * GIB), "15% of a 10G file system"
    assert large.keep_free == 4 * GIB, "the default reserve is capped at 4G"
    assert large.file_size == 128 * MIB, "the default file size is capped at 128M"


def test_other_sections_and_comments_are_ignored() -> None:
    """Only ``[Journal]`` assignments count, and comments are not assignments."""
    config = "[Other]\nStorage=none\n[Journal]\n#Storage=volatile\n;Storage=none\n"

    assert SCRIPT.effective_settings(config, filesystem_bytes=GIB).storage == "auto", (
        "settings outside [Journal] and commented lines must not apply"
    )


def test_shedding_cannot_help_when_the_active_files_alone_are_over_the_limit() -> None:
    """Shedding deletes archived files only, so it must refuse rather than start."""
    shed = SCRIPT.Policy(max_runtime=512 * MIB, oversize="shed", backoff=3600.0)

    over = SCRIPT.decide(
        _observation(runtime_bytes=GIB, unsheddable_bytes=600 * MIB), shed
    )
    under = SCRIPT.decide(
        _observation(runtime_bytes=GIB, unsheddable_bytes=100 * MIB), shed
    )

    assert over.action.name == "REFUSE", "nothing archived can bring it under"
    assert under.action.name == "SHED", "archived files can bring it under"


def _observation(**changes: object) -> object:
    """Return a stuck, healthy-looking observation with *changes* applied."""
    values: dict[str, object] = {
        "storage": "persistent",
        "journal_dir_exists": True,
        "flushed": False,
        "runtime_bytes": 100 * MIB,
        "free": 500 * GIB,
        "keep_free": 100 * GIB,
        "file_size": GIB,
        "boot_flush": "active",
        "failure_age": None,
        "waiting_noted": False,
        "room_age": 60.0,
    }
    values.update(changes)
    return SCRIPT.Observation(**values)


POLICY = SCRIPT.Policy(max_runtime=512 * MIB, oversize="refuse", backoff=3600.0)


def _action(**changes: object) -> str:
    """Return the name of the action decided for the observation."""
    return SCRIPT.decide(_observation(**changes), POLICY).action.name


def test_a_stuck_host_with_room_is_flushed() -> None:
    """Persistent storage, no flag and room above the reserve is the case."""
    assert _action() == "FLUSH", "the memory-only state with room must flush"


@pytest.mark.parametrize(
    "changes",
    [
        {"storage": "volatile"},
        {"storage": "none"},
        {"storage": "auto", "journal_dir_exists": False},
        {"flushed": True},
        {"runtime_bytes": 0},
        {"boot_flush": "activating"},
        {"boot_flush": "inactive"},
    ],
    ids=[
        "volatile",
        "none",
        "auto-no-directory",
        "flag-set",
        "no-runtime",
        "booting",
        "flush-service-stopped",
    ],
)
def test_other_states_are_left_alone(changes: dict[str, object]) -> None:
    """A host that is not in the stuck state, or is still booting, is untouched."""
    assert _action(**changes) == "IDLE", f"{changes} must not cause a flush"


def test_auto_storage_with_a_journal_directory_counts_as_persistent() -> None:
    """Journald uses ``/var/log/journal`` in auto mode only when it exists."""
    assert _action(storage="auto", journal_dir_exists=True) == "FLUSH", (
        "auto with the directory present is persistent"
    )


def test_a_failed_boot_flush_does_not_block_recovery() -> None:
    """A boot flush that failed is the very case the timer exists to repair."""
    assert _action(boot_flush="failed") == "FLUSH", "a failed boot flush still recovers"


def test_a_flush_waits_for_room_that_has_lasted_longer_than_journalds_cache() -> None:
    """Room seen for under 31 seconds starts or continues the wait, not a flush."""
    assert _action(room_age=None) == "START_SETTLE", "first sight starts the wait"
    assert _action(room_age=30.9) == "SETTLING", "inside the window it waits"
    assert _action(room_age=31.0) == "FLUSH", "after the window it flushes"


def test_the_flush_needs_the_reserve_the_runtime_journal_and_a_file() -> None:
    """The threshold sits above the reserve by the data and one new file."""
    required = 100 * GIB + 100 * MIB + GIB
    decision = SCRIPT.decide(_observation(free=required), POLICY)
    below = SCRIPT.decide(_observation(free=required - 1), POLICY)

    assert decision.action.name == "FLUSH", "exactly enough room flushes"
    assert decision.required_free == required, "the threshold is reserve+data+file"
    assert below.action.name == "NOTE_WAIT", "one byte less waits and says so once"


def test_waiting_is_noted_once_and_then_quiet() -> None:
    """A person finds one line about the wait, not one every interval."""
    assert _action(free=GIB) == "NOTE_WAIT", "the first wait is noted"
    assert _action(free=GIB, waiting_noted=True) == "WAIT", "later waits are quiet"


def test_the_gap_between_stopping_and_resuming_is_the_data_and_a_file() -> None:
    """Journald stops below one file's room; flushing resumes much higher."""
    low = SCRIPT.decide(_observation(free=2 * GIB), POLICY).required_free
    assert low > 100 * GIB, "resuming needs the reserve, not just room for a file"


def test_a_recent_failure_backs_off() -> None:
    """After a failed flush the script waits out the back-off before retrying."""
    assert _action(failure_age=60.0) == "BACKOFF", "a minute after a failure waits"
    assert _action(failure_age=3601.0) == "FLUSH", "after the back-off it retries"


def test_an_oversize_runtime_journal_is_refused_by_default() -> None:
    """A flush longer than journald's watchdog gets journald killed."""
    decision = SCRIPT.decide(_observation(runtime_bytes=GIB), POLICY)

    assert decision.action.name == "REFUSE", "above the limit, refuse"


def test_an_oversize_journal_can_be_shed_down_to_the_limit() -> None:
    """With shedding allowed, the oldest archived files go and the rest flushes."""
    shed = SCRIPT.Policy(max_runtime=512 * MIB, oversize="shed", backoff=3600.0)

    decision = SCRIPT.decide(_observation(runtime_bytes=GIB), shed)

    assert decision.action.name == "SHED", "above the limit, shed then flush"
    assert decision.required_free == 100 * GIB + 512 * MIB + GIB, (
        "the room needed is for the journal as shed, not as found"
    )


def test_an_oversize_journal_waits_for_room_before_it_is_refused() -> None:
    """Refusing is only worth saying when the flush would otherwise happen."""
    assert _action(runtime_bytes=GIB, free=GIB) == "NOTE_WAIT", (
        "without room the script waits, whatever the size"
    )
