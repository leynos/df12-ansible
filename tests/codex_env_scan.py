"""Find writers of Codex's environment variables in an ``ansible`` tree.

Test support for ``test_codex_env_writers``. Task files are parsed, with role
defaults, role variables, task ``vars`` and literal loops substituted into each
task and its module arguments;
templates, copied files and plugin code are read as text.

The scan is a guard against the usual forms of writing the table, not a proof
that nothing writes it: a name built at run time, or a form not listed here,
passes.
"""

from __future__ import annotations

import re
import typing as typ

import yaml

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

_CONFIG: typ.Final = re.compile(r"(\.codex/|CODEX_HOME\S*/)config\.toml")
_ENV_TEXT: typ.Final = re.compile(
    r"^\s*\[\s*env\s*[\].]|^\s*env(\.[\w{} ]+)?\s*=|shell_environment_policy",
    re.MULTILINE,
)
# An assignment or ``setdefault`` of ``env`` on any name at all, the
# dotted-key form ``document["env", name] = value`` included.
_ENV_CODE: typ.Final = re.compile(
    r"""[\w\])]\s*\[\s*["']env["']\s*(?:,[^\]=]*)?\]\s*=(?!=)"""
    r"""|\.setdefault\(\s*["']env["']|["']\[env\]"""
)
# Plugins that may match, each for a stated reason. A Claude or MCP writer that
# needs an ``env`` mapping of its own is added here with why it is not Codex's.
_LEGITIMATE_CODE: typ.Final = {
    "ansible_collections/df12/agent_configs/plugins/modules/codex_cli_env.py": (
        "the one writer: it removes the table and reports it"
    ),
}
_ENV_KEY_TEXT: typ.Final = re.compile(
    r"""\bkey:\s*["']?env(\.|["']|\s*$)|\[env\]""", re.MULTILINE
)
_REFERENCE: typ.Final = re.compile(r"\{\{\s*([\w.]+)[^{}]*\}\}")
_CONTENT: typ.Final = ("line", "block", "content", "replace")


def scanned_files(root: Path) -> list[Path]:
    """Return the files under *root* that can change a managed host.

    Returns
    -------
    list[Path]
        Every file outside test trees and vaults.
    """
    skipped = {"molecule", "tests", "vault", "__pycache__"}
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and not skipped & set(path.relative_to(root).parts)
        and "vault" not in path.name
    )


def code_offenders(root: Path) -> list[str]:
    """Return plugins, outside the legitimate list, that build the table.

    Returns
    -------
    list[str]
        The offending files.
    """
    return [
        str(path)
        for path in scanned_files(root)
        if path.suffix == ".py"
        and "plugins" in path.parts
        and path.relative_to(root).as_posix() not in _LEGITIMATE_CODE
        and _ENV_CODE.search(path.read_text(encoding="utf-8"))
    ]


def text_offenders(root: Path) -> list[str]:
    """Return list entries whose raw text writes the table to a Codex file.

    Returns
    -------
    list[str]
        The offending files.
    """
    suffixes = {".yml", ".yaml", ".j2", ".toml", ".sh"}
    return [
        str(path)
        for path in scanned_files(root)
        if path.suffix in suffixes
        for block in re.split(r"(?m)^\s*(?=- )", path.read_text(encoding="utf-8"))
        if _CONFIG.search(block)
        and _ENV_KEY_TEXT.search(block)
        and "state: absent" not in block
    ]


def task_offenders(root: Path) -> list[str]:
    """Return tasks and settings entries that write Codex's variables.

    Returns
    -------
    list[str]
        One ``file: target`` line per offending mapping.
    """
    offenders = []
    for path in scanned_files(root):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        role = path.parent.parent
        for node, variables in _scoped(_parse(path), _role_variables(role)):
            offenders.extend(
                f"{path}: {reason}" for reason in _reasons(node, variables, role)
            )
    return offenders


class _Loader(yaml.SafeLoader):
    """Read Ansible's own tags, such as ``!vault``, as plain nothing."""


_Loader.add_multi_constructor("!", lambda *_args: None)


def _parse(path: Path) -> object:
    """Read one YAML file with the safe loader, Ansible tags included.

    Returns
    -------
    object
        The parsed document.
    """
    text = path.read_text(encoding="utf-8")
    return yaml.load(text, _Loader)  # ruff: ignore[unsafe-yaml-load] - A SafeLoader.


def _role_variables(role: Path) -> dict[str, object]:
    """Return the role's defaults and variables.

    Returns
    -------
    dict[str, object]
        Variable names and their unrendered values.
    """
    variables: dict[str, object] = {}
    for name in ("defaults/main.yml", "vars/main.yml"):
        if (path := role / name).is_file():
            variables |= typ.cast("dict[str, object]", _parse(path) or {})
    return variables


def _render(value: object, variables: dict[str, object]) -> str:
    """Substitute the variables whose values are known.

    Returns
    -------
    str
        The text, with unknown references left as written.
    """

    def known(match: re.Match[str]) -> str:
        """Look up one dotted reference.

        Returns
        -------
        str
            The value, or the reference itself.
        """
        found: object = variables
        for part in match[1].split("."):
            if not isinstance(found, dict) or part not in found:
                return match[0]
            found = found[part]
        return str(found)

    text = str(value)
    for _ in range(4):
        text = _REFERENCE.sub(known, text)
    return text


def _items(task: dict[str, typ.Any], variables: dict[str, object]) -> list[object]:
    """Return a task's loop items when they can be read.

    Returns
    -------
    list[object]
        The literal or role-variable items, or a single empty one.
    """
    loop = task.get("loop", task.get("with_items"))
    if isinstance(loop, str) and (match := _REFERENCE.fullmatch(loop.strip())):
        loop = variables.get(match[1])
    return loop if isinstance(loop, list) and loop else [None]


def _scoped(
    node: object, scope: dict[str, object]
) -> cabc.Iterator[tuple[dict[str, typ.Any], dict[str, object]]]:
    """Yield every mapping with the variables and loop item that reach it.

    A task's ``vars`` and loop item apply to its module arguments too, so they
    are carried down.

    Yields
    ------
    tuple[dict[str, Any], dict[str, object]]
        A mapping and its variables, once per loop item.
    """
    if isinstance(node, list):
        for child in node:
            yield from _scoped(child, scope)
    if not isinstance(node, dict):
        return
    mapping = typ.cast("dict[str, typ.Any]", node)
    own = scope | (mapping.get("vars") or {})
    for item in _items(mapping, own):
        local = own if item is None else own | {"item": item}
        yield mapping, local
        for child in mapping.values():
            yield from _scoped(child, local)


def _reasons(
    node: dict[str, typ.Any], variables: dict[str, object], role: Path
) -> cabc.Iterator[str]:
    """Yield why a mapping writes Codex's variables, if it does.

    Yields
    ------
    str
        The offending target.
    """
    if _sets_key(node, variables):
        yield _render(node.get("key"), variables)
    for name, arguments in node.items():
        if _writes_text(str(name).rsplit(".", 1)[-1], arguments, variables, role):
            yield f"{name}: {arguments}"


def _sets_key(node: dict[str, typ.Any], variables: dict[str, object]) -> bool:
    """Report a ``path`` and ``key`` pair that writes a variable.

    This covers ``toml_file`` arguments and entries of settings lists alike.

    Returns
    -------
    bool
        Whether the pair targets the table, or a key that cannot be told.
    """
    if "key" not in node or node.get("state") == "absent":
        return False
    if not _CONFIG.search(_render(node.get("path"), variables)):
        return False
    key = _render(node["key"], variables)
    first = key.split(".", maxsplit=1)[0]
    return first in {"env", "shell_environment_policy"} or "{{" in first


def _writes_text(
    module: str, arguments: object, variables: dict[str, object], role: Path
) -> bool:
    """Report a text-writing task that puts variables in a Codex file.

    Returns
    -------
    bool
        Whether the task's target is a Codex file and its payload sets them,
        or cannot be read.
    """
    if module in {"shell", "command", "raw"}:
        text = _render(arguments, variables)
        return bool(_CONFIG.search(text)) and "env" in text
    writers = {"lineinfile", "blockinfile", "replace", "copy", "template", "ini_file"}
    if module not in writers or not isinstance(arguments, dict):
        return False
    target = " ".join(
        _render(arguments[name], variables)
        for name in ("path", "dest", "file")
        if name in arguments
    )
    if not _CONFIG.search(target) or arguments.get("state") == "absent":
        return False
    if module == "ini_file":
        section = _render(arguments.get("section"), variables)
        return section.startswith(("env", "shell_environment_policy", "{{"))
    payload = [_render(arguments[n], variables) for n in _CONTENT if n in arguments]
    if "src" in arguments:
        source = _render(arguments["src"], variables)
        folder = "templates" if module == "template" else "files"
        path = role / folder / source
        if not path.is_file():
            return True
        payload.append(path.read_text(encoding="utf-8"))
    return any(_ENV_TEXT.search(text) for text in payload)
