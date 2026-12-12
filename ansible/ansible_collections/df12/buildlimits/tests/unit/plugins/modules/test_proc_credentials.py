"""Tests for the shared process credential predicate."""

from __future__ import annotations

import os

import pytest
from ansible_collections.df12.buildlimits.plugins.filter import (
    process_credentials as credential_filter,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    proc_credentials,
)

GIDS = "Gid:\t1000\t1000\t1000\t1000\n"


@pytest.mark.parametrize(
    ("status", "gid", "expected"),
    [
        (GIDS + "Groups:\t990 1000\n", 990, True),
        (GIDS + "Groups:\t990 1000\n", 1000, True),
        (GIDS + "Groups:\t990 1000\n", 991, False),
        # The filesystem GID is what a file access check uses on Linux.
        ("Gid:\t1000\t1000\t1000\t990\n", 990, True),
        # The effective GID does not authorise a file access on its own; it can
        # differ from the filesystem GID after setfsgid.
        ("Gid:\t1000\t990\t1000\t1000\n", 990, False),
        # The real and saved-set identifiers are bookkeeping, not authority.
        ("Gid:\t990\t1000\t990\t1000\n", 990, False),
        # A malformed Gid line leaves only the supplementary set.
        ("Gid:\tbroken\nGroups:\t990\n", 990, True),
        ("Gid:\tbroken\nGroups:\t990\n", 1000, False),
        ("", 990, False),
        # A superscript is a digit to `isdigit()` but not to `int()`.
        ("Groups:\t\u00b2\n", 990, False),
    ],
)
def test_has_group_accepts_the_identifiers_that_authorise_access(
    status: str, gid: int, expected: bool
) -> None:
    """Effective, filesystem and supplementary identifiers all count."""
    assert proc_credentials.parse_status(status).has_group(gid) is expected, (
        status,
        gid,
    )


def test_a_malformed_gid_line_is_credential_absence() -> None:
    """An unparsable line is reported as absent credentials, not an error."""
    credentials = proc_credentials.parse_status("Gid:\t1\t2\tthree\t4\n")
    assert credentials.gids == (), "a short or invalid field list yields no gids"
    assert credentials.groups == (), "a malformed Gid line yields no groups"


def test_the_current_process_reads_its_real_credentials() -> None:
    """A witness from the live proc filesystem keeps the parser honest."""
    credentials = proc_credentials.parse_status(_own_status())
    assert len(credentials.gids) == 4, credentials
    assert credentials.gids[1] == os.getegid(), credentials
    assert credentials.has_group(os.getegid()), "the effective group must count"
    for gid in os.getgroups():
        assert credentials.has_group(gid), (gid, credentials)


def _own_status() -> str:
    """Read this process's status entry.

    Returns
    -------
    str
        The current process's ``/proc/self/status`` contents.
    """
    from pathlib import Path

    return Path("/proc/self/status").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("group", "expected"),
    [
        (990, True),
        ("990", True),
        (" 990 ", True),
        (991, False),
        (True, False),
        (None, False),
    ],
)
def test_the_filter_accepts_numbers_and_digit_text(
    group: object, expected: bool
) -> None:
    """YAML and getent supply group identifiers as either form."""
    status = GIDS + "Groups:\t990\n"
    assert credential_filter.process_has_group(status, group) is expected, group


def test_the_filter_is_registered_for_templates() -> None:
    """Ansible merges the filter table named by FilterModule.filters."""
    assert credential_filter.FilterModule().filters() == {
        "process_has_group": credential_filter.process_has_group
    }, "Ansible looks the filter up by this exact name"
