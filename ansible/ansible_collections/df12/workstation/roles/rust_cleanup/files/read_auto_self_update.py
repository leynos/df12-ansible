"""Print the automatic self-update mode in rustup's ``settings.toml``.

Run on the managed host with its own ``python3`` and only the standard library,
as ``read_auto_self_update.py SETTINGS``. The file is parsed as TOML, as rustup
parses it, and nothing is written.

Exit status:

0
    The mode, ``enable``, ``disable`` or ``check-only``, is on standard output.
    Rustup stores no key until the mode is set, so a file without one, or no
    file at all, is ``enable``.
1
    No mode can be taken: the file cannot be read, is not TOML or holds another
    mode, or this Python is older than 3.11. One line on standard error says
    which; nothing is on standard output.
"""

import sys

MODES = ("enable", "disable", "check-only")


def main(path: str) -> None:
    """Print the mode stored at ``path``, or exit with the reason.

    Parameters
    ----------
    path : str
        Rustup's ``settings.toml``; it need not exist.

    Raises
    ------
    SystemExit
        No mode can be taken. Its argument is the line for standard error.
    """
    try:
        import tomllib
    except ImportError:
        sys.exit(
            "rust_cleanup_lease_cargo needs python3 3.11 or newer on the host"
            " to read rustup's settings; this python3 is " + sys.version.split()[0]
        )

    try:
        with open(path, "rb") as settings:
            mode = tomllib.load(settings).get("auto_self_update", "enable")
    except FileNotFoundError:
        mode = "enable"
    except (OSError, ValueError) as error:
        sys.exit(f"cannot read {path}: {error}")
    except RecursionError:
        sys.exit(f"cannot read {path}: it is nested too deeply")
    if not isinstance(mode, str) or mode not in MODES:
        # Only a string is shown: the repr of a large integer or of a deeply
        # nested value raises instead.
        shown = repr(mode) if isinstance(mode, str) else "not a string"
        sys.exit(f"cannot read {path}: auto_self_update is {shown}")
    print(mode)


main(sys.argv[1])
