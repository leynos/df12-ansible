#!/usr/bin/env python3
"""Fake goose executable for the goose Molecule scenario.

The role installation task is guarded by ``creates: ~/.local/bin/goose``. Installing
this stub before convergence satisfies that guard so the real network installer
is never invoked. The stub is never executed by the scenario; it exists only to
short-circuit the download.
"""

import sys


def main() -> int:
    """Exit successfully for any invocation.

    Returns
    -------
    int
        Always returns 0.
    """
    return 0


if __name__ == "__main__":
    sys.exit(main())
