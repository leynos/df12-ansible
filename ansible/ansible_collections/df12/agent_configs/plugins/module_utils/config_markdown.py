"""Provide collection-owned markdown configuration helpers."""

from __future__ import annotations

import json
import os
import re
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_types import ConfigModule

from .config_io import (
    ensure_directory,
    ensure_unicode_text,
    expand_path,
    remove_path,
    write_text_if_changed,
)
from .config_mapping import clean_dict as clean_dict
from .config_types import ChangeSet, ConfigurationMapping, ConfigurationValue


class ManageMarkdownFileOptions(typ.TypedDict):
    """Related options for manage markdown file.

    Attributes
    ----------
    state : str
        Present writes rendered content; absent removes the file.
    """

    state: str


class ManageDirectoryMarkdownResourceOptions(typ.TypedDict):
    """Related options for manage directory markdown resource.

    Attributes
    ----------
    body : str
        Body for the primary Markdown file.
    state : str
        Present manages the directory and files; absent removes the directory.
    extra_files : dict[str, str] or None
        Optional relative filenames and UTF-8 contents to manage alongside the primary
        file.
    """

    body: str
    state: str
    extra_files: typ.NotRequired[dict[str, str] | None]


def slugify(name: str) -> str:
    """Convert a human-readable resource name into a stable file slug.

    Returns
    -------
    str
        A lowercase slug containing ASCII letters, digits, periods, underscores, and
        hyphens; resource is used when the name has no slug characters.
    """
    text = ensure_unicode_text(name).strip().lower()
    text = re.sub(r"[^a-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    text = text.strip("-._")
    return text or "resource"


def yaml_scalar(value: ConfigurationValue) -> str:
    """Render a scalar for the limited YAML front matter writer.

    Returns
    -------
    str
        The scalar rendered as a YAML-compatible value.
    """
    match value:
        # ``bool`` precedes ``int`` because ``True`` matches ``int()`` too, and
        # YAML front matter must render it as ``true`` rather than ``1``.
        case bool():
            return "true" if value else "false"
        case None:
            return "null"
        case int() | float():
            return str(value)
        case _:
            return json.dumps(str(value), ensure_ascii=False)


def yaml_dump(mapping: ConfigurationMapping, indent: int = 0) -> str:
    """Render a simple YAML mapping for generated Markdown front matter.

    Returns
    -------
    str
        A block-style YAML representation of the mapping.
    """
    lines: list[str] = []
    pad = " " * indent
    for key, value in mapping.items():
        match value:
            # Guards rather than ``{}`` and ``[]`` literal patterns: a mapping
            # pattern matches any mapping regardless of size, and a sequence
            # pattern would also capture non-list sequences.
            case dict() if not value:
                lines.append(f"{pad}{key}: {{}}")
            case dict():
                lines.extend((f"{pad}{key}:", yaml_dump(value, indent + 2)))
            case list() if not value:
                lines.append(f"{pad}{key}: []")
            case list():
                lines.append(f"{pad}{key}:")
                for item in value:
                    if isinstance(item, dict):
                        lines.extend((f"{pad}  -", yaml_dump(item, indent + 4)))
                    else:
                        lines.append(f"{pad}  - {yaml_scalar(item)}")
            case _:
                lines.append(f"{pad}{key}: {yaml_scalar(value)}")
    return "\n".join(lines)


def render_markdown(frontmatter: ConfigurationMapping, body: str) -> str:
    """Render Markdown with YAML front matter and normalized body text.

    Returns
    -------
    str
        Markdown text with YAML front matter and a normalized body.
    """
    normal_body = ensure_unicode_text(body).rstrip()
    fm = yaml_dump(frontmatter)
    if normal_body:
        return f"---\n{fm}\n---\n\n{normal_body}\n"
    return f"---\n{fm}\n---\n"


def normalize_mapping_order(
    mapping: ConfigurationMapping, preferred_keys: cabc.Iterable[str]
) -> ConfigurationMapping:
    """Return a mapping ordered by preferred keys, then sorted remaining keys.

    Returns
    -------
    ConfigurationMapping
        A new mapping with present preferred keys first, then remaining keys sorted;
        entries with None values are omitted.
    """
    keys = dict.fromkeys([*preferred_keys, *sorted(mapping)])
    return {
        key: mapping[key] for key in keys if key in mapping and mapping[key] is not None
    }


def merge_dicts[T](
    base: cabc.Mapping[str, T] | None, extra: cabc.Mapping[str, T] | None
) -> dict[str, T]:
    """Merge two optional dictionaries without mutating either input.

    Returns
    -------
    dict[str, T]
        A new mapping containing entries from base followed by entries from extra.
    """
    result: dict[str, T] = {}
    if base:
        result.update(base)
    if extra:
        result.update(extra)
    return result


class MarkdownContentOptions(ManageMarkdownFileOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    body : str
        Selected resource content or identity, alongside the inherited options.
    """

    body: str


def manage_markdown_file(
    module: ConfigModule,
    path: str,
    frontmatter: ConfigurationMapping,
    **options: typ.Unpack[MarkdownContentOptions],
) -> bool:
    """Manage a single Markdown file with YAML front matter.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode and filesystem operations.
    path : str
        Markdown file path.
    frontmatter : ConfigurationMapping
        YAML front matter fields.
    body : str
        Markdown body.
    state : str
        Required options value selecting present or absent.

    Returns
    -------
    bool
        Whether the file was changed or would change in check mode.
    """
    body = options["body"]
    path = expand_path(path)
    if options["state"] == "absent":
        return remove_path(module, path, recursive=False)
    content = render_markdown(frontmatter, body)
    return write_text_if_changed(module, path, content)


class MarkdownResourceContentOptions(ManageDirectoryMarkdownResourceOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    frontmatter : ConfigurationMapping
        Selected resource content or identity, alongside the inherited options.
    """

    frontmatter: ConfigurationMapping


def manage_directory_markdown_resource(
    module: ConfigModule,
    directory: str,
    primary_filename: str,
    **options: typ.Unpack[MarkdownResourceContentOptions],
) -> ChangeSet:
    """Manage a directory-backed Markdown resource and optional extra files.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode and filesystem operations.
    directory : str
        Resource directory.
    primary_filename : str
        Filename for the primary Markdown document.
    frontmatter : ConfigurationMapping
        Primary document front matter.
    body : str
        Required options value containing the primary document body.
    state : str
        Required options value selecting present or absent.
    extra_files : dict[str, str] or None
        Optional options mapping of relative filenames to UTF-8 file contents.

    Returns
    -------
    ChangeSet
        A change set containing the resource directory and each changed managed file.
    """
    frontmatter = options["frontmatter"]
    directory = expand_path(directory)
    changes = ChangeSet()
    if options["state"] == "absent":
        changes.note(
            changed=remove_path(module, directory, recursive=True), path=directory
        )
        return changes

    if not Path(directory).is_dir():
        if module.check_mode:
            changes.note(changed=True, path=directory)
        else:
            ensure_directory(directory)
            changes.note(changed=True, path=directory)

    primary_path = str(Path(directory) / primary_filename)
    changed = manage_markdown_file(
        module, primary_path, frontmatter, body=options["body"], state="present"
    )
    changes.note(changed=changed, path=primary_path)

    options["extra_files"] = options.get("extra_files") or {}
    for relative_path, content in sorted((options.get("extra_files") or {}).items()):
        target_path = str(Path(directory) / relative_path)
        changed = write_text_if_changed(
            module, target_path, ensure_unicode_text(content)
        )
        changes.note(changed=changed, path=target_path)

    return changes


def _resolve_executable_path(executable: str) -> str:
    """Resolve an executable path before checking platform permissions.

    Returns
    -------
    str
        The expanded executable path.

    Raises
    ------
    ValueError
        If the path is empty or does not exist.
    """
    if not executable:
        msg = "agent_executable is required"
        raise ValueError(msg)
    resolved = expand_path(executable)
    if not Path(resolved).exists():
        msg = f"Executable not found: {resolved}"
        raise ValueError(msg)
    return resolved


def validate_executable(executable: str, *, validate: bool) -> None:
    """Validate an executable path without an Ansible module.

    Parameters
    ----------
    executable : str
        Executable path supplied by the operator.
    validate : bool
        When ``False`` the check is skipped and the helper is a no-op. The
        helper returns without raising when validation is off, when the path
        exists and is executable, or when ``os.access`` treats the platform's
        executability model as not applicable.

    Raises
    ------
    ValueError
        If validation is on and the executable is empty, missing, or present
        without the execute bit.
    """
    if not validate:
        return
    resolved = _resolve_executable_path(executable)
    if os.name != "nt" and not os.access(resolved, os.X_OK):
        msg = f"Path is not executable: {resolved}"
        raise ValueError(msg)
