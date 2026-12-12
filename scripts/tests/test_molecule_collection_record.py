"""Contract tests for reading an installed collection from the collection path.

The record exists so two gate runs can be shown to have executed the same
tools. These tests pin the parts that can silently go wrong: which root answers
for the collection when several are searched, what the record does when it is
not found at all, and what it claims about the plugin's provenance.

Deciding which roots are searched at all is a separate subject with its own
module, :mod:`test_molecule_collection_path`; it is pure path normalization,
while everything here reads a real installation off disk.

The two plugin facts are pinned apart from each other on purpose. A copy on the
collection path shipping the plugin says the fast path was *available*
somewhere; only the loader's own resolution says which copy would be *used*, and
therefore whether the recorded version describes the plugin this run loaded. A
test that let one stand in for the other would pass while the record claimed a
provenance it never established.

The resolution is pinned against the copy the version came from rather than
against the collection path as a whole. A copy the loader did not choose is
still on the path, so "somewhere on the path" would read as provenance for any
version any searched root declared.

The loader's own answer has a module of its own, because it is asked by
:mod:`molecule_plugin_provenance` and pinned by
:mod:`test_molecule_plugin_provenance`. What is left here is what the read
reports about the installation it walked: which root answered, what version it
declares, what it ships, and how the read fails when the copy cannot be
examined.
"""

from __future__ import annotations

import json
import os
import typing as typ
from pathlib import Path

import molecule_collection_record as collections
import pytest
from molecule_collection_fixtures import install_collection as _install
from molecule_collection_fixtures import (
    loader_installer,
    read,
    read_configured,
)
from molecule_collection_fixtures import (
    resolved_plugin_under as _resolved_under,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_MANIFEST: typ.Final = "MANIFEST.json"


@pytest.fixture(autouse=True)
def fake_ansible(
    monkeypatch: pytest.MonkeyPatch,
) -> cabc.Callable[..., list[list[str]]]:
    """Replace any real Ansible with a loader this test controls.

    Autouse because every test here reads a collection, and the probe asks the
    loader as part of that read. Without the stand-in the probe would import
    whatever Ansible the host happens to have, and the tests would then depend
    on the developer's own machine.

    Returns
    -------
    cabc.Callable
        A callable installing a stand-in loader for one resolved path, returning
        the list of collection paths the probe configured it with.
    """
    return loader_installer(monkeypatch)


class UnreadableCase(typ.NamedTuple):
    """One way a collection on the path can fail to be read.

    The fields mirror the arguments `_install` takes, so a case naming a
    manifest is checked against the helper's signature rather than splatted
    from an opaque mapping.
    """

    installed: bool
    version: str | None = None
    manifest: str | None = None
    message: str = "is not installed"


# The three ways a lookup can fail to answer, which are exactly the ones the
# record must refuse to paper over. Held as module state because a `pytest.param`
# call may not appear in a default argument.
_UNREADABLE = (
    pytest.param(UnreadableCase(installed=False), id="absent"),
    pytest.param(UnreadableCase(installed=True, message="no version"), id="no-version"),
    pytest.param(
        UnreadableCase(
            installed=True, version="1.20.1", manifest="{not json", message="not JSON"
        ),
        id="not-json",
    ),
)


class TestReadCollection:
    """The first root that holds the collection answers for all of them."""

    def test_the_first_holding_root_answers_and_is_recorded_by_position(
        self, tmp_path: Path
    ) -> None:
        """An earlier root wins, and only its position is kept, not the directory."""
        first = _install(tmp_path / "first", version="0.9.0")
        empty = tmp_path / "empty"
        empty.mkdir()
        second = _install(tmp_path / "second", version="1.20.1")

        found = read_configured([first, empty, second])

        assert found.version == "0.9.0", (
            "the first root holding the collection must answer"
        )
        assert found.source_index == 0, (
            "the answering root must be recorded by position"
        )
        assert str(tmp_path) not in json.dumps(found._asdict()), (
            "no directory may reach the record"
        )

    def test_the_source_index_counts_every_root_searched(self, tmp_path: Path) -> None:
        """An empty root in front must shift the position, not be skipped over."""
        empty = tmp_path / "empty"
        empty.mkdir()
        installed = _install(tmp_path / "second", version="1.20.1")

        found = read_configured([empty, installed])

        assert found.source_index == 1, "the source index must count the roots searched"

    def test_plugin_availability_is_recorded_as_a_boolean(self, tmp_path: Path) -> None:
        """Availability is a boolean, never the path the plugin was found at."""
        installed = _install(tmp_path / "root", with_plugin=False)

        found = read_configured([installed])

        assert found.has_connection_plugin is False, (
            "a collection without the plugin must record False"
        )

    def test_availability_is_not_read_as_provenance(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """A copy shipping the plugin does not make it the copy that loads.

        Both copies are searched, which is the hard case: a probe that only
        asked whether the answer lay *somewhere* on the search path would report
        provenance here, because the copy the loader chose is on that path too.
        """
        root = _install(tmp_path / "recorded")
        elsewhere = _install(tmp_path / "other")
        fake_ansible(_resolved_under(elsewhere))

        found = read_configured([root, elsewhere])

        assert found.has_connection_plugin is True, (
            "the recorded copy does ship the plugin, so it was available"
        )
        assert found.loaded_plugin_from_recorded_collection is False, (
            "a resolution onto another searched copy must not be recorded as "
            "provenance for this copy's version"
        )

    @pytest.mark.parametrize("case", _UNREADABLE)
    def test_an_unreadable_collection_fails_the_step(
        self, tmp_path: Path, case: UnreadableCase
    ) -> None:
        """Each of these makes every later comparison meaningless, so each fails."""
        roots = [tmp_path]
        if case.installed:
            roots = [
                _install(tmp_path / "r", version=case.version, manifest=case.manifest)
            ]

        with pytest.raises(collections.CollectionRecordError, match=case.message):
            read(roots)


class TestUnreadableCopy:
    """A copy this process may not examine is a failure, not an absent copy.

    ``Path.is_file`` answers ``False`` for every ``OSError``, so an unreadable
    collection would be walked past as though it were not installed and the
    record would name whatever answered further along the path.
    """

    @pytest.fixture(name="unexamined")
    def unexamined_fixture(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> cabc.Callable[[Path], None]:
        """Return a callable making one path refuse to be examined.

        A path is refused through ``Path.stat`` rather than by its mode bits,
        so the case holds whether or not the suite runs as root — root is not
        stopped by an unreadable directory.

        Returns
        -------
        cabc.Callable[[Path], None]
            Called with the path to refuse; every other path is examined by the
            real :meth:`Path.stat`.
        """
        # The refused path is held in a list because the stand-in is built
        # before the test names one, and a closure over a rebindable name
        # would freeze the wrong value.
        refused: list[Path] = []
        examined = Path.stat

        def _refuse(candidate: Path, **kwargs: object) -> os.stat_result:
            """Refuse to examine the named path, and examine the rest normally."""
            if candidate == refused[0]:
                message = f"{candidate} is not examinable"
                raise PermissionError(message)
            return typ.cast("typ.Any", examined)(candidate, **kwargs)

        monkeypatch.setattr(Path, "stat", _refuse)
        return refused.append

    def test_a_manifest_that_cannot_be_examined_is_a_declared_failure(
        self, tmp_path: Path, unexamined: cabc.Callable[[Path], None]
    ) -> None:
        """A probe that cannot look must say so, not report nothing there."""
        installed = _install(tmp_path / "recorded")
        collection = installed / collections.COLLECTION_NAMESPACE
        unexamined(collection / collections.COLLECTION_NAME / _MANIFEST)

        with pytest.raises(collections.CollectionRecordError, match="examined"):
            read([installed])

    def test_a_manifest_that_cannot_be_read_is_a_declared_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A read failure is a failure to read, not a manifest with no version."""
        root = _install(tmp_path / "recorded")

        def _refuse(*_args: object, **_kwargs: object) -> str:
            """Refuse the read the way an unreadable file does."""
            message = "read refused"
            raise PermissionError(message)

        monkeypatch.setattr(Path, "read_text", _refuse)

        with pytest.raises(
            collections.CollectionRecordError, match="could not be read"
        ):
            read([root])

    def test_a_plugin_that_cannot_be_examined_is_a_declared_failure(
        self, tmp_path: Path, unexamined: cabc.Callable[[Path], None]
    ) -> None:
        """An unexaminable plugin must not be recorded as a plugin that is absent."""
        root = _install(tmp_path / "recorded")
        unexamined(_resolved_under(root))

        with pytest.raises(collections.CollectionRecordError, match="examined"):
            read([root])
