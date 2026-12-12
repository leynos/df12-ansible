"""Converge a vector of packages by reusing a module's single-item convergence.

The Bun, Cargo and uv modules each converge one package per run and end the run
through ``exit_json`` or ``fail_json``. A role that installs many packages then
costs one remote module dispatch per package. This helper lets those modules
accept a vector: it runs the unchanged single-item convergence once per entry,
captures the result the module would have exited with, and returns every
result together. Decisions, commands and failure messages therefore stay those
of the single-item path.
"""

from __future__ import annotations

import contextlib
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule


class ItemOutcome(Exception):  # ruff: ignore[error-suffix-on-exception-name] - control flow carrying a result, not an error type.
    """Carry one item's exit or failure payload out of the single-item path."""

    def __init__(self, payload: dict[str, object]) -> None:
        """Keep the payload the single-item path would have exited with."""
        super().__init__(payload)
        self.payload = payload


class ItemDone(ItemOutcome):
    """One item converged; the payload is its result."""


class ItemFailed(ItemOutcome):
    """One item failed; the payload carries its message and diagnostics."""


def _exit_json(**payload: object) -> typ.NoReturn:
    """Report the current item as converged.

    Raises
    ------
    ItemDone
        Always, carrying the item's result payload.
    """
    raise ItemDone(dict(payload))


def _fail_json(*args: object, **payload: object) -> typ.NoReturn:
    """Report the current item as failed.

    Raises
    ------
    ItemFailed
        Always, carrying the failure message and diagnostics.
    """
    if args:
        payload["msg"] = args[0]
    raise ItemFailed(dict(payload))


@contextlib.contextmanager
def captured_outcomes(module: AnsibleModule) -> cabc.Iterator[None]:
    """Make the module's exit and failure raise instead of ending the run.

    The real methods are restored on leaving the block, whatever happened in it.

    Yields
    ------
    None
        Control, with ``exit_json`` and ``fail_json`` captured.
    """
    captures = {"exit_json": _exit_json, "fail_json": _fail_json}
    saved = {name: module.__dict__.get(name) for name in captures}
    for name, capture in captures.items():
        setattr(module, name, capture)
    try:
        yield
    finally:
        for name, original in saved.items():
            if original is None:
                module.__dict__.pop(name, None)
            else:
                setattr(module, name, original)


def converge_item(
    module: AnsibleModule, converge: cabc.Callable[[], None]
) -> dict[str, object]:
    """Run one item's convergence and return the result it exited with.

    Returns
    -------
    dict[str, object]
        The payload the single-item path passed to ``exit_json``.

    Raises
    ------
    ItemFailed
        If the item fails, or its convergence ends without a result.
    """
    with captured_outcomes(module):
        try:
            converge()
        except ItemDone as done:
            return done.payload
    msg = "convergence ended without reporting a result"
    raise ItemFailed({"msg": msg})


def has_vector(params: dict[str, typ.Any], *keys: str) -> bool:
    """Report whether any of the named vector parameters was supplied.

    Returns
    -------
    bool
        True when at least one of ``keys`` is not ``None`` in ``params``.
    """
    return any(params.get(key) is not None for key in keys)


def validate_unique_names(
    module: AnsibleModule, entries: list[dict[str, typ.Any]], label: str
) -> None:
    """Fail before any side effect when the request vector is malformed.

    Parameters
    ----------
    module : AnsibleModule
        Module providing the failure boundary.
    entries : list[dict[str, Any]]
        The requested entries, in the order they will converge.
    label : str
        Name of the vector parameter, used in diagnostics.
    """
    if not entries:
        module.fail_json(msg=f"{label} must list at least one entry")
    seen: dict[str, int] = {}
    for index, entry in enumerate(entries):
        name = (entry.get("name") or "").strip()
        if not name:
            module.fail_json(msg=f"{label}[{index}].name must not be empty")
        if name in seen:
            module.fail_json(
                msg=(
                    f"{label}[{index}].name {name!r} repeats {label}[{seen[name]}]; "
                    "each name may appear once per batch"
                )
            )
        seen[name] = index


def converge_all(
    module: AnsibleModule,
    entries: list[dict[str, typ.Any]],
    run_item: cabc.Callable[[dict[str, typ.Any]], dict[str, object]],
    *,
    failed_key: str,
) -> list[dict[str, object]]:
    """Run each entry in order and return one result per entry.

    ``run_item`` returns the entry's result, normally by passing the single-item
    convergence to :func:`converge_item`. The first failure ends the run
    through ``fail_json``, naming the failed entry under ``failed_key`` and
    carrying ``results`` for every entry before it, so a partial run stays
    diagnosable.

    Returns
    -------
    list[dict[str, object]]
        One result per entry, in request order.
    """
    results: list[dict[str, object]] = []
    for entry in entries:
        try:
            results.append(run_item(entry))
        except ItemFailed as failed:
            payload = dict(failed.payload)
            msg = str(payload.pop("msg", "convergence failed"))
            module.fail_json(
                msg=msg, **{failed_key: entry["name"]}, results=results, **payload
            )
    return results


def exit_with_results(
    module: AnsibleModule, results: list[dict[str, object]], state: str
) -> None:
    """End the run with one result per entry and whether any entry changed."""
    module.exit_json(
        changed=any(result.get("changed") for result in results),
        state=state,
        results=results,
    )
