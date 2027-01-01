"""Own shared path, file, and logging helpers for configuration modules.

The module provides path expansion, file reads and writes, and operation
logging. The named-entry publication contract that the JSON and YAML managers
share lives in :mod:`config_named_entry`; their format validation lives in
:mod:`config_validators`, while TOML keeps its specialised read and commit
path.
"""

from __future__ import annotations

import copy
import decimal
import json
import os
import shutil
import tempfile
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    from .config_types import ConfigModule, ConfigurationValue

from .config_lock import FileLockError as FileLockError
from .config_lock import file_lock as file_lock
from .config_paths import expand_path as expand_path


def deep_copy(value: ConfigurationValue) -> ConfigurationValue:
    """Return a defensive deep copy of a JSON-like value.

    Returns
    -------
    ConfigurationValue
        A deep copy of the supplied JSON-like value.
    """
    return copy.deepcopy(value)


def ensure_unicode_text(value: str) -> str:
    """Normalize text to Unix newlines before rendering managed files.

    Returns
    -------
    str
        The text with CRLF and CR line endings normalized to LF.
    """
    return value.replace("\r\n", "\n").replace("\r", "\n")


def ensure_directory(path: str) -> bool:
    """Create a directory when it is missing and report whether it changed.

    Returns
    -------
    bool
        Whether a directory was created.
    """
    path = expand_path(path)
    if Path(path).is_dir():
        return False
    Path(path).mkdir(exist_ok=True, parents=True)
    return True


def read_text(path: str) -> str | None:
    """Read UTF-8 text from a path, returning ``None`` when it is absent.

    Returns
    -------
    str | None
        The UTF-8 file contents, or None when the path does not exist.
    """
    path = expand_path(path)
    if not Path(path).exists():
        return None
    return Path(path).read_text(encoding="utf-8")


def atomic_write_text(path: str, content: str) -> None:
    """Atomically replace a UTF-8 text file with the supplied content.

    Parameters
    ----------
    path : str
        Destination path; a leading home marker is expanded.
    content : str
        UTF-8 text to publish.

    Notes
    -----
    Filesystem errors from directory creation, staging, and replacement propagate
    to the caller.
    """
    path = expand_path(path)
    parent = str(Path(path).parent)
    if parent:
        Path(parent).mkdir(exist_ok=True, parents=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".ansible-agent-config-", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        Path(tmp_path).replace(path)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


def log_operation(module: ConfigModule, operation: str, **fields: object) -> None:
    """Emit structured logs while omitting unset action and path fields.

    Parameters
    ----------
    module : ConfigModule
        Module providing the optional logging boundary.
    operation : str
        Stable operation identifier.
    **fields : object
        Operation metadata; unset action and path values are omitted.
    """
    logger = getattr(module, "log", None)
    if logger is None:
        return
    metadata = {
        key: value
        for key, value in fields.items()
        if key not in {"action", "path"} or value is not None
    }
    payload = {"operation": operation, **metadata}
    logger(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def _state_transition(*, changed: bool, existed_before: bool, state: str) -> str:
    """Return a compact state transition label for module results.

    Returns
    -------
    str
        The transition label: created, updated, removed, or unchanged.
    """
    if not changed:
        return "unchanged"
    if state == "absent":
        return "removed" if existed_before else "unchanged"
    return "updated" if existed_before else "created"


def fail_with_io_error(
    module: ConfigModule, operation: str, path: str, exc: Exception
) -> None:
    """Fail an Ansible module with a consistent operation failure message.

    Most callers pass the :class:`OSError` a file operation raised. A caller
    may also pass another ordinary exception when its operation could not be
    carried out for a reason that is not itself an I/O error; the message keeps
    naming the operation and the failing path either way.
    """
    log_operation(module, operation + "_failed", path=expand_path(path), error=str(exc))
    module.fail_json(msg=f"{operation} failed for {expand_path(path)}: {exc}")


def write_text_if_changed(module: ConfigModule, path: str, content: str) -> bool:
    """Write text only when content differs, respecting Ansible check mode.

    Returns
    -------
    bool
        Whether the content differs from the current file; in check mode this reports
        the planned write.
    """
    path = expand_path(path)
    try:
        current = read_text(path)
    except OSError as exc:
        fail_with_io_error(module, "read_text", path, exc)
    if current == content:
        log_operation(module, "write_text_if_changed", path=path, changed=False)
        return False
    if module.check_mode:
        log_operation(
            module, "write_text_if_changed", path=path, changed=True, check_mode=True
        )
        return True
    try:
        atomic_write_text(path, content)
    except OSError as exc:
        fail_with_io_error(module, "write_text", path, exc)
    log_operation(module, "write_text_if_changed", path=path, changed=True)
    return True


def remove_path(module: ConfigModule, path: str, *, recursive: bool = False) -> bool:
    """Remove a file or directory, respecting Ansible check mode.

    Returns
    -------
    bool
        Whether the path exists and would be removed; in check mode this reports the
        planned removal.
    """
    path = expand_path(path)
    if not Path(path).exists():
        log_operation(module, "remove_path", path=path, changed=False)
        return False
    if module.check_mode:
        log_operation(module, "remove_path", path=path, changed=True, check_mode=True)
        return True
    try:
        directory = Path(path).is_dir() and not Path(path).is_symlink()
        if recursive and directory:
            shutil.rmtree(path)
        else:
            Path(path).unlink()
    except OSError as exc:
        fail_with_io_error(module, "remove_path", path, exc)
    log_operation(module, "remove_path", path=path, changed=True, recursive=recursive)
    return True


class _InexactNumberError(ValueError):
    """A number that could not be written back as it was read."""


def _refuse_constant(token: str) -> typ.NoReturn:
    """Refuse ``NaN`` and the infinities.

    Raises
    ------
    _InexactNumberError
        Always, carrying the token.
    """
    raise _InexactNumberError(token)


def _exact(token: str) -> float:
    """Read one number, refusing one that a float would change.

    Writing the document again would otherwise alter a setting that no task
    named: ``1e-400`` would become ``0.0``.

    Returns
    -------
    float
        The number.

    Raises
    ------
    _InexactNumberError
        If the float's shortest text does not have the same value.
    """
    number = float(token)
    try:
        kept = decimal.Decimal(repr(number)) == decimal.Decimal(token)
    except decimal.InvalidOperation:  # The exponent is beyond any decimal.
        kept = False
    if not kept:
        raise _InexactNumberError(token)
    return number


def _strict_loads(text: str) -> object:
    """Parse *text*, refusing numbers that would change when written back.

    Returns
    -------
    object
        The parsed value.

    Raises
    ------
    json.JSONDecodeError
        If the text is not JSON; the position of a refused number is that of
        its first appearance.
    """
    try:
        return json.loads(text, parse_constant=_refuse_constant, parse_float=_exact)
    except _InexactNumberError as exc:
        message = f"{exc} is not a number this module can write back unchanged"
        raise json.JSONDecodeError(message, text, text.find(str(exc))) from exc


def load_json_file(
    path: str, default: ConfigurationValue | None = None
) -> ConfigurationValue:
    """Load JSON from a file, returning a copied default when absent.

    Returns
    -------
    ConfigurationValue
        The parsed JSON value, or a deep copy of default when the file is absent.
        ``NaN``, the infinities and numbers that a float cannot hold exactly as
        written raise :class:`json.JSONDecodeError`, since writing the document
        back would change them.
    """
    path = expand_path(path)
    if default is None:
        default = {}
    if not Path(path).exists():
        return deep_copy(default)
    text = Path(path).read_text(encoding="utf-8")
    return typ.cast("ConfigurationValue", _strict_loads(text))


def load_json_file_or_fail(
    module: ConfigModule, path: str, default: ConfigurationValue | None = None
) -> ConfigurationValue:
    """Load JSON, converting a parse error into a module failure.

    :func:`load_json_file` is deliberately pure: it is also used where no
    module exists, so it lets :class:`json.JSONDecodeError` escape. A module
    boundary must not surface that as a traceback, and every JSON manager
    would otherwise repeat the same ``try``/``except``. Keeping the
    conversion here means the offending path is named the same way wherever a
    malformed document is read.

    Returns
    -------
    ConfigurationValue
        The parsed JSON value, or a deep copy of default when the file is absent.
    """
    try:
        return load_json_file(path, default=default)
    except json.JSONDecodeError as exc:
        message = f"Failed to parse JSON file {expand_path(path)}: {exc}"
        return module.fail_json(msg=message)


def dump_json(data: ConfigurationValue) -> str:
    """Render JSON using the repository's stable formatting convention.

    Returns
    -------
    str
        JSON text with two-space indentation, sorted keys, Unicode preserved, and a
        trailing newline.
    """
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_json_if_changed(
    module: ConfigModule, path: str, data: ConfigurationValue
) -> bool:
    """Render JSON and write it when the target content differs.

    Returns
    -------
    bool
        Whether the rendered JSON differs from the current file.
    """
    return write_text_if_changed(module, path, dump_json(data))
