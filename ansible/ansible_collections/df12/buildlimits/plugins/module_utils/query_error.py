# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""The one error the collection's module utilities raise.

Their adapters read the account database, systemd, process entries and control
groups. A caller wants one failure to report, so all raise this type and the
module turns it into ``fail_json``.
"""

from __future__ import annotations


class QueryError(Exception):
    """A systemd, proc, control group or account operation failed."""


class ManagerUnavailableError(QueryError):
    """The user manager did not answer a query."""
