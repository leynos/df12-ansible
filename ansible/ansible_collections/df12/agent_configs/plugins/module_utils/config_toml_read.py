"""Provide collection-owned toml read configuration helpers."""

from __future__ import annotations

import re
import tomllib
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import types

    from .config_types import ConfigModule, TomlMapping, TomlValue

from .config_io import (
    expand_path,
    fail_with_io_error,
    log_operation,
    read_text,
    write_text_if_changed,
)
from .config_toml_render import dump_toml

LEGACY_SCCACHE_ENV_BLOCK_RE = re.compile(
    r"\n?# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
    r"\[env\]\n"
    r"(?:[^\n]*\n)*?"
    r"# END ANSIBLE MANAGED BLOCK - sccache env\n?",
)


def strip_legacy_sccache_env_block(content: str) -> tuple[str, bool]:
    """Remove the obsolete sccache text block that duplicated Codex ``[env]``.

    Earlier versions of this repository wrote sccache variables with
    ``blockinfile``. Hosts that already had a top-level Codex ``[env]`` table
    then became invalid TOML, which prevents the structured modules from
    parsing the file. The replacement ``toml_file`` module owns those same keys,
    so this compatibility pass removes only the exact legacy managed block.

    Returns
    -------
    tuple[str, bool]
        A pair containing the cleaned TOML text and whether the exact legacy managed
        block was removed.
    """
    cleaned = LEGACY_SCCACHE_ENV_BLOCK_RE.sub("\n", content)
    return cleaned, cleaned != content


def clean_codex_config(path: str, content: str) -> tuple[str, bool]:
    """Strip the obsolete block from Codex's ``config.toml``, and no other file.

    Only ``.codex/config.toml`` ever held that block. The same text in any
    other file belongs to whoever wrote it.

    Parameters
    ----------
    path : str
        The file the content was read from.
    content : str
        The file's text.

    Returns
    -------
    tuple[str, bool]
        The text to parse and whether the block was removed.

    Examples
    --------
    >>> clean_codex_config("/home/a/rust-analyzer.toml", "a = 1")
    ('a = 1', False)
    """
    if Path(path).parts[-2:] != (".codex", "config.toml"):
        return content, False
    return strip_legacy_sccache_env_block(content)


class _CheckModeTomlkit:
    """Minimal TOML engine used in check mode when ``tomlkit`` is absent.

    A dry run only needs to parse existing content and decide whether a
    change would occur; it never writes. The adapter therefore parses
    with the read-only standard library and renders through the
    deterministic :func:`dump_toml` writer. Formatting preservation is
    irrelevant here because no file is persisted in check mode.
    """

    @staticmethod
    def document() -> TomlMapping:
        """Return an empty document for an absent file.

        Returns
        -------
        TomlMapping
            An empty TOML mapping.
        """
        return {}

    @staticmethod
    def parse(content: str) -> TomlMapping:
        """Parse TOML with the standard library for check-mode decisions.

        Returns
        -------
        TomlMapping
            The TOML mapping parsed from the supplied text.
        """
        return typ.cast("TomlMapping", tomllib.loads(content))

    @staticmethod
    def dumps(data: TomlValue) -> str:
        """Render a parsed document deterministically for change detection.

        Returns
        -------
        str
            Deterministically rendered TOML text.
        """
        return dump_toml(data)


def import_tomlkit(
    module: ConfigModule,
) -> tuple[types.ModuleType | type[_CheckModeTomlkit], type[Exception]]:
    """Import ``tomlkit`` and its parse error type, or fail clearly.

    Reading and writing structured TOML goes through ``tomlkit`` so the
    modules preserve operator comments, key order, and whitespace in
    jointly owned config files (chiefly ``~/.codex/config.toml``). The
    package is a target-host runtime dependency, installed as
    ``python3-tomlkit`` on managed hosts. When it is missing outside
    check mode the module fails with an actionable message; in check
    mode it falls back to a read-only standard-library adapter so a dry
    run can still make a parse-and-change decision.

    Returns
    -------
    tuple[types.ModuleType | type[_CheckModeTomlkit], type[Exception]]
        A pair containing the available TOML engine and the exception type used to
        identify parse failures.
    """
    try:
        import tomlkit
        from tomlkit.exceptions import ParseError
    except ImportError:
        if getattr(module, "check_mode", False):
            return _CheckModeTomlkit, tomllib.TOMLDecodeError
        log_operation(module, "import_tomlkit_failed", error="tomlkit is not installed")
        module.fail_json(
            msg=(
                "Managing TOML files requires the tomlkit Python package "
                "on the target host"
            )
        )
    return tomlkit, ParseError


def _render_toml(data: object) -> str:
    """Render TOML, preserving formatting for documents loaded with tomlkit.

    A ``tomlkit`` document carries the trivia (comments, ordering,
    whitespace) of the file it was parsed from, so it is rendered through
    ``tomlkit`` to keep that intact. A plain mapping is generated content
    with no formatting to preserve, so it uses the deterministic
    :func:`dump_toml` writer.

    Returns
    -------
    str
        TOML text rendered with tomlkit formatting for a tomlkit document, otherwise
        by the deterministic writer.
    """
    try:
        import tomlkit
    except ImportError:
        return dump_toml(data)
    if isinstance(data, tomlkit.TOMLDocument):
        return tomlkit.dumps(data)
    return dump_toml(data)


def unwrap_toml(data: object) -> TomlMapping:
    """Return a plain, JSON-serializable copy of a tomlkit document.

    Module results are serialized to JSON by Ansible, so the structured
    ``data`` returned to callers must not contain tomlkit wrapper types.
    A plain mapping (for example the check-mode adapter's output) is
    returned unchanged.

    Returns
    -------
    TomlMapping
        A plain mapping suitable for Ansible JSON results.
    """
    unwrap = getattr(data, "unwrap", None)
    unwrapped = unwrap() if callable(unwrap) else data
    return typ.cast("TomlMapping", unwrapped)


def load_toml_file(module: ConfigModule, path: str) -> tuple[TomlMapping, bool]:
    """Load TOML as a formatting-preserving document.

    Parameters
    ----------
    module : AnsibleModule
        Module instance used for check-mode detection, logging, and failure
        reporting.
    path : str
        TOML file path, with a leading ``~`` expanded.

    Returns
    -------
    tuple[TomlMapping, bool]
        The parsed document and whether the legacy sccache env block was
        stripped. The document is a ``tomlkit`` document, so a caller that
        mutates it in place and writes it back with
        :func:`write_toml_if_changed` preserves comments, key order, and
        whitespace elsewhere in the file. An absent file yields an empty
        document and ``False``. Callers that would otherwise make no further
        change should still write the file back so a stripped legacy block is
        persisted.

    Notes
    -----
    Parse errors are reported through module.fail_json. The standard-library
    TOMLDecodeError is used by the check-mode fallback when tomlkit is
    unavailable; production Ansible exits before the caught parser error is
    re-raised.

    Examples
    --------
    Load a document and persist a legacy-block cleanup::

        document, removed_legacy_block = load_toml_file(module, path)
        if removed_legacy_block:
            write_toml_if_changed(module, path, document)

    An absent file yields an empty document, so callers can seed a new one::

        document, _ = load_toml_file(module, "~/.codex/config.toml")
        document.setdefault("mcp_servers", {})
    """
    path = expand_path(path)
    engine, parse_error = import_tomlkit(module)
    try:
        content = read_text(path)
    except OSError as exc:
        fail_with_io_error(module, "read_toml", path, exc)
    if content is None:
        return typ.cast("TomlMapping", engine.document()), False
    cleaned, removed_legacy_block = clean_codex_config(path, content)
    try:
        return typ.cast("TomlMapping", engine.parse(cleaned)), removed_legacy_block
    except parse_error as exc:
        module.fail_json(msg=f"Failed to parse TOML file {path}: {exc}")
        # ``fail_json`` exits the module process, so this re-raise is
        # unreachable in production. It keeps the function total for callers
        # and static analysis, and surfaces the parse error verbatim to test
        # doubles that stub ``fail_json`` without exiting.
        raise


def write_toml_if_changed(module: ConfigModule, path: str, data: object) -> bool:
    """Render TOML and write it when the target content differs.

    A ``tomlkit`` document is rendered through ``tomlkit`` so existing
    comments and formatting survive; a plain mapping is generated content
    rendered with the deterministic :func:`dump_toml` writer.

    Returns
    -------
    bool
        Whether the rendered TOML content differs from the current file.
    """
    return write_text_if_changed(module, path, _render_toml(data))
