"""Listings and a recording ``nft`` for the forward guard tests.

The listings copy what ``nft -j list ruleset inet`` printed for the guard's
rules file under nftables 1.1.5, and for tables altered with ``nft``.
"""

from __future__ import annotations

import copy
import json

_NAME = "df12_forward_guard"
_META = {"metainfo": {"version": "1.1.5", "json_schema_version": 1}}


# One object of a listing: its kind, then its fields.
type _Entry = dict[str, dict[str, object]]


def _of_table(**body: object) -> dict[str, object]:
    """Return the fields of one object inside the guard's table.

    Returns
    -------
    dict
        The object's family, table and given fields.
    """
    return {"family": "inet", "table": _NAME, **body}


_TABLE: _Entry = {"table": {"family": "inet", "name": _NAME, "handle": 2}}
_CHAIN: _Entry = {
    "chain": _of_table(
        name="forward",
        handle=1,
        type="filter",
        hook="forward",
        prio=0,
        policy="drop",
    )
}
_COUNTER: _Entry = {
    "rule": _of_table(
        chain="forward", handle=2, expr=[{"counter": {"packets": 7, "bytes": 9}}]
    )
}
_ACCEPT: _Entry = {
    "rule": _of_table(chain="forward", handle=3, expr=[{"accept": None}])
}


def _listing(*objects: _Entry) -> str:
    """Render objects as ``nft -j list ruleset`` would.

    Returns
    -------
    str
        The listing as JSON text.
    """
    return json.dumps({"nftables": [_META, *objects]})


def _altered(entry: _Entry, **changes: object) -> _Entry:
    """Copy an object with some of its fields changed.

    Returns
    -------
    _Entry
        The changed copy.
    """
    changed = copy.deepcopy(entry)
    next(iter(changed.values())).update(changes)
    return changed


GOOD = _listing(_TABLE, _CHAIN, _COUNTER)
# A host's other tables are listed too, and are none of the guard's business.
_OTHER: _Entry = {"table": {"family": "inet", "name": "filter", "handle": 1}}
_OTHER_RULE: _Entry = {
    "rule": {"family": "inet", "table": "filter", "chain": "forward", "expr": []}
}
BESIDE_OTHERS = _listing(_OTHER, _TABLE, _OTHER_RULE, _CHAIN, _COUNTER)
EMPTY = _listing()
# Tables that carry the guard's name and do not guard as it does.
ALTERED = {
    "accept-rule": _listing(_TABLE, _CHAIN, _COUNTER, _ACCEPT),
    "accept-policy": _listing(_TABLE, _altered(_CHAIN, policy="accept"), _COUNTER),
    "other-hook": _listing(_TABLE, _altered(_CHAIN, hook="input"), _COUNTER),
    "later-priority": _listing(_TABLE, _altered(_CHAIN, prio=10), _COUNTER),
    "dormant": _listing(_altered(_TABLE, flags=["dormant"]), _CHAIN, _COUNTER),
    "no-counter": _listing(_TABLE, _CHAIN),
    "extra-chain": _listing(
        _TABLE, _CHAIN, {"chain": _of_table(name="more", handle=4)}, _COUNTER
    ),
    "flowtable": _listing(
        _TABLE, _CHAIN, {"flowtable": _of_table(name="fast", handle=5)}, _COUNTER
    ),
    "no-chain": _listing(_TABLE),
    "not-json": "table inet df12_forward_guard {}",
}

# Records each call with the forwarding value the kernel would have had then.
# ``loads`` holds what a load puts in the table, the good listing unless a test
# plants another. Each word is a fault file: ``hang-<op>``, ``hang-all``,
# ``fail-list`` and ``bad-rules``.
FAKE_NFT = """#!/bin/sh
[ "$1" = -j ] && shift
echo "$1 forwarding=$(cat {root}/ip_forward)" >> {root}/calls
# A hung nft replaces the shell, so that killing it closes the pipes.
[ -e "{root}/hang-$1" ] && exec sleep 30
[ -e {root}/hang-all ] && exec sleep 30
case "$1" in
  -f)
    [ -e {root}/bad-rules ] && {{ echo "syntax error" >&2; exit 1; }}
    cp {root}/loads {root}/table ;;
  list)
    [ -e {root}/fail-list ] && {{ echo "netlink error" >&2; exit 1; }}
    if [ -e {root}/table ]; then cat {root}/table; else cat {root}/empty; fi ;;
  *) rm -f {root}/table ;;
esac
"""
