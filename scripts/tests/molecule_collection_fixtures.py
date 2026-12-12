"""Install a collection on disk, read it, and stand in for the loader.

The production modules under :mod:`molecule_collection_record` and
:mod:`molecule_plugin_provenance` are exercised through a real installation
written to a temporary directory, so what is read back is a collection's own
``MANIFEST.json`` rather than a fixture describing one. The loader half is the
exception: ``ansible-core`` is deliberately absent from the scripts test
environment, so the probe's question is answered by a stand-in module installed
into :data:`sys.modules` for the duration of a test.

Keeping both here separates *building* the thing under study from *asserting*
about it, which is what lets the test modules stay within the module-length
ceiling without either concern losing its documentation. The ceiling binds
across the collection test modules, so the two things the reading module and
the probing module both need — the read that turns roots into a record, and the
binding that hands a stand-in loader to a test's own patcher — live here rather
than being written twice.

The same ceiling applies inside this module. Wiring the stand-in into the four
dotted names a probe imports is a piece of work in its own right, so it sits in
:func:`_module_tree` rather than at the end of :func:`_fake_ansible`, which is
then left describing only what the probe will be answered with.
"""

from __future__ import annotations

import json
import sys
import types
import typing as typ

import molecule_collection_record as collections

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    import pytest

MANIFEST: typ.Final = "MANIFEST.json"


def install_collection(
    parent: Path,
    *,
    version: str | None = "1.20.1",
    with_plugin: bool = True,
    manifest: str | None = None,
) -> Path:
    """Install a minimal collection the way Galaxy does, and return its root.

    Parameters
    ----------
    parent
        The directory to install under; the collection is written beneath an
        ``ansible_collections`` directory inside it.
    version
        The version its manifest declares, or ``None`` to declare none.
    with_plugin
        Whether the collection ships the Podman connection plugin.
    manifest
        Manifest text written verbatim, for the cases that must not parse.

    Returns
    -------
    Path
        The ``ansible_collections`` directory written under `parent`, which is
        the directory an Ansible collection path entry names.
    """
    root = parent / collections.COLLECTIONS_DIRECTORY
    collection = root / collections.COLLECTION_NAMESPACE / collections.COLLECTION_NAME
    collection.mkdir(parents=True, exist_ok=True)
    if manifest is None:
        body: dict[str, object] = (
            {"collection_info": {"version": version}} if version else {}
        )
        manifest = json.dumps(body)
    (collection / MANIFEST).write_text(manifest, encoding="utf-8")
    if with_plugin:
        plugin = collection / collections.CONNECTION_PLUGIN
        plugin.parent.mkdir(parents=True, exist_ok=True)
        plugin.write_text("# placeholder\n", encoding="utf-8")
    return root


def resolved_plugin_under(root: Path) -> Path:
    """Return where the connection plugin would sit under a collection root.

    Parameters
    ----------
    root
        A directory naming an ``ansible_collections`` directory.

    Returns
    -------
    Path
        The plugin's own path beneath `root`, which is the path the loader
        reports for a copy it resolved.
    """
    return (
        root
        / collections.COLLECTION_NAMESPACE
        / collections.COLLECTION_NAME
        / collections.CONNECTION_PLUGIN
    )


def _module_tree(
    connection_loader: object,
    init_plugin_loader: cabc.Callable[..., None],
    collection_config: type,
) -> dict[str, types.ModuleType]:
    """Assemble the tree of modules the probe's own imports walk.

    Parameters
    ----------
    connection_loader
        The object the probe finds at ``connection_loader``.
    init_plugin_loader
        The callable the probe finds beside it.
    collection_config
        The class the probe finds at ``AnsibleCollectionConfig``.

    Returns
    -------
    dict[str, types.ModuleType]
        The modules to place in `sys.modules`, keyed by the dotted name each is
        imported under.

    Notes
    -----
    The attributes go on through a checked cast: a module object is mutable at
    runtime, but its attributes are not typed.
    """
    loader = typ.cast("typ.Any", types.ModuleType("ansible.plugins.loader"))
    loader.connection_loader = connection_loader
    loader.init_plugin_loader = init_plugin_loader
    plugins = typ.cast("typ.Any", types.ModuleType("ansible.plugins"))
    plugins.loader = loader
    collection_loader = typ.cast(
        "typ.Any", types.ModuleType("ansible.utils.collection_loader")
    )
    collection_loader.AnsibleCollectionConfig = collection_config
    utils = typ.cast("typ.Any", types.ModuleType("ansible.utils"))
    utils.collection_loader = collection_loader
    ansible = typ.cast("typ.Any", types.ModuleType("ansible"))
    ansible.plugins = plugins
    ansible.utils = utils
    return {
        "ansible": ansible,
        "ansible.plugins": plugins,
        "ansible.plugins.loader": loader,
        "ansible.utils": utils,
        "ansible.utils.collection_loader": collection_loader,
    }


def _fake_ansible(
    resolved: Path | None,
    *,
    already_configured: bool,
    calls: list[list[str]],
) -> dict[str, types.ModuleType]:
    """Build a stand-in Ansible whose loader answers with one fixed path.

    Parameters
    ----------
    resolved
        The path the loader will report, or ``None`` for an unresolved plugin.
    already_configured
        Whether the process already holds a collection finder, which decides
        whether this probe is allowed to configure one.
    calls
        Collects the collection paths the probe configured the loader with, so
        a test can see whether it substituted its own roots.

    Returns
    -------
    dict[str, types.ModuleType]
        The modules to place in `sys.modules`.
    """

    class _Context:
        """Carry the one attribute the probe reads off a resolution."""

        plugin_resolved_path = None if resolved is None else str(resolved)

    class _ConnectionLoader:
        """Answer the probe's question, and no other question."""

        @staticmethod
        def find_plugin_with_context(name: str) -> _Context:
            """Resolve the plugin by its full name, as Ansible is asked for it.

            Returns
            -------
            _Context
                A resolution whose path is the one this stand-in was built with.

            Raises
            ------
            AssertionError
                If asked for any other name, because a probe that asked
                differently would be asking a question this stand-in cannot
                answer for, and the test would silently pass on a wrong lookup.
            """
            if name != collections.LOADED_PLUGIN:
                message = f"the loader must be asked by name, not {name!r}"
                raise AssertionError(message)
            return _Context()

    class _CollectionConfig:
        """Stand in for a process that may already hold a collection finder."""

        collection_finder = object() if already_configured else None

    def _init(*, prefix_collections_path: cabc.Sequence[str] = ()) -> None:
        """Stand in for Ansible's own ``init_plugin_loader``.

        It records the roots for the tests to assert on, and installs a finder
        because Ansible does: configuring the loader runs the finder's own
        ``_install``, which sets ``AnsibleCollectionConfig.collection_finder``.
        A stand-in that recorded only would leave every probe unaskable.
        """
        calls.append(list(prefix_collections_path))
        _CollectionConfig.collection_finder = object()

    return _module_tree(_ConnectionLoader(), _init, _CollectionConfig)


def install_fake_ansible(
    monkeypatch: pytest.MonkeyPatch,
    resolved: Path | None,
    *,
    already_configured: bool = False,
) -> list[list[str]]:
    """Replace any real Ansible with a loader the calling test controls.

    Parameters
    ----------
    monkeypatch
        The test's patcher, which restores `sys.modules` afterwards.
    resolved
        The path the loader will report, or ``None`` for an unresolvable
        plugin.
    already_configured
        Whether the process already holds a collection finder.

    Returns
    -------
    list[list[str]]
        Collects the collection paths the probe configured the loader with, so
        a test can see whether it substituted its own roots. Grows as the probe
        is called.
    """
    calls: list[list[str]] = []
    for name, module in _fake_ansible(
        resolved, already_configured=already_configured, calls=calls
    ).items():
        monkeypatch.setitem(sys.modules, name, module)
    return calls


def read(roots: cabc.Sequence[Path]) -> collections.CollectionRecord:
    """Read the connection plugin's collection from the given roots.

    The read is a query and configures nothing, so a caller that wants the
    loader's own answer calls :func:`collections.configure_loader` with the
    same roots first, or takes :func:`read_configured` instead.

    Parameters
    ----------
    roots
        The collection roots to search, in resolution order.

    Returns
    -------
    collections.CollectionRecord
        The record the read reports.
    """
    return collections.read_collection(
        roots,
        collections.COLLECTION_NAMESPACE,
        collections.COLLECTION_NAME,
    )


def read_configured(roots: cabc.Sequence[Path]) -> collections.CollectionRecord:
    """Configure the loader with these roots, then read the collection.

    Parameters
    ----------
    roots
        The collection roots to search, in resolution order.

    Returns
    -------
    collections.CollectionRecord
        The record the read reports, with the loader asked against the roots
        this process was configured with.
    """
    collections.configure_loader(roots)
    return read(roots)


def loader_installer(
    monkeypatch: pytest.MonkeyPatch,
) -> cabc.Callable[..., list[list[str]]]:
    """Bind a stand-in loader's installer to one test's patcher.

    Both collection test modules need the same stand-in, and neither may
    configure anything for the other, so the binding is built here and each
    module exposes it to pytest as its own thin fixture. Keeping the fixture
    itself out of this module is deliberate: an autouse fixture defined here
    would be registered wherever this module is imported for any helper at
    all, including modules that want the real Ansible.

    Parameters
    ----------
    monkeypatch
        The test's patcher, which restores `sys.modules` afterwards.

    Returns
    -------
    cabc.Callable
        A callable installing a stand-in loader for one resolved path,
        returning the list of collection paths the probe configured it with.
    """

    def _install_fake(
        resolved: Path | None, *, already_configured: bool = False
    ) -> list[list[str]]:
        """Install one stand-in loader, bound to this test's patcher.

        Returns
        -------
        list[list[str]]
            The list the probe's configured collection paths accumulate into.
        """
        return install_fake_ansible(
            monkeypatch, resolved, already_configured=already_configured
        )

    return _install_fake
