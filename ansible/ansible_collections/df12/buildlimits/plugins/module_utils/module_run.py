# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Run a collection module's read-only gather step and report its outcome.

Every module in this collection answers a query: it collects a report and
never changes anything. They also share one failure contract, a single
``QueryError`` turned into ``fail_json`` with the message the query produced.
This helper keeps that contract in one place so a new module cannot report an
unreadable source differently from its neighbours.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule


def run_module(
    module: AnsibleModule,
    gather: cabc.Callable[[AnsibleModule], dict[str, object]],
) -> None:
    """Run *gather*, then exit with its report or with its query error.

    Parameters
    ----------
    module : AnsibleModule
        The running module, which supplies parameters and reports the result.
    gather : Callable[[AnsibleModule], dict[str, object]]
        Collects the module's return values.

    Raises
    ------
    QueryError
        Propagated from *gather* only to be turned into ``fail_json``.
    """  # ruff: ignore[docstring-extraneous-exception] - caught, not raised here.
    try:
        result = gather(module)
    except QueryError as error:
        module.fail_json(msg=str(error))
        return
    module.exit_json(**result)
