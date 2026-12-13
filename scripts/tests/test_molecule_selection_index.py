"""Reading the repository fails loudly; it never becomes an empty answer.

A file the graph cannot read could hide a dependency, so every reader raises an
error that names the file, and the caller runs the whole suite. Packaged
``module_utils`` imports resolve to the package that holds the module.
"""

from __future__ import annotations

from pathlib import Path

import molecule_selection_graph as graph_module
import molecule_selection_index as index
import molecule_selection_python as python
import pytest
from molecule_selection_repo import makefile, role, write

USER = "ansible/ansible_collections/df12/workstation/roles/user"
MODULES = "ansible/ansible_collections/acme/tools/plugins"
UTILS = f"{MODULES}/module_utils"
IMPORT = "from ansible_collections.acme.tools.plugins.module_utils{tail} import x\n"


def test_an_undecodable_file_raises_and_names_the_file(tmp_path: Path) -> None:
    """A file that is not UTF-8 is an error, not an empty string."""
    path = tmp_path / "blob.yml"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(index.ReadError, match=r"blob\.yml"):
        index.read_text(path)


def test_a_missing_file_raises_and_names_the_file(tmp_path: Path) -> None:
    """An unreadable path is an error, not an empty string."""
    with pytest.raises(index.ReadError, match=r"absent\.yml"):
        index.read_text(tmp_path / "absent.yml")


def test_invalid_yaml_raises_and_names_the_file(tmp_path: Path) -> None:
    """A YAML syntax error is an error, not an empty document list."""
    write(tmp_path, "broken.yml", "key: [unclosed\n")
    with pytest.raises(index.ReadError, match=r"invalid YAML in .*broken\.yml"):
        index.yaml_documents(tmp_path / "broken.yml")


def test_a_python_syntax_error_raises_and_names_the_file(tmp_path: Path) -> None:
    """A sibling module that does not parse is an error, not an unclaimed file."""
    write(tmp_path, "tests/helper.py", "def (:\n")
    write(tmp_path, "tests/test_it.py", "import helper\n")
    with pytest.raises(index.ReadError, match=r"invalid Python in .*helper\.py"):
        python.test_prefixes(tmp_path, ["tests/test_it.py"])


def test_a_filter_plugin_that_cannot_be_read_raises(tmp_path: Path) -> None:
    """An unreadable plugin stops the index rather than hiding its filters."""
    path = tmp_path / f"{MODULES}/filter/f.py"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(index.ReadError, match=r"f\.py"):
        index.filter_index(tmp_path)


def test_a_cache_directory_is_not_scanned(tmp_path: Path) -> None:
    """Interpreter caches are binary and untracked, so they are skipped."""
    write(tmp_path, "pkg/mod.py", "x = 1\n")
    cache = tmp_path / "pkg/__pycache__/mod.cpython-312.pyc"
    cache.parent.mkdir()
    cache.write_bytes(b"\xcb\x00")
    assert index.files_under(tmp_path, "pkg") == [tmp_path / "pkg/mod.py"], (
        "only the source is listed"
    )


@pytest.mark.parametrize(
    ("files", "tail", "expected"),
    [
        (["helper.py"], ".helper", {"helper.py"}),
        (
            ["package/helper.py", "package/__init__.py"],
            ".package.helper",
            {"package/helper.py", "package/__init__.py"},
        ),
        (["package/helper.py"], ".package", {"package"}),
        (["other.py"], ".missing", set()),
    ],
)
def test_module_utils_imports_resolve_the_full_dotted_path(
    tmp_path: Path, files: list[str], tail: str, expected: set[str]
) -> None:
    """A packaged import reaches its module file and the package that holds it."""
    for name in files:
        write(tmp_path, f"{UTILS}/{name}", "x = 1\n")
    write(tmp_path, "mod.py", IMPORT.format(tail=tail))
    found = python.python_dependencies(tmp_path, tmp_path / "mod.py")
    assert found == {f"{UTILS}/{name}" for name in expected}, (
        f"{tail} resolves to {expected}"
    )


def _repo_with_broken_file(tmp_path: Path, relative: str, content: bytes) -> Path:
    """Return a one-scenario repository whose scenario owns an unreadable file."""
    role(tmp_path, USER)
    makefile(tmp_path, {"user-rocky10": (USER, "rocky10")})
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return tmp_path


@pytest.mark.parametrize(
    ("relative", "content", "cause"),
    [
        (f"{USER}/molecule/rocky10/prepare.yml", b"a: [oops\n", "invalid YAML"),
        (f"{USER}/files/blob.bin", b"\xff\xfe\x00", "cannot read"),
    ],
)
def test_an_unreadable_owned_file_fails_the_graph_naming_it(
    tmp_path: Path, relative: str, content: bytes, cause: str
) -> None:
    """The graph raises with the file and cause instead of omitting references."""
    repo = _repo_with_broken_file(tmp_path, relative, content)
    with pytest.raises(graph_module.GraphError, match=cause) as caught:
        graph_module.build_graph(repo)
    assert relative in str(caught.value), "the message names the file"
