"""Contract tests for asking Ansible's loader which copy of a plugin it would use.

The loader's answer is what makes a recorded collection version provenance for
the plugin a run executed, so these tests pin the three answers apart from each
other. ``True`` is the loader placing the plugin at the recorded copy; ``False``
is the loader answering otherwise — a resolution to another searched copy, or
to none at all; and ``None`` is a question that could not be put, whether
because ``ansible-core`` is unavailable, no finder is configured to resolve
against, the loader raised, or the answer could not be compared. A test that
let ``None`` stand in for ``False`` would pass while the record turned a
question nobody asked into a finding.

Configuring the loader is pinned apart from reading it. Configuration is a
command and the probe is a query: the probe must leave the process as it found
it, and the command must hand over every root the search covers rather than
narrowing the search to the comparison target.

Everything a test installs or reads comes from
:mod:`molecule_collection_fixtures`; what belongs here is the asserting.
"""

from __future__ import annotations

import sys
import types
import typing as typ
from pathlib import Path

import molecule_collection_record as collections
import molecule_plugin_provenance as provenance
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


def _collection_finder() -> object | None:
    """Return the collection finder this process holds, if any."""
    config = typ.cast("typ.Any", sys.modules["ansible.utils.collection_loader"])
    return config.AnsibleCollectionConfig.collection_finder


@pytest.fixture(autouse=True)
def fake_ansible(
    monkeypatch: pytest.MonkeyPatch,
) -> cabc.Callable[..., list[list[str]]]:
    """Replace any real Ansible with a loader this test controls.

    Autouse because every test here asks the loader as part of what it pins.
    Without the stand-in the probe would import whatever Ansible the host
    happens to have, and the tests would then depend on the developer's own
    machine.

    Returns
    -------
    cabc.Callable
        A callable installing a stand-in loader for one resolved path, returning
        the list of collection paths the probe configured it with.
    """
    return loader_installer(monkeypatch)


class TestLoaderProbe:
    """The loader's own answer, which is what makes a version provenance."""

    def test_a_resolution_under_a_recorded_root_is_accepted(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """A plugin resolved from the recorded copy is the provenance claimed."""
        root = _install(tmp_path / "recorded")
        fake_ansible(_resolved_under(root))

        found = read_configured([root])

        assert found.loaded_plugin_from_recorded_collection is True, (
            "a resolution under the recorded root must be recorded as provenance"
        )

    def test_the_probe_configures_the_loader_with_the_recorded_roots(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """Ambient collections must not answer for the toolchain under study."""
        root = _install(tmp_path / "recorded")
        calls = fake_ansible(_resolved_under(root))

        collections.configure_loader([root])

        assert calls == [[str(root)]], (
            "the loader must be configured with the roots the version came from"
        )

    def test_every_searched_root_reaches_the_loader(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """The comparison target is not narrowed into the loader's search.

        Configuring the loader with the recorded copy alone would make the
        comparison trivially true while answering about a toolchain nobody
        executed. The recorded root is one of several searched; all of them are
        the collection path this run resolves against, so all of them are
        passed — to the configuration and to the read alike.
        """
        first = _install(tmp_path / "first")
        empty = tmp_path / "empty"
        empty.mkdir()
        later = _install(tmp_path / "later")
        calls = fake_ansible(_resolved_under(first))

        read_configured([first, empty, later])

        assert calls == [[str(first), str(empty), str(later)]], (
            "the loader must be configured with every root the search covers, "
            "not only the copy the version came from"
        )

    def test_a_configured_finder_is_left_alone(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """Overriding a caller's finder would answer about another toolchain."""
        root = _install(tmp_path / "recorded")
        calls = fake_ansible(_resolved_under(root), already_configured=True)

        found = read_configured([root])

        assert calls == [], (
            "a process-wide finder must not be reconfigured by this probe"
        )
        assert found.loaded_plugin_from_recorded_collection is True, (
            "an existing finder's resolution must still be read"
        )

    def test_a_read_asks_the_finder_it_found_and_leaves_it_unchanged(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """The read is a query: the finder it found is the finder it leaves.

        A read that configured the loader would replace a caller's toolchain
        with its own, and the caller could not tell from the call.
        """
        root = _install(tmp_path / "recorded")
        calls = fake_ansible(_resolved_under(root))
        collections.configure_loader([root])
        finder = _collection_finder()

        found = read([root])

        assert _collection_finder() is finder, (
            "the configured finder must survive the read unchanged"
        )
        assert calls == [[str(root)]], (
            "the read must configure the loader no further than the caller did"
        )
        assert found.loaded_plugin_from_recorded_collection is True, (
            "the finder the read found must still answer the question"
        )

    def test_a_read_before_any_configuration_reports_an_unasked_question(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """No finder means no question put, not a loader answer of "elsewhere"."""
        root = _install(tmp_path / "recorded")
        calls = fake_ansible(_resolved_under(root))

        found = read([root])

        assert calls == [], "no configuration may happen before the caller performs it"
        assert found.loaded_plugin_from_recorded_collection is None, (
            "a question that could not be put must read as None, not as False"
        )

    def test_an_unresolved_plugin_is_not_reported_as_provenance(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """A plugin the loader cannot place is not one this run loaded."""
        root = _install(tmp_path / "recorded")
        fake_ansible(None)

        found = read_configured([root])

        assert found.loaded_plugin_from_recorded_collection is False, (
            "an unplaced plugin must read as not loaded from the recorded copy"
        )

    def test_a_relative_recorded_root_is_compared_with_an_absolute_answer(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_ansible: cabc.Callable[..., list[list[str]]],
    ) -> None:
        """One copy named two ways is one copy, not a resolution elsewhere."""
        monkeypatch.chdir(tmp_path)
        root = _install(tmp_path / "recorded")
        relative = Path("recorded") / collections.COLLECTIONS_DIRECTORY
        fake_ansible(_resolved_under(root))

        found = read_configured([relative])

        assert root.is_absolute(), "the fixture must answer with an absolute path"
        assert found.loaded_plugin_from_recorded_collection is True, (
            "a relative recorded root and an absolute answer may name one copy"
        )

    def test_an_unavailable_ansible_is_reported_as_unaskable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A question that could not be put is not a resolution elsewhere."""
        monkeypatch.setitem(sys.modules, "ansible", None)

        assert provenance.loader_resolves_plugin(Path("/expected")) is None, (
            "an absent ansible-core must be reported as unanswerable, not as False"
        )

    def test_a_loader_that_raises_is_reported_as_unaskable(
        self, tmp_path: Path, fake_ansible: cabc.Callable[..., list[list[str]]]
    ) -> None:
        """A loader failure is not a finding about the plugin."""
        root = _install(tmp_path / "recorded")
        fake_ansible(_resolved_under(root))
        collections.configure_loader([root])
        # A module attribute is mutable at runtime but not in the type, so the
        # stand-in loader is installed through a checked cast.
        mock_loader = typ.cast("typ.Any", sys.modules["ansible.plugins.loader"])

        def _raise(_name: str) -> typ.NoReturn:
            """Fail the way a broken loader fails."""
            message = "loader unavailable"
            raise RuntimeError(message)

        mock_loader.connection_loader = types.SimpleNamespace(
            find_plugin_with_context=_raise
        )

        assert provenance.loader_resolves_plugin(_resolved_under(root)) is None, (
            "a loader that raised must be reported as unanswerable, not as False"
        )


class TestUncomparableAnswer:
    """An answer that cannot be compared is not one the loader gave."""

    def test_an_uncomparable_answer_is_reported_as_unaskable(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_ansible: cabc.Callable[..., list[list[str]]],
    ) -> None:
        """A comparison that could not be made is not a resolution elsewhere."""
        root = _install(tmp_path / "recorded")
        fake_ansible(_resolved_under(root))
        collections.configure_loader([root])

        def _refuse(self: Path, *, strict: bool = False) -> Path:
            """Refuse to resolve, the way a path that cannot be named does."""
            message = "cannot resolve"
            raise OSError(message)

        monkeypatch.setattr(Path, "resolve", _refuse)

        assert provenance.loader_resolves_plugin(_resolved_under(root)) is None, (
            "an incomparable answer must read as unaskable, not as False"
        )


class TestConfigureLoader:
    """Configuring the loader is a command, and commands answer for themselves."""

    def test_an_unavailable_ansible_is_not_configured_and_does_not_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A process without ansible-core cannot be configured, and need not be."""
        monkeypatch.setitem(sys.modules, "ansible", None)

        provenance.configure_loader([Path("/any")])
