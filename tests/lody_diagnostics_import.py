"""Import the Lody diagnostic modules from the role's ``files`` tree.

The role ships extensionless launchers beside private ``.py`` helpers, and the
helpers import one another by bare module name because installation puts them
all in one directory. Tests reproduce that layout without copying files: the
role's ``files`` directory is placed first on ``sys.path`` for the import, and
any earlier copy of a requested module is discarded so each test observes a
fresh module object rather than one a previous test mutated.
"""

import importlib
import sys
import types
from pathlib import Path

FILES = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files"
)


def load(*names: str) -> dict[str, types.ModuleType]:
    """Import role modules together under the installed layout.

    Parameters
    ----------
    *names : str
        Bare module names, such as ``lody_session_tree_cli``, to import.

    Returns
    -------
    dict[str, types.ModuleType]
        The freshly imported modules keyed by the requested names. Modules the
        requested ones import are the same objects, so patching either side is
        visible to both.
    """
    entry = str(FILES)
    sys.path.insert(0, entry)
    try:
        _purge_role_modules()
        return {name: importlib.import_module(name) for name in names}
    finally:
        # The insertion above is the first occurrence, so removing it leaves a
        # pre-existing identical entry untouched.
        sys.path.remove(entry)


def _purge_role_modules() -> None:
    """Drop every cached role module, so its sibling references are rebuilt."""
    for name, module in list(sys.modules.items()):
        filename = getattr(module, "__file__", None)
        if filename and Path(filename).resolve().parent == FILES:
            sys.modules.pop(name, None)


def module_directory(module: types.ModuleType) -> Path:
    """Return the installed directory a loaded role module lives in.

    Parameters
    ----------
    module : types.ModuleType
        Module returned by :func:`load`.

    Returns
    -------
    Path
        The resolved directory holding the module's source file.

    Raises
    ------
    TypeError
        The module carries no source file.
    """
    filename = getattr(module, "__file__", None)
    if not isinstance(filename, str):
        message = "a loaded role module must have a source file"
        raise TypeError(message)
    return Path(filename).resolve().parent
