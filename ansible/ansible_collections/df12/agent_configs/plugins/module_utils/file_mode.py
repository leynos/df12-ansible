"""Manage one key of a structured file and the mode it is written with.

``json_file`` and ``toml_file`` address a document with the same dot-separated
key syntax, apply the same ``state`` contract to one leaf, publish through the
same ``atomic_write_text`` helper, and manage permissions the same way. Only
the document format differs. Written twice, that shared half drifted in
nothing but the log operation's name and the noun its failure messages used --
which is precisely why it belongs here, where the two spellings are declared
once and cannot disagree.

``mode`` is optional, so a parsed mode of ``None`` is a real state rather than
a missing value: it means "leave the file's permissions as they are".
"""

from __future__ import annotations

import dataclasses
import pathlib
import typing as typ

from .config_io import atomic_write_text, log_operation
from .key_paths import split_key_path
from .value_equality import holds

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

    from .config_types import ConfigModule


class FileManagementError(ValueError):
    """Report a file-permission request that cannot be acted on."""


@dataclasses.dataclass(frozen=True, slots=True)
class ManagedFile:
    """One managed file, and the names its module reports it under.

    The log operation identifier, the noun a failure message uses, and the
    resolved path travelled as loose strings, so a module could log under one
    name, fail under another, and write to a third. Declaring them together
    keeps the three from being transposed, since all three are plain strings.

    Attributes
    ----------
    log_name : str
        Operation identifier reported through ``log_operation``.
    noun : str
        Phrase naming the file's format, as in ``Failed to write JSON file``.
    path : str
        Resolved file the module manages.
    """

    log_name: str
    noun: str
    path: str

    def with_path(self, path: str) -> ManagedFile:
        """Return this target with its path replaced.

        The log name and the noun are properties of the module's format, while
        the path is resolved per run, so a module can declare the format once
        at import time and supply the run's path at the call site.

        Returns
        -------
        ManagedFile
            The same format names, addressing ``path``.
        """
        return dataclasses.replace(self, path=path)


def structured_file_argument_spec() -> dict[str, typ.Any]:
    """Return the argument specification both structured-file modules declare.

    ``json_file`` and ``toml_file`` address one key of one document, so their
    published contracts are the same five options. Declared twice, the two
    copies could accept different inputs under the same module interface.

    Returns
    -------
    dict[str, Any]
        The Ansible argument specification for a structured-file module.
    """
    return {
        "path": {"type": "path", "required": True},
        "key": {"type": "str", "required": True},
        "value": {"type": "raw"},
        "state": {
            "type": "str",
            "choices": ["present", "absent"],
            "default": "present",
        },
        "mode": {"type": "str"},
    }


def parse_octal_mode(mode: str | None) -> int | None:
    """Parse an octal file mode string for ``Path.chmod``.

    Parameters
    ----------
    mode : str or None
        Octal mode string, or ``None`` to leave the mode unchanged.

    Returns
    -------
    int or None
        The integer mode parsed from octal text, or ``None`` when no mode was
        requested.

    Raises
    ------
    FileManagementError
        If ``mode`` is present but is not octal text.

    Examples
    --------
    >>> parse_octal_mode("0644")
    420
    >>> parse_octal_mode(None) is None
    True
    """
    if mode is None:
        return None
    try:
        return int(mode, 8)
    except ValueError as exc:
        msg = "mode must be an octal string"
        raise FileManagementError(msg) from exc


def resolve_octal_mode(module: AnsibleModule, mode: str | None) -> int | None:
    """Parse one module's ``mode`` parameter, failing the module if unusable.

    The pure :func:`parse_octal_mode` raises, so the rule stays a query a unit
    test can exercise without a module; the failure is reported here, at the
    Ansible boundary, before any write.

    Returns
    -------
    int or None
        The parsed mode, or ``None`` when no mode was requested.
    """
    try:
        return parse_octal_mode(mode)
    except FileManagementError as exc:
        # Returned rather than called for its side effect: ``fail_json`` is
        # declared NoReturn, so returning its result keeps this function's
        # returns uniform and tells a reader the failure path ends the run.
        return module.fail_json(msg=str(exc))


def _permission_bits(path: str) -> int:
    """Return the permission and special bits of an existing file.

    Returns
    -------
    int
        The ``st_mode`` bits covering permissions, setuid, setgid and sticky.
    """
    return pathlib.Path(path).stat().st_mode & 0o7777


def enforce_file_mode(
    module: AnsibleModule, target: ManagedFile, mode: int | None
) -> bool:
    """Apply a parsed file mode when needed and report whether it changed.

    The mask is ``0o7777`` rather than ``0o777`` so setuid, setgid and sticky
    bits take part in the comparison; masking them away would make a file
    whose special bits already match report a change and chmod on every run.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check-mode detection, logging, and failure reporting.
    target : ManagedFile
        The managed file and the names its module reports it under.
    mode : int or None
        Parsed permission and special-bit mask, or ``None`` to leave the
        current mode unchanged; an absent file has no mode to enforce.

    Returns
    -------
    bool
        Whether the file mode differs from the requested mode; check mode
        reports the planned change.
    """
    if mode is None or not pathlib.Path(target.path).exists():
        return False
    log_operation(module, target.log_name, action="enforce_mode", path=target.path)
    if _permission_bits(target.path) == mode:
        return False
    if not module.check_mode:
        try:
            pathlib.Path(target.path).chmod(mode)
        except OSError as exc:
            module.fail_json(msg=f"Failed to chmod {target.noun} {target.path}: {exc}")
    return True


def publish_file(
    module: ConfigModule,
    target: ManagedFile,
    content: str,
    desired_mode: int | None,
) -> None:
    """Write rendered content, retaining the file's mode when none was asked.

    The mode is preserved here rather than by :func:`enforce_file_mode` because
    the write replaces the file with a fresh inode, so permissions an operator
    set by hand are lost unless they are captured first and restored after. A
    requested mode skips that: the caller enforces it, and the capture would
    be discarded anyway.

    Parameters
    ----------
    module : ConfigModule
        Module used for logging and failure reporting.
    target : ManagedFile
        The managed file and the names its module reports it under.
    content : str
        Rendered document to publish.
    desired_mode : int or None
        Mode the caller will enforce, or ``None`` to preserve the current one.

    Notes
    -----
    Reading the mode, writing the document and restoring the mode all sit
    inside the same error boundary, so a metadata read that fails between the
    existence check and the capture is reported the same way as a failed
    write. The capture is a filesystem operation like the others; leaving it
    outside would let ``OSError`` escape as a traceback instead of an Ansible
    failure message.
    """
    try:
        saved_mode = (
            _permission_bits(target.path)
            if desired_mode is None and pathlib.Path(target.path).exists()
            else None
        )
        log_operation(module, target.log_name, action="write", path=target.path)
        atomic_write_text(target.path, content)
        if saved_mode is not None:
            pathlib.Path(target.path).chmod(saved_mode)
    except OSError as exc:
        module.fail_json(msg=f"Failed to write {target.noun} {target.path}: {exc}")


def update_key(
    module: AnsibleModule,
    parent: cabc.MutableMapping[str, typ.Any] | None,
    leaf: str,
) -> bool:
    """Apply the module's ``state`` to one key of an existing parent.

    ``state=absent`` and a missing ``value`` are separate failures, so the
    value is checked only for a present key. A parent of ``None`` is a real
    state rather than an error: TOML traversal answers with one when
    ``state=absent`` and an intermediate table was never created, and there is
    then nothing to remove.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``params`` supply ``state`` and ``value``.
    parent : MutableMapping[str, Any] or None
        Object or table holding ``leaf``, or ``None`` when it is out of reach.
    leaf : str
        Final key component to write or remove.

    Returns
    -------
    bool
        Whether the managed leaf changed.

    Notes
    -----
    A present key without a value is reported through ``module.fail_json``.
    """
    if module.params["state"] == "present":
        value = module.params.get("value")
        if value is None:
            module.fail_json(msg="value is required when state=present")
        writable = typ.cast("dict[str, typ.Any] | None", parent)
        if writable is not None and not holds(writable, leaf, value):
            writable[leaf] = value
            return True
    elif parent is not None and leaf in parent:
        del parent[leaf]
        return True

    return False


def split_selected_key(module: AnsibleModule) -> list[str]:
    """Split the module's ``key`` parameter or fail with the parse error.

    Returns
    -------
    list[str]
        Key components in traversal order.
    """
    try:
        return split_key_path(module.params["key"])
    except ValueError as exc:
        return module.fail_json(msg=str(exc))


@dataclasses.dataclass(frozen=True, slots=True)
class PlannedPublication:
    """One planned key mutation, ready to be published or reported unchanged.

    Both structured-file modules read the file, decide the change and report
    the same four facts, and ``toml_file`` had already grouped them locally.
    Declaring them once here keeps the modules agreeing on what a plan holds,
    and keeps the deferred ``render`` beside the ``changed`` that decides
    whether it is ever called.

    Attributes
    ----------
    changed : bool
        Whether the document's selected key changed.
    desired_mode : int or None
        Parsed mode to enforce, or ``None`` to leave the mode unchanged.
    value : object
        Effective value reported for ``state=present``, or ``None``.
    render : collections.abc.Callable[[], str]
        Renders the document to publish; called only when writing.
    """

    changed: bool
    desired_mode: int | None
    value: object
    render: cabc.Callable[[], str]


def publish_and_build_result(
    module: AnsibleModule, target: ManagedFile, plan: PlannedPublication
) -> dict[str, object]:
    """Publish a planned change and return the module's shared result.

    The unchanged, check-mode and write cases are mutually exclusive but every
    run ends by enforcing the requested mode and reporting the combined change
    state, so they are decided together: a module that logged one case and
    exited under another would report a write it never performed.

    The content is rendered only on the write path. TOML rendering depends on
    ``tomlkit``, and a run that changes nothing must not require it.

    The result is returned rather than reported here. A caller running under
    ``module_file_lock`` must let the lock context exit first: ``exit_json``
    raises ``SystemExit``, which the lock treats as a transaction ending
    normally, so a release or close failure would be suppressed and a run whose
    lock could not be released would still report success.

    Parameters
    ----------
    module : AnsibleModule
        Module used for logging, check-mode detection and the result contents.
    target : ManagedFile
        The managed file and the names its module reports it under.
    plan : PlannedPublication
        The planned mutation: what changed, the mode to enforce, the value to
        report, and the deferred render for the write path.

    Returns
    -------
    dict[str, object]
        The keyword arguments for the module's ``exit_json`` result.
    """
    path = target.path
    changed = plan.changed
    if not changed:
        log_operation(module, target.log_name, action="unchanged", path=path)

    if changed and module.check_mode:
        log_operation(module, target.log_name, action="check_mode", path=path)
    elif changed:
        publish_file(module, target, plan.render(), plan.desired_mode)
    changed_mode = enforce_file_mode(module, target, plan.desired_mode)

    return {
        "changed": (changed or changed_mode),
        "path": path,
        "key": module.params["key"],
        "value": plan.value,
    }
