"""Tests that the recovery script reaches the file system through one adapter.

``Environment.files`` is the port for every file operation, as ``runner`` is for
commands. The first tests replace it and watch what arrives; the last keeps the
other modules from going round it.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
import typing as typ

import pytest
from journald_flush_recovery_support import (
    SCRIPT_DIRECTORY,
    FakeHost,
    load_script,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

SCRIPT = load_script()
HOST_MODULE = importlib.import_module("journald_flush_host")
POLICY = SCRIPT.Policy(max_runtime=512 * 1024 * 1024, oversize="refuse", backoff=3600)
FILE_METHODS = frozenset({
    "exists",
    "glob",
    "is_dir",
    "is_file",
    "mkdir",
    "open",
    "read_text",
    "stat",
    "unlink",
    "write_text",
})


def _recording(seen: list[tuple[str, str]], *, read_only: bool = False) -> object:
    """Build the host's file adapter, noting each operation in *seen*.

    Returns
    -------
    object
        A ``Files`` that refuses writes when *read_only*.
    """
    real = HOST_MODULE.Files()

    def noting(name: str) -> cabc.Callable[..., object]:
        """Wrap one operation of the real adapter."""
        operation = getattr(real, name)

        def call(path: Path, *arguments: str) -> object:
            """Note the operation, then perform or refuse it."""
            seen.append((name, path.name))
            if read_only and name == "write_text":
                message = "read-only"
                raise PermissionError(message)
            return operation(path, *arguments)

        return call

    return HOST_MODULE.Files(**{
        field.name: noting(field.name) for field in dataclasses.fields(real)
    })


def _run(host: FakeHost, files: object) -> int:
    """Run the script against *host* with *files* as its adapter."""
    environment = typ.cast("typ.Any", host.environment(SCRIPT))
    environment = dataclasses.replace(environment, files=files)
    return SCRIPT.run(environment, POLICY)


def test_a_check_and_a_flush_go_through_the_adapter(tmp_path: Path) -> None:
    """Reads, listings, sizes and stamp removal all arrive at the adapter.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.
    """
    host = FakeHost(root=tmp_path)
    host.stick()
    host.settle()
    seen: list[tuple[str, str]] = []

    assert _run(host, _recording(seen)) == 0, "the flush worked"

    expected = {
        ("exists", "flushed"),
        ("exists", "waiting"),
        ("is_dir", "journal"),
        ("read_text", "machine-id"),
        ("read_text", "failed"),
        ("read_text", "room"),
        ("find", host.machine_id),
        ("size", "system.journal"),
        ("remove", "room"),
    }
    assert expected <= set(seen), f"missing: {expected - set(seen)}"


def test_a_refused_write_is_a_failure_and_nothing_is_written(tmp_path: Path) -> None:
    """No stamp reaches the tree by any way round the adapter.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.
    """
    host = FakeHost(root=tmp_path)
    host.stick()
    seen: list[tuple[str, str]] = []

    assert _run(host, _recording(seen, read_only=True)) == 1, "no stamp can be written"

    assert ("write_text", "room") in seen, "the write went to the adapter"
    assert not host.state.exists(), "and nothing was written another way"


@pytest.mark.parametrize(
    "module",
    sorted(
        path.name
        for path in SCRIPT_DIRECTORY.glob("journald_flush_*.py")
        if path.name != "journald_flush_host.py"
    ),
)
def test_only_the_host_module_touches_files(module: str) -> None:
    """A file method called on anything but ``files`` goes round the adapter.

    Parameters
    ----------
    module : str
        The file name of one of the script's modules.
    """
    source = (SCRIPT_DIRECTORY / module).read_text(encoding="utf-8")
    direct = [
        f"line {node.lineno}: {ast.unparse(node.func)}"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in FILE_METHODS
        and not ast.unparse(node.func.value).endswith("files")
    ]

    assert direct == [], f"{module} reaches files directly: {direct}"
