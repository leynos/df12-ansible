"""Contract tests for the Molecule toolchain record.

The record exists so two gate runs can be shown to have executed the same
tools, and what this module owns is what the record *says*. How an installed
collection is found, and how the loader is asked which copy of the connection
plugin would be used, belong to :mod:`molecule_collection_record` and are
pinned there; the tests below take that answer as given, so a change to the
lookup cannot quietly rewrite a claim the record makes.

The two plugin fields are pinned side by side rather than as one. A record that
carried only availability would read as provenance it never established, and a
test asserting one field would pass while that confusion stayed in place.
"""

from __future__ import annotations

import json
import sys
import typing as typ
from pathlib import Path

import molecule_toolchain_record as toolchain
import pytest
from molecule_collection_record import (
    COLLECTION_NAME,
    COLLECTION_NAMESPACE,
    COLLECTIONS_PATH_ENV,
    CONNECTION_PLUGIN,
    CollectionRecord,
    CollectionRecordError,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

MANIFEST: typ.Final = "MANIFEST.json"
COLLECTION_DIRECTORY: typ.Final = "ansible_collections"
COLLECTION: typ.Final = f"{COLLECTION_NAMESPACE}/{COLLECTION_NAME}"


def _install(parent: Path, *, version: str = "1.20.1") -> Path:
    """Install a minimal collection the way Galaxy does, and return its root.

    Returns
    -------
    Path
        The ``ansible_collections`` directory written under `parent`, which is
        the directory an Ansible collection path entry names.
    """
    root = parent / COLLECTION_DIRECTORY
    collection = root / COLLECTION
    collection.mkdir(parents=True, exist_ok=True)
    (collection / MANIFEST).write_text(
        json.dumps({"collection_info": {"version": version}}), encoding="utf-8"
    )
    plugin = collection / CONNECTION_PLUGIN
    plugin.parent.mkdir(parents=True, exist_ok=True)
    plugin.write_text("# placeholder\n", encoding="utf-8")
    return root


@pytest.fixture
def temp_root(tmp_path: Path) -> Path:
    """Return a directory in which a collection can be installed.

    Returns
    -------
    Path
        A path not yet created, so a test that installs nothing keeps the
        directory absent rather than finding an empty one.
    """
    return tmp_path / "collections"


class StubCase(typ.NamedTuple):
    """One fixed answer for the collection lookup to give.

    The cases differ only in which facts the stubbed record carries, so they are
    named here rather than repeated as a wide argument list at each call site.
    """

    version: str = "1.20.1"
    source_index: int = 0
    has_connection_plugin: bool = True
    loaded_plugin_from_recorded_collection: bool | None = True


# The answer every test that does not vary the record starts from: a healthy
# collection whose own copy of the plugin is the one the loader resolves.
INSTALLED = StubCase()


def _stub_collection(
    monkeypatch: pytest.MonkeyPatch, case: StubCase = INSTALLED
) -> None:
    """Make the collection lookup answer with one fixed record.

    The lookup itself is pinned in :mod:`test_molecule_collection_record`; these
    tests fix its answer so a change to how a collection is found cannot also
    change what the record is asserted to say.
    """
    record = CollectionRecord(
        version=case.version,
        source_index=case.source_index,
        has_connection_plugin=case.has_connection_plugin,
        loaded_plugin_from_recorded_collection=(
            case.loaded_plugin_from_recorded_collection
        ),
    )
    # Takes any call and any keyword, because the call site's arguments are not
    # this module's subject: the lookup's signature is pinned where the lookup
    # lives.
    monkeypatch.setattr(toolchain, "read_collection", lambda *args, **kwargs: record)


class TestRecord:
    """The record names the resolution the versions came from."""

    def test_the_project_is_recorded_beside_the_job_pin(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both resolutions are named, so a reader can compare them."""
        _stub_collection(monkeypatch)

        document = toolchain.record({"ANSIBLE_CORE_VERSION": "2.20.5"})

        assert document["ansible_core_pin"] == "2.20.5", (
            "the pin must be recorded as configured"
        )
        assert document["toolchain_project"] == toolchain.TOOLCHAIN_PROJECT, (
            "the record must name the committed project the versions came from, "
            "or a reader cannot tell which resolution produced them"
        )

    def test_an_absent_pin_is_recorded_as_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No configured pin is recorded as absent, not as a default version."""
        _stub_collection(monkeypatch)

        document = toolchain.record({})

        assert document["ansible_core_pin"] is None, (
            "an absent pin must be recorded as absent"
        )

    def test_a_blank_pin_is_not_recorded_as_a_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An empty string would read as a pin that exists and is empty."""
        _stub_collection(monkeypatch)

        document = toolchain.record({"ANSIBLE_CORE_VERSION": "  "})

        assert document["ansible_core_pin"] is None, (
            "a blank pin must not read as a version"
        )


class TestPluginFacts:
    """Availability and provenance are recorded, and recorded apart."""

    def test_both_plugin_facts_reach_the_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One field cannot carry both, so both must be present."""
        _stub_collection(monkeypatch)

        document = toolchain.record({})

        assert document["podman_connection_plugin"] is True, (
            "the plugin's availability must reach the record"
        )
        assert document["podman_connection_plugin_loaded"] is True, (
            "the loader-resolved provenance must reach the record"
        )

    def test_availability_is_not_substituted_for_provenance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A copy shipping the plugin is not evidence that it is the one loaded."""
        _stub_collection(
            monkeypatch, StubCase(loaded_plugin_from_recorded_collection=False)
        )

        document = toolchain.record({})

        assert document["podman_connection_plugin"] is True, (
            "availability must report what the collection path held"
        )
        assert document["podman_connection_plugin_loaded"] is False, (
            "a resolution elsewhere must not be reported as provenance"
        )

    def test_an_unaskable_loader_is_recorded_as_unanswerable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unasked question must not be recorded as a finding."""
        _stub_collection(
            monkeypatch, StubCase(loaded_plugin_from_recorded_collection=None)
        )

        document = toolchain.record({})

        assert "podman_connection_plugin_loaded" in document, (
            "the field must still be reported when the loader could not be asked"
        )
        assert document["podman_connection_plugin_loaded"] is None, (
            "an unaskable loader must read as unanswerable, not as False"
        )

    def test_the_collection_version_is_recorded_beside_the_plugin_facts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The version is only evidence of a plugin when these facts sit by it."""
        _stub_collection(monkeypatch, StubCase(version="1.9.0", source_index=1))

        document = toolchain.record({})

        assert document["containers_podman"] == "1.9.0", (
            "the installed collection version must reach the record"
        )
        assert document["containers_podman_source_index"] == 1, (
            "the answering root must be recorded by position"
        )

    def test_the_record_carries_no_directory_from_the_collection_path(
        self, temp_root: Path
    ) -> None:
        """The retained record must not name a directory from the runner."""
        _install(temp_root)

        document = toolchain.record({COLLECTIONS_PATH_ENV: str(temp_root)})

        assert document["containers_podman"] == "1.20.1", (
            "the lookup must have run for this assertion to mean anything"
        )
        assert str(temp_root) not in json.dumps(document), (
            "the record must carry no collection-path directory"
        )


class TestUnreadableCollection:
    """A lookup that cannot be answered fails the step rather than the record."""

    def test_a_missing_collection_fails_the_step(self, temp_root: Path) -> None:
        """An absent collection makes every later comparison meaningless."""
        with pytest.raises(toolchain.ToolchainRecordError, match="is not installed"):
            toolchain.record({COLLECTIONS_PATH_ENV: str(temp_root)})

    def test_the_lookup_failure_is_translated_rather_than_leaked(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Callers catch one error type, so the seam must not leak another."""

        def _raise(*_args: object, **_kwargs: object) -> CollectionRecord:
            """Fail the way an unreadable collection fails."""
            message = "containers.podman is not installed"
            raise CollectionRecordError(message)

        monkeypatch.setattr(toolchain, "read_collection", _raise)

        with pytest.raises(toolchain.ToolchainRecordError) as raised:
            toolchain.record({})

        assert isinstance(raised.value.__cause__, CollectionRecordError), (
            "the original failure must be chained, not replaced"
        )


class TestLifecycle:
    """The step reports a missing directory rather than failing a local run."""

    def test_the_step_configures_the_loader_from_its_own_roots_before_reading(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The setup is the step's own act, not a side effect of the read.

        The read is a query, so a step that never configured the loader would
        have its provenance answered by whatever the process already held —
        and a record of the toolchain this run executed needs the step's roots.
        """
        collection_root = _install(tmp_path)
        monkeypatch.setenv(COLLECTIONS_PATH_ENV, str(collection_root))
        configured: list[list[Path]] = []
        calls: list[str] = []
        read_collection = toolchain.read_collection

        def configure_loader(roots: list[Path]) -> None:
            """Record the roots supplied to the loader setup command."""
            configured.append(roots)
            calls.append("configure")

        def read_after_configuration(
            roots: cabc.Sequence[Path], namespace: str, name: str
        ) -> CollectionRecord:
            """Read the fixture collection after loader setup."""
            calls.append("read")
            return read_collection(roots, namespace, name)

        monkeypatch.setattr(toolchain, "configure_loader", configure_loader)
        monkeypatch.setattr(toolchain, "read_collection", read_after_configuration)
        monkeypatch.setitem(sys.modules, "ansible", None)

        assert toolchain.main(["--directory", str(tmp_path / "logs")]) == 0, (
            "the step must succeed when the toolchain is readable"
        )
        assert configured == [[collection_root]], (
            "the step must configure the loader with its own collection root"
        )
        assert calls == ["configure", "read"], (
            "the loader must be configured before the collection is read"
        )
        document = json.loads(
            (tmp_path / "logs" / toolchain.RECORD_NAME).read_text(encoding="utf-8")
        )
        assert document["containers_podman"] == "1.20.1", (
            "the step must read the collection installed at its own root"
        )

    def test_a_run_without_a_log_directory_does_not_configure_the_loader(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A local run retains nothing, so it probes nothing."""
        configured: list[list[Path]] = []
        monkeypatch.setattr(toolchain, "configure_loader", configured.append)
        monkeypatch.delenv(toolchain.DIRECTORY_ENV, raising=False)

        assert toolchain.main([]) == 0, (
            "a run without a log directory must still succeed"
        )
        assert not configured, (
            "a step with nothing to write must not reconfigure the process"
        )

    def test_a_run_without_a_log_directory_is_reported_and_succeeds(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A local run outside the workflow is reported, not failed."""
        monkeypatch.delenv(toolchain.DIRECTORY_ENV, raising=False)

        assert toolchain.main([]) == 0, (
            "a run without a log directory must still succeed"
        )
        assert "no log directory" in capsys.readouterr().out, (
            "the step must say why it wrote nothing"
        )

    def test_the_record_is_written_into_the_log_directory(
        self,
        temp_root: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The record lands where the workflow's upload step looks for it."""
        _install(temp_root)
        monkeypatch.setenv(COLLECTIONS_PATH_ENV, str(temp_root))

        assert toolchain.main(["--directory", str(temp_root / "logs")]) == 0, (
            "the step must succeed when the toolchain is readable"
        )

        written = json.loads(
            (temp_root / "logs" / toolchain.RECORD_NAME).read_text(encoding="utf-8")
        )
        assert written["containers_podman"] == "1.20.1", (
            "the record must carry the installed collection version"
        )
        assert written["podman_connection_plugin"] is True, (
            "the record must carry the plugin's availability"
        )
        assert "podman_connection_plugin_loaded" in written, (
            "the record must carry the loader-resolved provenance too"
        )
        assert "wrote" in capsys.readouterr().out, (
            "the step must report where it wrote the record"
        )

    def test_an_unreadable_toolchain_fails_the_step(
        self,
        temp_root: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The comparison rests on this record, so its absence is a failure."""
        monkeypatch.setenv(COLLECTIONS_PATH_ENV, str(temp_root / "empty"))

        assert toolchain.main(["--directory", str(temp_root / "logs")]) == 1, (
            "an unreadable toolchain must fail the step"
        )

        captured = capsys.readouterr()
        assert "toolchain:" in captured.err, "the failure must be reported on stderr"
        assert not (temp_root / "logs" / toolchain.RECORD_NAME).exists(), (
            "a failed step must write no record"
        )
