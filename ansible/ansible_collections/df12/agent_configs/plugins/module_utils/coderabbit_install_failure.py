"""Map installer errors to structured Ansible failure fields.

The module boundary decides what an operator sees when installation fails.
Keeping that mapping here lets the verification module stay free of Ansible
payload shapes while giving every failure a single, testable representation.

Public API
----------
install_failure_fields(error: BaseException) -> dict[str, object]
    Return the ``msg``, and any real verification ``rc`` and bounded
    diagnostic, for an installation error.

Examples
--------
>>> fields = install_failure_fields(RuntimeError("boom"))
>>> fields["msg"]
'CodeRabbit CLI installation failed: boom'
"""

from __future__ import annotations

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_verify import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    VerificationError,
)


def install_failure_fields(error: BaseException) -> dict[str, object]:
    """Return Ansible failure fields for an installation error.

    Parameters
    ----------
    error
        The failure being reported.

    Returns
    -------
    dict[str, object]
        A ``msg`` naming the failure, plus the verification ``rc`` and bounded
        diagnostic when the error carries them. A timeout, launch failure, or
        signal reports no ``rc`` because no ordinary process status exists.
    """
    message = f"CodeRabbit CLI installation failed: {error}"
    fields: dict[str, object] = {"msg": message}
    if isinstance(error, VerificationError):
        if error.diagnostic:
            fields["msg"] = f"{message}: {error.diagnostic}"
        if error.returncode is not None:
            fields["rc"] = error.returncode
    return fields
