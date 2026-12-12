"""Admission against the authenticated engine peer's running mount namespace."""

from __future__ import annotations

import collections.abc as cabc
import os
import pathlib
from types import SimpleNamespace

import pytest
from codegraph_launcher_probe import Launcher, load_launcher
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

PEER_PID = 4242
PROC_MOUNTINFO = pathlib.Path(f"/proc/{PEER_PID}/mountinfo")
CONVERGE_ADVICE = "Converge the role and restart the managed engine before attaching."
DIAGNOSTICS = {
    "malformed": "mountinfo contains an invalid record",
    "unknown-escape": "mountinfo contains an invalid record",
    "duplicate": "mountinfo has multiple entries for {target!r}",
    "denied": f"cannot read {PROC_MOUNTINFO}: proc denied",
    "undecodable": f"cannot read {PROC_MOUNTINFO}: proc encoding invalid",
}


def _mount_record(
    mountpoint: str,
    options: str = "ro",
    *,
    root: str = "/repos",
    source: str = "/dev/sda1",
) -> str:
    """Render one kernel mountinfo record for a repository mountpoint."""
    encoded = (
        mountpoint
        .replace("\\", "\\134")
        .replace(" ", "\\040")
        .replace("\t", "\\011")
        .replace("\n", "\\012")
    )
    return f"24 1 8:1 {root} {encoded} {options},relatime - xfs {source} rw\n"


@settings(max_examples=80, deadline=None)
@given(
    suffix=st.text(alphabet="abCD01234 \t\n\\", min_size=1, max_size=24),
    is_read_only=st.booleans(),
)
def test_mount_record_roundtrips_combined_kernel_escapes(
    suffix: str, is_read_only: bool
) -> None:
    """A peer mountpoint survives any supported escape combination."""
    mountpoint = f"/home/owner/.lody/repos/{suffix}"
    options = "ro" if is_read_only else "rw"
    record = _mount_record(mountpoint, options).removesuffix("\n")
    actual = load_launcher().lody_tree._mount_record(record)
    assert actual == (mountpoint, is_read_only), (
        f"mountinfo decoding changed the path or mode for {mountpoint!r}"
    )


def _launcher(monkeypatch: pytest.MonkeyPatch, home: pathlib.Path) -> Launcher:
    """Load the admission module with a controlled password-database home."""
    launcher = load_launcher()
    monkeypatch.setattr(launcher.lody_tree, "_owner_home", lambda: home)
    monkeypatch.setattr(launcher.lody_tree, "ENGINE_GROUP", "test-engine-group")
    monkeypatch.setattr(
        launcher.lody_tree.grp,
        "getgrnam",
        lambda _name: SimpleNamespace(gr_gid=os.getegid()),
    )
    return launcher


def _mount_view(
    mountinfo: str | OSError | UnicodeError,
) -> tuple[cabc.Callable[[pathlib.Path], str], list[pathlib.Path]]:
    """Supply one peer mount view and record which process was inspected."""
    inspected: list[pathlib.Path] = []

    def read(path: pathlib.Path) -> str:
        """Read only the requested peer's synthetic proc entry."""
        inspected.append(path)
        if isinstance(mountinfo, (OSError, UnicodeError)):
            raise mountinfo
        return mountinfo

    return read, inspected


@pytest.mark.parametrize(
    "owner_name", ["owner home", "owner\thome", "owner\nhome", "owner\\home"]
)
@pytest.mark.parametrize(
    "mount_case",
    [
        pytest.param(("ro", 0o700, True), id="private-root-bound-read-only"),
        pytest.param(("rw", 0o700, False), id="read-write-bind-is-not-proof"),
        pytest.param(("missing", 0o700, False), id="old-engine-private-root"),
        pytest.param(("missing", 0o750, True), id="old-engine-readable-root"),
        pytest.param(("malformed", 0o700, False), id="malformed-mountinfo"),
        pytest.param(("malformed", 0o750, True), id="malformed-legacy-readable"),
        pytest.param(("duplicate", 0o700, False), id="stacked-duplicate"),
        pytest.param(("denied", 0o700, False), id="unreadable-proc"),
        pytest.param(("denied", 0o750, True), id="denied-legacy-readable"),
        pytest.param(("undecodable", 0o700, False), id="undecodable-proc"),
        pytest.param(("unknown-escape", 0o700, False), id="unknown-kernel-escape"),
        pytest.param(("conflicting", 0o700, False), id="conflicting-mount-options"),
    ],
)
def test_running_peer_namespace_controls_catalogue_guard(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_name: str,
    mount_case: tuple[str, int, bool],
) -> None:
    """A verified read-only bind alone permits a private catalogue root."""
    view, root_mode, is_allowed = mount_case
    home = tmp_path / owner_name
    home.mkdir()
    catalogue = home / ".lody"
    storage = tmp_path / "shared storage"
    storage.mkdir()
    catalogue.symlink_to(storage, target_is_directory=True)
    catalogue.chmod(root_mode)
    launcher = _launcher(monkeypatch, home)
    target = str(catalogue / "repos")
    record = _mount_record(target)
    mountinfo: str | OSError | UnicodeError = {
        "ro": record,
        "rw": _mount_record(target, "rw"),
        "missing": _mount_record("/another/mount"),
        "malformed": f"24 1 8:1 /repos {target} ro\n",
        "duplicate": record + record,
        "denied": PermissionError("proc denied"),
        "undecodable": UnicodeError("proc encoding invalid"),
        "unknown-escape": record.replace(" ro,relatime", "\\999 ro,relatime"),
        "conflicting": _mount_record(target, "ro,rw"),
    }[view]
    reader, inspected = _mount_view(mountinfo)

    if is_allowed:
        launcher.lody_tree._require_catalogue_access_for_peer(PEER_PID, reader=reader)
    else:
        with pytest.raises(launcher.error_type) as error:
            launcher.lody_tree._require_catalogue_access_for_peer(
                PEER_PID, reader=reader
            )
        assert "[codegraph-mcp-workspace-unreadable]" in str(error.value), (
            "an unverified bind needs the stable workspace refusal category"
        )
        assert str(storage) in str(error.value), (
            "a private catalogue refusal must identify the actual storage root"
        )
        expected = DIAGNOSTICS.get(view, CONVERGE_ADVICE).format(target=target)
        assert expected in str(error.value), (
            f"the refusal must carry {expected!r} for the {view} view"
        )
    assert inspected == [PROC_MOUNTINFO], (
        "admission must inspect exactly the authenticated socket peer PID"
    )


def _decision_case(view: str, target: str) -> str | OSError | UnicodeError:
    """Return the mount view for one typed-state case."""
    record = _mount_record(target)
    return {
        "ro": record,
        "rw": _mount_record(target, "rw"),
        "missing": _mount_record("/another/mount"),
        "malformed": f"24 1 8:1 /repos {target} ro\n",
        "duplicate": record + record,
        "denied": PermissionError("proc denied"),
        "undecodable": UnicodeError("proc encoding invalid"),
        "unknown-escape": record.replace(" ro,relatime", "\\999 ro,relatime"),
        "conflicting": _mount_record(target, "ro,rw"),
    }[view]


@pytest.mark.parametrize(
    ("view", "expected_view"),
    [
        pytest.param("ro", "BOUND", id="bound-read-only"),
        pytest.param("rw", "ABSENT", id="absent-writable"),
        pytest.param("conflicting", "ABSENT", id="absent-ro-rw"),
        pytest.param("missing", "ABSENT", id="absent-unmounted"),
        pytest.param("malformed", "UNREADABLE", id="unreadable-malformed"),
        pytest.param("unknown-escape", "UNREADABLE", id="unreadable-escape"),
        pytest.param("denied", "UNREADABLE", id="unreadable-proc"),
        pytest.param("undecodable", "UNREADABLE", id="unreadable-decoding"),
        pytest.param("duplicate", "AMBIGUOUS", id="ambiguous-stacked"),
    ],
)
def test_peer_mount_decision_reports_each_typed_state(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
    expected_view: str,
) -> None:
    """The four mount views stay distinguishable where the guard needs them."""
    has_diagnostic = expected_view in {"UNREADABLE", "AMBIGUOUS"}
    home = tmp_path / "owner home"
    home.mkdir()
    launcher = _launcher(monkeypatch, home)
    target = str(home / ".lody" / "repos")
    reader, inspected = _mount_view(_decision_case(view, target))

    decision = launcher.lody_tree._peer_mount_decision(PEER_PID, reader=reader)

    assert decision.view is getattr(launcher.lody_tree._PeerMountView, expected_view), (
        f"the {view} view did not classify as {expected_view}"
    )
    assert (decision.diagnostic is not None) is has_diagnostic, (
        f"the {view} view diagnostic presence changed: {decision!r}"
    )
    assert decision.is_bound is (expected_view == "BOUND"), (
        f"only a bound view may admit; got {decision!r}"
    )
    assert (decision.view_error is not None) is has_diagnostic, (
        f"view_error must surface every unexplained view: {decision!r}"
    )
    assert inspected == [PROC_MOUNTINFO], (
        "the decision must ask only the authenticated peer's mount view"
    )


type _RecordCase = tuple[list[tuple[str, str]], int, bool]


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    case=st.tuples(
        st.lists(
            st.tuples(
                st.sampled_from(["target", "other"]),
                st.sampled_from(["ro", "rw", "ro,rw"]),
            ),
            max_size=6,
        ),
        st.integers(min_value=0, max_value=6),
        st.booleans(),
    )
)
def test_peer_mount_decision_classifies_record_lists(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _RecordCase,
) -> None:
    """The decision follows the target count and any malformed position."""
    records, position, malformed = case
    home = tmp_path / "owner home"
    home.mkdir(exist_ok=True)
    launcher = _launcher(monkeypatch, home)
    target = str(home / ".lody" / "repos")
    lines = [
        _mount_record(target if which == "target" else "/another/mount", options)
        for which, options in records
    ]
    if malformed:
        lines.insert(min(position, len(lines)), "not a mountinfo record\n")
    reader, _ = _mount_view("".join(lines))

    decision = launcher.lody_tree._peer_mount_decision(PEER_PID, reader=reader)

    target_modes = [options for which, options in records if which == "target"]
    if malformed:
        expected = launcher.lody_tree._PeerMountView.UNREADABLE
    elif len(target_modes) > 1:
        expected = launcher.lody_tree._PeerMountView.AMBIGUOUS
    elif target_modes == ["ro"]:
        expected = launcher.lody_tree._PeerMountView.BOUND
    else:
        expected = launcher.lody_tree._PeerMountView.ABSENT
    assert decision.is_bound is (expected is launcher.lody_tree._PeerMountView.BOUND), (
        f"{case!r} is_bound disagreed with the classified view"
    )
    assert decision.view is expected, (
        f"{records!r} (malformed={malformed}) classified as {decision.view}"
    )


def test_missing_password_entry_cannot_prove_the_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A home that cannot be resolved is an unreadable view, not an absent one."""
    launcher = load_launcher()

    def no_entry(_uid: int) -> SimpleNamespace:
        """Model an account with no password-database entry."""
        message = "no entry"
        raise KeyError(message)

    monkeypatch.setattr(launcher.lody_tree.pwd, "getpwuid", no_entry)
    decision = launcher.lody_tree._peer_mount_decision(
        PEER_PID, reader=lambda _path: ""
    )

    assert decision.view is launcher.lody_tree._PeerMountView.UNREADABLE, decision
    assert decision.diagnostic is not None, (
        "a home lookup failure must carry its diagnostic"
    )
    assert decision.diagnostic.startswith("cannot locate the owner's home: "), (
        decision.diagnostic
    )


def test_the_default_reader_decodes_mountinfo_as_utf8(tmp_path: pathlib.Path) -> None:
    """The production reader decodes UTF-8 and retains decoding failures."""
    lody_tree = load_launcher().lody_tree
    valid = tmp_path / "mountinfo"
    valid.write_text(_mount_record("/another/mount"), encoding="utf-8")
    invalid = tmp_path / "invalid-mountinfo"
    invalid.write_bytes(b"\xff\xfe")

    assert lody_tree._read_utf8(valid) == _mount_record("/another/mount"), (
        "the default reader must decode a valid UTF-8 mount table"
    )
    with pytest.raises(UnicodeDecodeError):
        lody_tree._read_utf8(invalid)

    lines, read_error = lody_tree._read_peer_mountinfo(
        PEER_PID, reader=lambda _path: lody_tree._read_utf8(invalid)
    )
    assert lines is None, "invalid UTF-8 must not yield mount records"
    assert read_error is not None and str(PROC_MOUNTINFO) in read_error, read_error


def test_the_implicit_reader_keeps_the_peer_path_failure() -> None:
    """The default reader is used for the authenticated peer's proc path."""
    lody_tree = load_launcher().lody_tree
    absent_pid = 2**22

    lines, read_error = lody_tree._read_peer_mountinfo(absent_pid)

    assert lines is None, "a missing mountinfo entry must not yield records"
    assert read_error is not None, read_error
    assert f"/proc/{absent_pid}/mountinfo" in read_error, read_error


def test_a_bind_at_the_target_does_not_prove_its_source(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The launcher checks the target path and options, not the mount source.

    mountinfo names the bound filesystem's source and root, but the guard
    admits on the mountpoint alone. An owner who binds an unrelated tree there
    is indistinguishable from the role's repository bind, so this pins the
    limit rather than implying a provenance check that does not exist.
    """
    home = tmp_path / "owner home"
    home.mkdir()
    catalogue = home / ".lody"
    catalogue.mkdir()
    catalogue.chmod(0o700)
    launcher = _launcher(monkeypatch, home)
    target = str(catalogue / "repos")
    reader, _ = _mount_view(
        _mount_record(target, root="/unrelated/tree", source="/dev/other")
    )

    launcher.lody_tree._require_catalogue_access_for_peer(PEER_PID, reader=reader)

    decision = launcher.lody_tree._peer_mount_decision(PEER_PID, reader=reader)
    assert decision.is_bound, "the target path and read-only option are the whole test"


def test_another_process_mount_view_cannot_authorize_the_peer(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bind visible only under another PID cannot authorize attachment."""
    home = tmp_path / "owner home"
    catalogue = home / ".lody"
    catalogue.mkdir(parents=True)
    catalogue.chmod(0o700)
    launcher = _launcher(monkeypatch, home)
    target = str(catalogue / "repos")
    inspected: list[pathlib.Path] = []

    def read(path: pathlib.Path) -> str:
        """Expose the bind only through an unrelated process's mount view."""
        inspected.append(path)
        if path == pathlib.Path("/proc/999/mountinfo"):
            return _mount_record(target)
        return _mount_record("/another/mount")

    with pytest.raises(launcher.error_type):
        launcher.lody_tree._require_catalogue_access_for_peer(PEER_PID, reader=read)
    assert inspected == [PROC_MOUNTINFO], (
        "a bind in another PID's namespace must not authorize the peer"
    )
