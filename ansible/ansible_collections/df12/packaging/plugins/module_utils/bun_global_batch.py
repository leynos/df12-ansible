"""Converge a vector of Bun global packages in one module run.

A role that installs many packages used to call ``bun_global`` once per
package, which costs one remote module dispatch each. The batch applies the
single-package convergence in ``bun_global_state`` to each entry in order
through ``batch_converge``, so decisions, commands and failure messages stay
those of the single-package path.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    batch_converge,
    bun_common,
    bun_global_state,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule

# Options a batch carries inside each ``packages`` entry. The module rejects
# them at the top level when ``packages`` is used, so a request never means both.
PER_PACKAGE_OPTIONS = ("name", "spec", "version", "trust_postinstall")


def mutually_exclusive_options() -> list[list[str]]:
    """Return the argument-spec pairs that keep a batch apart from one package.

    Returns
    -------
    list[list[str]]
        Each pair names two parameters that must not be given together.
    """
    return [["packages", option] for option in PER_PACKAGE_OPTIONS]


def _skipped(entry: dict[str, typ.Any]) -> dict[str, object]:
    """Return the result recorded for an entry that is switched off.

    Returns
    -------
    dict[str, object]
        An unchanged, skipped result carrying the entry's name.
    """
    return {"name": entry["name"], "changed": False, "skipped": True}


def _converge_entry(
    module: AnsibleModule, params: dict[str, typ.Any], entry: dict[str, typ.Any]
) -> None:
    """Run the single-package convergence for one enabled entry."""
    request = {
        **params,
        "name": entry["name"],
        "spec": entry["spec"],
        "version": entry["version"],
        "trust_postinstall": entry["trust_postinstall"],
    }
    try:
        bun_common.validate_package_request(
            request["name"], request["spec"], request["version"]
        )
        if request["state"] == "absent":
            bun_global_state.ensure_absent(module, typ.cast("typ.Any", request))
        else:
            bun_global_state.ensure_present(module, typ.cast("typ.Any", request))
    except ValueError as exc:
        module.fail_json(msg=str(exc))


def _validate_requests(
    module: AnsibleModule, packages: list[dict[str, typ.Any]]
) -> None:
    """Fail before any package changes when an enabled entry is malformed."""
    for index, entry in enumerate(packages):
        if not entry["enabled"]:
            continue
        try:
            bun_common.validate_package_request(
                entry["name"], entry["spec"], entry["version"]
            )
        except ValueError as exc:
            module.fail_json(msg=f"packages[{index}]: {exc}")


def converge_packages(module: AnsibleModule, params: dict[str, typ.Any]) -> None:
    """Converge every enabled package and exit with one result per entry.

    Parameters
    ----------
    module : AnsibleModule
        Module providing process execution and the result boundary.
    params : dict[str, Any]
        Validated module parameters, with ``packages`` and the shared options.

    Notes
    -----
    An entry with ``enabled`` false is reported as skipped and never touched,
    so a role can declare one fixed inventory with feature flags. Every enabled
    entry is validated before the first package changes. The first failing
    package ends the run, with ``results`` for every entry before it, disabled
    ones included.
    """
    packages: list[dict[str, typ.Any]] = params["packages"]
    batch_converge.validate_unique_names(module, packages, "packages")
    _validate_requests(module, packages)

    def run_item(entry: dict[str, typ.Any]) -> dict[str, object]:
        """Return one entry's result, skipping a disabled entry.

        Returns
        -------
        dict[str, object]
            The converged result, or the skipped result of a disabled entry.
        """
        if not entry["enabled"]:
            return _skipped(entry)
        result = batch_converge.converge_item(
            module, lambda: _converge_entry(module, params, entry)
        )
        if entry["trust_postinstall_reason"]:
            result["trust_postinstall_reason"] = entry["trust_postinstall_reason"]
        return result

    results = batch_converge.converge_all(
        module, packages, run_item, failed_key="failed_package"
    )
    batch_converge.exit_with_results(module, results, params["state"])
