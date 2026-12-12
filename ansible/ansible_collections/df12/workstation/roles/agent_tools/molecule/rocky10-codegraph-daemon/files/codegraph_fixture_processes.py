"""Inspect process ownership and unified cgroups in the daemon fixture."""

from __future__ import annotations

import pathlib

from codegraph_fixture_systemd import (
    OWNER_UID,
    SERVICE,
    Properties,
    run_command,
    unit_properties,
)

ENGINE_ARGUMENT = b"codegraph-server-linux-"


def _inactive_slice_result(
    properties: Properties, slice_name: str, error_message: str
) -> None:
    """Ignore absent cgroups only when systemd reports an inactive slice.

    Raises
    ------
    RuntimeError
        If systemd reports an active slice without a usable cgroup.
    """
    if properties.get("ActiveState") not in {None, "inactive", "failed"}:
        raise RuntimeError(error_message)


def _processes_below(cgroup_root: pathlib.Path) -> set[int]:
    """Collect PIDs from a cgroup and all nested transient scopes.

    Returns
    -------
    set[int]
        Process IDs currently recorded in descendant ``cgroup.procs`` files.
    """
    pids: set[int] = set()
    for process_file in cgroup_root.rglob("cgroup.procs"):
        try:
            pids.update(
                int(line)
                for line in process_file.read_text(encoding="ascii").splitlines()
            )
        except OSError:
            continue
    return pids


def _slice_cgroup_root(slice_name: str) -> pathlib.Path | None:
    """Resolve an active slice to its cgroup-v2 directory.

    Returns
    -------
    pathlib.Path or None
        Existing cgroup directory, or ``None`` when the slice is inactive.
    """
    properties = unit_properties(slice_name, user_scope=True)
    group = properties.get("ControlGroup", "")
    if not group.startswith("/"):
        _inactive_slice_result(
            properties,
            slice_name,
            f"{slice_name} has no ControlGroup: {properties!r}",
        )
        return None
    cgroup_root = pathlib.Path("/sys/fs/cgroup") / group.lstrip("/")
    if cgroup_root.is_dir():
        return cgroup_root
    _inactive_slice_result(
        properties,
        slice_name,
        f"simulation cgroup {cgroup_root} does not exist",
    )
    return None


def active_service(unit: str = SERVICE) -> Properties:
    """Require a loaded, active system service with a nonzero main PID.

    Parameters
    ----------
    unit
        System unit to inspect.

    Returns
    -------
    Properties
        The active service properties used by later ownership checks.

    """
    properties = unit_properties(unit)
    _require_unit_state(properties, unit, "LoadState", "loaded")
    _require_unit_state(properties, unit, "ActiveState", "active")
    _require_main_pid(properties, unit)
    return properties


def _require_unit_state(
    properties: Properties,
    unit: str,
    property_name: str,
    expected: str,
) -> None:
    """Require one systemd property to match its expected active state.

    Raises
    ------
    RuntimeError
        If the property differs from the expected value.
    """
    if properties.get(property_name) != expected:
        message = f"{unit} {property_name} is not {expected}: {properties!r}"
        raise RuntimeError(message)


def _require_main_pid(properties: Properties, unit: str) -> None:
    """Require the systemd unit to report a nonzero numeric main PID.

    Raises
    ------
    RuntimeError
        If the main PID is missing, nonnumeric, or zero.
    """
    main_pid = properties.get("MainPID", "")
    if not main_pid.isdigit():
        message = f"{unit} has an invalid main process PID: {properties!r}"
        raise RuntimeError(message)
    if main_pid == "0":
        message = f"{unit} has no main process: {properties!r}"
        raise RuntimeError(message)


def cgroup_for(pid: int) -> str:
    """Return one process's unified cgroup path.

    Parameters
    ----------
    pid
        Process ID to inspect through procfs.

    Returns
    -------
    str
        Cgroup-v2 path, excluding the ``0::`` procfs prefix.

    Raises
    ------
    RuntimeError
        If procfs has no unified cgroup entry for the process.
    """
    lines = pathlib.Path(f"/proc/{pid}/cgroup").read_text(encoding="ascii")
    for line in lines.splitlines():
        if line.startswith("0::"):
            return line[3:]
    message = f"process {pid} has no unified cgroup entry"
    raise RuntimeError(message)


def engine_processes() -> set[int]:
    """Find fixture engines by their executable argv payload.

    Returns
    -------
    set[int]
        Process IDs whose command lines name one fixture server binary.
    """
    matches: set[int] = set()
    for entry in pathlib.Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            command_line = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if ENGINE_ARGUMENT in command_line:
            matches.add(int(entry.name))
    return matches


def processes_in_slice(slice_name: str) -> set[int]:
    """Read every PID below a slice of the owner's user manager.

    Parameters
    ----------
    slice_name
        User slice unit whose descendants should contain only test clients.

    Returns
    -------
    set[int]
        Process IDs found in the slice and nested transient scopes.
    """
    cgroup_root = _slice_cgroup_root(slice_name)
    return _processes_below(cgroup_root) if cgroup_root is not None else set()


# `pgrep -f` matches an unanchored extended regular expression against the
# whole command line, so a bare `--serve` also matches `--serverMode`, which
# every TypeScript language server on this UID carries. `[[:space:]]` on both
# sides makes the match the complete argument. The role's own probe narrows
# further, to a `codegraph-server` that serves, because it must not fail on an
# unrelated process; this fixture only has to notice that the owner keeps no
# server at all.
_SERVE_ARGUMENT = r"(^|[[:space:]])--serve([[:space:]]|$)"


def owner_serve_processes() -> list[str]:
    """List owner processes whose command line carries ``--serve``.

    The owner's user manager must never host a resident engine, so any match
    means an engine or a client promoted itself and now draws on the owner's
    inotify quota.

    Returns
    -------
    list[str]
        ``pgrep -a`` lines for each matching owner process; empty when none.

    Raises
    ------
    RuntimeError
        If ``pgrep`` itself failed. Exit 1 is "no match", the healthy case;
        exit 2 or 3 is a rejected pattern or an unusable ``procps-ng``, whose
        empty stdout must not read as "no owner engine".
    """
    result = run_command(
        ["pgrep", "-u", str(OWNER_UID), "-a", "-f", "--", _SERVE_ARGUMENT],
        check=False,
    )
    if result.returncode not in {0, 1}:
        message = (
            f"pgrep could not list owner --serve processes "
            f"(rc={result.returncode}): {result.stderr.decode(errors='replace')}"
        )
        raise RuntimeError(message)
    return result.stdout.decode().splitlines()


def assert_no_owner_serve_process(context: str) -> None:
    """Require that no owner process runs ``--serve``.

    Parameters
    ----------
    context
        Phase description included in the failure message.

    Raises
    ------
    RuntimeError
        If an owner process runs ``--serve``.
    """
    survivors = owner_serve_processes()
    if survivors:
        message = f"owner processes run --serve {context}: {survivors}"
        raise RuntimeError(message)
