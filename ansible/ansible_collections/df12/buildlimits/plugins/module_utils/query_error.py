# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""The one error a query about a user manager or its account can raise.

The decision spans two adapters, one reading the account database and one
reading the system manager and process entries. A caller wants one failure to
report, so both raise this type and the module turns it into ``fail_json``.
"""

from __future__ import annotations


class QueryError(Exception):
    """A systemd, proc or account query about the user manager failed."""
