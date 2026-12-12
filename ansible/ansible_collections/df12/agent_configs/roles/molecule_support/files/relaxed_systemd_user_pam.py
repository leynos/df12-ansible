#!/usr/bin/env python3
"""Write a fixture-only ``systemd-user`` PAM profile without the shadow helper.

The systemd user manager's PAM profile begins with an ``account`` phase that
only asks whether the account's password has expired. On Rocky that phase
includes ``system-auth``, whose ``pam_unix.so`` account module forks the
setuid ``unix_chkpwd`` helper to read the shadow entry. In a container whose
runtime cannot execute that helper, ``pam_systemd`` never receives an
authenticated account, the manager exits ``224/PAM`` ("Authentication service
cannot retrieve authentication info"), and no session or ``XDG_RUNTIME_DIR``
exists for the fixture.

This writer keeps every other line of the vendor profile, including the whole
``session`` stack, and removes every ``account`` line, writing a single
``account sufficient pam_permit.so`` in their place. Session registration,
``pam_loginuid``, ``pam_keyinit`` and ``pam_systemd`` therefore behave exactly
as on a real host, while the one query a disposable fixture does not need is
skipped.

Run with ``--remove`` when no account line exists, so a future base image that
drops the account phase leaves no stale override behind. Writing never follows
a link: it refuses a path that is a directory or a symlink, and it exits
non-zero when the profile cannot be read. ``--remove`` deletes a link rather
than its target.
"""

from __future__ import annotations

import argparse
import pathlib
import stat
import sys

VENDOR_PROFILE = pathlib.Path("/usr/lib/pam.d/systemd-user")
OVERRIDE_PROFILE = pathlib.Path("/etc/pam.d/systemd-user")
ACCOUNT_PREFIX = "account"
REPLACEMENT = "account sufficient pam_permit.so"
HEADER = (
    "# Fixture-only override written by the molecule_support role.\n"
    "# Keeps the vendor session stack; replaces the password-expiry account\n"
    "# check, which needs the setuid unix_chkpwd helper this container\n"
    "# runtime cannot execute. Never apply this on a real host.\n"
)


class ProfileError(Exception):
    """Report a profile the writer refuses to replace."""


def _read_vendor_profile() -> str:
    """Return the vendor profile text.

    Returns
    -------
    str
        The vendor profile text.

    Raises
    ------
    ProfileError
        If the vendor profile cannot be read as text.
    """
    try:
        return VENDOR_PROFILE.read_text(encoding="utf-8")
    except OSError as error:
        msg = f"cannot read {VENDOR_PROFILE}: {error}"
        raise ProfileError(msg) from error


def _is_account_line(line: str) -> bool:
    """Return whether *line* configures the ``account`` phase, optional or not.

    Returns
    -------
    bool
        True when the line's type token is ``account`` or ``-account``.
    """
    fields = line.split(maxsplit=1)
    return bool(fields) and fields[0].removeprefix("-") == ACCOUNT_PREFIX


def build_profile(vendor_text: str) -> str | None:
    r"""Return the fixture profile, or ``None`` when no account phase exists.

    Parameters
    ----------
    vendor_text
        The vendor ``systemd-user`` profile.

    Returns
    -------
    str | None
        The replacement profile, or ``None`` when *vendor_text* has no
        ``account`` line to replace.

    Examples
    --------
    >>> build_profile("account required pam_unix.so\n"
    ...               "session required pam_loginuid.so\n").splitlines()[-2:]
    ['account sufficient pam_permit.so', 'session required pam_loginuid.so']
    >>> build_profile("session required pam_loginuid.so\n") is None
    True
    >>> build_profile("-account required pam_unix.so\n").splitlines()[-1:]
    ['account sufficient pam_permit.so']

    A leading ``-`` marks a module whose absence is tolerated, not a
    different phase, so such a line is removed like any other account line.
    """
    lines = vendor_text.splitlines()
    kept = [line for line in lines if not _is_account_line(line)]
    if len(kept) == len(lines):
        return None
    return "\n".join([HEADER.rstrip("\n"), REPLACEMENT, *kept]) + "\n"


def _remove_override() -> None:
    """Remove the override, tolerating one that is already absent.

    A link is deleted by name, so its target is left alone: removal restores
    the default profile rather than editing whatever the link pointed at.

    Raises
    ------
    ProfileError
        If the overlay path exists but is not a regular file or a link.
    """
    if OVERRIDE_PROFILE.is_symlink() or OVERRIDE_PROFILE.is_file():
        OVERRIDE_PROFILE.unlink()
    elif OVERRIDE_PROFILE.exists():
        msg = f"refusing to remove {OVERRIDE_PROFILE}: it is not a regular file"
        raise ProfileError(msg)


def _is_replaceable(path: pathlib.Path) -> bool:
    """Return whether *path* is absent or a regular file in its own right.

    Returns
    -------
    bool
        ``True`` when writing to *path* would create or truncate a regular
        file, ``False`` when it exists as anything else.

    Notes
    -----
    ``Path.is_file`` dereferences, so a symlink to a regular file passes it and
    a later ``write_text`` would write through the link -- onto whatever it
    names, which is not a path this fixture owns. ``lstat`` describes the entry
    itself, so a symlink, directory or device is refused rather than followed.
    """
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return True
    return stat.S_ISREG(mode)


def _write_override(profile: str) -> None:
    """Replace the override with *profile* at the vendor file's mode.

    Raises
    ------
    ProfileError
        If the override path is neither absent nor a regular file.
    """
    if not _is_replaceable(OVERRIDE_PROFILE):
        msg = f"refusing to replace {OVERRIDE_PROFILE}: it is not a regular file"
        raise ProfileError(msg)
    OVERRIDE_PROFILE.parent.mkdir(parents=True, exist_ok=True)
    OVERRIDE_PROFILE.write_text(profile, encoding="utf-8")
    mode = VENDOR_PROFILE.stat().st_mode & 0o777
    OVERRIDE_PROFILE.chmod(mode)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Return the parsed command line.

    Returns
    -------
    argparse.Namespace
        The parsed ``--remove`` and ``--check`` flags.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--remove",
        action="store_true",
        help="remove the override instead of writing it",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report whether the override is needed, writing nothing",
    )
    return parser.parse_args(argv)


def _apply(args: argparse.Namespace) -> int:
    """Apply the requested action and report the outcome.

    Returns
    -------
    int
        ``0`` on success.
    """
    if args.remove:
        _remove_override()
        return 0
    profile = build_profile(_read_vendor_profile())
    if args.check:
        print("needed" if profile else "not-needed")
    elif profile is None:
        _remove_override()
    else:
        _write_override(profile)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Write, check or remove the fixture ``systemd-user`` profile.

    Returns
    -------
    int
        ``0`` on success, ``1`` when the profile is refused.
    """
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return _apply(args)
    except ProfileError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
