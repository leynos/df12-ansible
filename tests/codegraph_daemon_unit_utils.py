"""Read the argument vector of a rendered CodeGraph daemon unit in tests.

The snapshot suite renders the unit with plain Jinja and the behaviour suite
reads the file Ansible wrote; both need the ``ExecStart`` arguments with the
systemd line continuations joined, so they share this parser.
"""


def exec_start_arguments(unit_text: str) -> list[str]:
    r"""Return the ``ExecStart`` argument vector of *unit_text*.

    Parameters
    ----------
    unit_text : str
        A systemd unit body whose ``ExecStart`` may continue over several
        lines ending in a backslash.

    Returns
    -------
    list[str]
        The executable path followed by its arguments, split on whitespace.

    Examples
    --------
    >>> exec_start_arguments("[Service]\nExecStart=/bin/x \\\n  --serve\n")
    ['/bin/x', '--serve']
    """
    joined = unit_text.replace("\\\n", " ")
    line = next(
        entry for entry in joined.splitlines() if entry.startswith("ExecStart=")
    )
    return line.removeprefix("ExecStart=").split()
