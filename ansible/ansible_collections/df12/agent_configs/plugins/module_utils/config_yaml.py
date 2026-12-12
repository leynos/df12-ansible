"""Provide collection-owned yaml configuration helpers."""

from __future__ import annotations

import functools
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import types

    from .config_types import ConfigModule, ConfigurationValue

from .config_io import (
    deep_copy,
    expand_path,
    fail_with_io_error,
    log_operation,
    write_text_if_changed,
)

_YAML_MISSING_MSG = "Managing YAML files requires the PyYAML package on the target host"


def _import_yaml() -> types.ModuleType:
    """Import PyYAML, raising an actionable error when the host lacks it.

    Returns
    -------
    types.ModuleType
        The imported PyYAML module.

    Raises
    ------
    RuntimeError
        If PyYAML is not installed on the managed host.
    """
    # These modules execute on the managed host, where PyYAML is not
    # guaranteed: ansible-core only requires it on the controller, and the
    # ``goose`` role installs ``python3-pyyaml`` on targets for these helpers.
    # Importing lazily keeps a missing package scoped to the YAML helpers
    # instead of breaking every importer of this module_utils file.
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - targets install python3-pyyaml
        raise RuntimeError(_YAML_MISSING_MSG) from exc
    return yaml


def _require_yaml(module: ConfigModule) -> types.ModuleType:
    """Return PyYAML, failing the module when the target host lacks it.

    Returns
    -------
    types.ModuleType
        The imported PyYAML module required for the requested operation.

    Raises
    ------
    RuntimeError
        If module.fail_json returns after the missing-PyYAML failure; production
        Ansible exits first.
    """
    try:
        return _import_yaml()
    except RuntimeError as exc:  # pragma: no cover - targets install python3-pyyaml
        log_operation(module, "import_yaml_failed", error=str(exc))
        module.fail_json(msg=str(exc))
        # ``fail_json`` exits the module process; the re-raise only matters to
        # test doubles that stub it, and keeps the function total.
        raise


def load_yaml_file(
    module: ConfigModule, path: str, default: ConfigurationValue | None = None
) -> ConfigurationValue:
    """Load YAML from a file, returning a copied default when absent or empty.

    Returns
    -------
    ConfigurationValue
        The parsed YAML value, or a deep copy of default when the file is absent or
        empty.
    """
    path = expand_path(path)
    if default is None:
        default = {}
    if not Path(path).exists():
        return deep_copy(default)
    yaml = _require_yaml(module)
    try:
        with Path(path).open(encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        module.fail_json(msg=f"Failed to parse YAML file {path}: {exc}")
    except OSError as exc:
        fail_with_io_error(module, "read_yaml", path, exc)
    if loaded is None:
        return deep_copy(default)
    return typ.cast("ConfigurationValue", loaded)


if typ.TYPE_CHECKING:

    class _ScalarRepresentingDumper(typ.Protocol):
        """Expose the PyYAML dumper surface used to emit one scalar node."""

        def represent_scalar(
            self,
            tag: str,
            value: str,
            style: str | None = None,
        ) -> object:
            """Return the node PyYAML serialises for one scalar value.

            Returns
            -------
            object
                The PyYAML scalar node for the supplied tag, value, and style.
            """
            ...


# Unicode line breaks that YAML 1.1 folds inside plain and single-quoted
# scalars. PyYAML's emitter writes them raw when ``allow_unicode`` is set, so
# ``safe_load`` turns a NEL inside a value into a space. Forcing double-quoted
# style makes the emitter escape them (``\N``, ``\L``, ``\P``) instead.
_YAML_UNICODE_LINE_BREAKS = ("\x85", "\u2028", "\u2029")


def _represent_str_preserving_line_breaks(
    dumper: _ScalarRepresentingDumper,
    value: str,
) -> object:
    """Represent strings so that Unicode line breaks survive a round trip.

    Returns
    -------
    object
        The PyYAML scalar node, using double-quoted style for Unicode line-break
        characters.
    """
    style = '"' if any(ch in value for ch in _YAML_UNICODE_LINE_BREAKS) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


@functools.cache
def _get_yaml_dumper_class() -> type:
    """Return a cached ``SafeDumper`` subclass that preserves line breaks.

    Returns
    -------
    type
        A cached SafeDumper subclass that preserves Unicode line breaks in strings.
    """
    yaml = _import_yaml()

    class _PreservingSafeDumper(yaml.SafeDumper):
        """SafeDumper whose string scalars round-trip Unicode line breaks."""

    _PreservingSafeDumper.add_representer(str, _represent_str_preserving_line_breaks)
    return _PreservingSafeDumper


def dump_yaml(data: ConfigurationValue) -> str:
    """Render data as deterministic, block-style YAML.

    Returns
    -------
    str
        Deterministic block-style YAML text.
    """
    yaml = _import_yaml()
    return yaml.dump(
        data,
        Dumper=_get_yaml_dumper_class(),
        default_flow_style=False,
        sort_keys=True,
        allow_unicode=True,
    )


def write_yaml_if_changed(
    module: ConfigModule, path: str, data: ConfigurationValue
) -> bool:
    """Render YAML and write it when the target content differs.

    Returns
    -------
    bool
        Whether the rendered YAML differs from the current file.
    """
    _require_yaml(module)
    return write_text_if_changed(module, path, dump_yaml(data))
