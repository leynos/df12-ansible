"""Source templates for the admission transition command substitutes.

Each template is a standalone Python program whose ``__CONFIG__`` token the
fixture manager replaces with a literal mapping. They share one managed home and
write JSON-line logs, so each boundary observation belongs to one role run.

The substitutes are deliberately fail-closed: ``uv`` rejects any subcommand but
``tool dir`` and ``tool install``, and ``systemctl`` any argument vector that
activation, the restart handler or verification does not use. A rejected call is
logged and exits non-zero, so an unexpected operation cannot pass silently.
"""

from __future__ import annotations

import typing as typ

EXECUTABLES: typ.Final = (
    "build-limits-metrics",
    "build-limits-outcome-archive",
    "build-limits-recover",
    "build-limits-rustc",
    "build-limits-rustdoc",
    "build-limits-status",
    "build-limits-supervisor",
)

UV_SCRIPT: typ.Final = """#!/usr/bin/env python3
import json
import os
import pathlib
import sys

CONFIG = __CONFIG__

ARGV = sys.argv[1:]
LOG = pathlib.Path(CONFIG["uv_log"])
MARKER = pathlib.Path(CONFIG["marker"])
TOOLS = pathlib.Path(CONFIG["tools"])
EXECUTABLES = CONFIG["executables"]
DELIVER_STATUS = "build-limits-status"
BROKEN_LINK = "build-limits-rustdoc"


def _record(values):
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(values) + "\\n")


def _fault():
    path = pathlib.Path(CONFIG["uv_fault"])
    return path.read_text(encoding="utf-8").strip() if path.exists() else "none"


def _write_status_target(target):
    target.write_text(
        "#!/bin/sh\\nexec "
        + CONFIG["python"]
        + " "
        + CONFIG["status_helper"]
        + ' "$@"\\n',
        encoding="utf-8",
    )


def _valid_install():
    return (
        len(ARGV) == 8
        and ARGV[2:4] == ["--python", "3.14"]
        and ARGV[4:7] == ["--reinstall", "--force", "--compile-bytecode"]
        and " @ git+" in ARGV[7]
    )


def _reject():
    _record({"kind": "rejected", "argv": ARGV})
    return 2


def _install():
    fault = _fault()
    record = {
        "kind": "install",
        "argv": ARGV,
        "fault": fault,
        "marker_before": MARKER.exists(),
    }
    if fault == "before_mutation":
        record["marker_after"] = MARKER.exists()
        _record(record)
        return 1
    python = ARGV[ARGV.index("--python") + 1]
    requirement = ARGV[-1]
    name, _, source = requirement.partition(" @ ")
    url, _, revision = source.removeprefix("git+").rpartition("@")
    environment = pathlib.Path(os.environ.get("UV_TOOL_DIR", TOOLS)) / name
    (environment / "bin").mkdir(parents=True, exist_ok=True)
    entries = "".join('{name="%s"},' % n for n in EXECUTABLES)
    (environment / "uv-receipt.toml").write_text(
        "[tool]\\n"
        f'requirements = [{{ name = "{name}", git = "{url}?rev={revision}" }}]\\n'
        f'python = "{python}"\\n'
        f"entrypoints = [{entries}]\\n",
        encoding="utf-8",
    )
    bin_dir = pathlib.Path(os.environ["UV_TOOL_BIN_DIR"])
    bin_dir.mkdir(parents=True, exist_ok=True)
    for executable in EXECUTABLES:
        target = environment / "bin" / executable
        if fault == "after_receipt" and executable == BROKEN_LINK:
            target.unlink(missing_ok=True)
            continue
        if executable == DELIVER_STATUS:
            _write_status_target(target)
        else:
            target.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
        target.chmod(0o755)
        link = bin_dir / executable
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
    record["marker_after"] = MARKER.exists()
    _record(record)
    return 1 if fault == "after_receipt" else 0


if ARGV == ["tool", "dir"]:
    _record({"kind": "dir", "argv": ARGV})
    print(TOOLS)
    raise SystemExit(0)
if ARGV[:2] == ["tool", "install"] and _valid_install():
    raise SystemExit(_install())
raise SystemExit(_reject())
"""

SYSTEMCTL_SCRIPT: typ.Final = """#!/usr/bin/env python3
import json
import pathlib
import sys

CONFIG = __CONFIG__

ARGV = sys.argv[1:]
STATE_PATH = pathlib.Path(CONFIG["state"])
LOG = pathlib.Path(CONFIG["systemctl_log"])
RESTART_FAULT = pathlib.Path(CONFIG["restart_fault"])
MARKER = pathlib.Path(CONFIG["marker"])
LEGACY_ENVIRONMENT = pathlib.Path(CONFIG["legacy_environment"])
LEGACY_SOURCE = pathlib.Path(CONFIG["legacy_source"])
SUPERVISOR_PID = pathlib.Path(CONFIG["supervisor_pid"])
SUPERVISOR = "buildlimits-supervisor.service"
SCCACHE = "buildlimits-sccache.service"
ARCHIVE_TIMER = "buildlimits-outcome-archive.timer"
ARCHIVE_SERVICE = "buildlimits-outcome-archive.service"
UNITS = (SUPERVISOR, SCCACHE, ARCHIVE_TIMER)
ENABLE_KEYS = {
    SUPERVISOR: "supervisor_enabled",
    SCCACHE: "sccache_enabled",
    ARCHIVE_TIMER: "archive_enabled",
}
ACTIVE_KEYS = {SUPERVISOR: "supervisor_active", ARCHIVE_TIMER: "archive_active"}


def _load():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {
        "supervisor_active": False,
        "supervisor_enabled": False,
        "sccache_enabled": False,
        "archive_active": False,
        "archive_enabled": False,
    }


def _save(state):
    STATE_PATH.write_text(json.dumps(state), encoding="utf-8")


def _record(values):
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(values) + "\\n")


def _parse():
    if len(ARGV) < 2 or ARGV[0] != "--user":
        return None
    operation = ARGV[1]
    rest = ARGV[2:]
    if operation == "daemon-reload":
        return (operation, "") if not rest else None
    if operation == "is-system-running":
        return (operation, "") if rest == ["--wait"] else None
    # The retirement barrier reads and stops the archive oneshot but never
    # enables, disables or starts it; those vectors still fail closed.
    if operation in {"is-active", "stop"} and rest == [ARCHIVE_SERVICE]:
        return (operation, ARCHIVE_SERVICE)
    if operation in {
        "is-active",
        "is-enabled",
        "enable",
        "disable",
        "start",
        "stop",
    }:
        if len(rest) < 1 or rest[0] not in UNITS:
            return None
        extra = rest[1:]
        if operation == "is-enabled":
            return (operation, rest[0]) if extra in ([], ["-l"]) else None
        return (operation, rest[0]) if not extra else None
    if operation == "restart":
        return (operation, SUPERVISOR) if rest == [SUPERVISOR] else None
    if operation != "show":
        return None
    if len(rest) < 1 or rest[0] not in (SUPERVISOR, SCCACHE):
        return None
    index = 1
    while index < len(rest):
        token = rest[index]
        if token.startswith("--property="):
            index += 1
        elif token == "--property" and index + 1 < len(rest):
            index += 2
        elif token == "--value":
            index += 1
        else:
            return None
    return (operation, rest[0])


def _record_call():
    _record({
        "command": "systemctl",
        "argv": ARGV,
        "marker": MARKER.exists(),
        "legacy_environment": LEGACY_ENVIRONMENT.exists(),
        "legacy_source": LEGACY_SOURCE.exists(),
    })


def _show(state, unit):
    supervisor = unit == SUPERVISOR
    sccache = unit == SCCACHE
    active = supervisor and state["supervisor_active"]
    enabled = state["sccache_enabled"] if sccache else state["supervisor_enabled"]
    pid = "0"
    if active and SUPERVISOR_PID.exists():
        pid = SUPERVISOR_PID.read_text(encoding="utf-8").strip()
    properties = {
        "LoadState": "loaded",
        "UnitFileState": "enabled" if enabled else "disabled",
        "ActiveState": "active" if active else "inactive",
        "SubState": "running" if active else "dead",
        "Result": "success",
        "ExecMainStatus": "0",
        "MainPID": pid,
        "NRestarts": "0",
    }
    requested = list(properties)
    for index, token in enumerate(ARGV):
        if token.startswith("--property="):
            requested = token.partition("=")[2].split(",")
        elif token == "--property":
            requested = ARGV[index + 1].split(",")
    if "--value" in ARGV:
        print("\\n".join(properties[name] for name in requested))
    else:
        print("\\n".join(f"{name}={properties[name]}" for name in requested))
    return 0


def _restart_faulted():
    return RESTART_FAULT.exists() and (
        RESTART_FAULT.read_text(encoding="utf-8").strip() == "true"
    )


def main():
    parsed = _parse()
    if parsed is None:
        _record({"command": "systemctl", "argv": ARGV, "rejected": True})
        return 2
    operation, unit = parsed
    state = _load()
    if operation == "daemon-reload":
        _record_call()
        return 0
    if operation == "is-system-running":
        print("running")
        _record_call()
        return 0
    if operation == "is-active":
        active = unit in ACTIVE_KEYS and state.get(ACTIVE_KEYS[unit], False)
        print("active" if active else "inactive")
        _record_call()
        return 0 if active else 3
    if operation == "is-enabled":
        enabled = state.get(ENABLE_KEYS[unit], False)
        print("enabled" if enabled else "disabled")
        _record_call()
        return 0 if enabled else 1
    if operation == "show":
        result = _show(state, unit)
        _record_call()
        return result
    if operation == "enable":
        state[ENABLE_KEYS[unit]] = True
        _save(state)
        _record_call()
        return 0
    if operation == "disable":
        state[ENABLE_KEYS[unit]] = False
        _save(state)
        _record_call()
        return 0
    if operation in {"start", "stop"}:
        key = ACTIVE_KEYS.get(unit)
        if key is not None:
            state[key] = operation == "start"
        _save(state)
        _record_call()
        return 0
    if operation == "restart":
        faulted = _restart_faulted()
        _record_call()
        if faulted:
            return 1
        state["supervisor_active"] = True
        _save(state)
        return 0
    _record({"command": "systemctl", "argv": ARGV, "rejected": True})
    return 2


raise SystemExit(main())
"""

STATUS_SCRIPT: typ.Final = """#!/usr/bin/env python3
import json
import pathlib
import sys

CONFIG = __CONFIG__

OUTCOME = pathlib.Path(CONFIG["status_outcome"])
ATTEMPTS = pathlib.Path(CONFIG["status_attempts"])
LOG = pathlib.Path(CONFIG["status_log"])
ARGS = sys.argv[1:]
if ARGS == ["--help"]:  # the start probe, not a verification attempt
    raise SystemExit(0)
outcome = (
    OUTCOME.read_text(encoding="utf-8").strip() if OUTCOME.exists() else "healthy"
)
attempt = int(ATTEMPTS.read_text(encoding="utf-8")) + 1 if ATTEMPTS.exists() else 1
ATTEMPTS.write_text(str(attempt), encoding="utf-8")
record = {
    "command": "build-limits-status",
    "attempt": attempt,
    "outcome": outcome,
    "argv": ARGS,
}
if ARGS != ["--json"]:
    record["rejected"] = True
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\\n")
    raise SystemExit(2)
with LOG.open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(record) + "\\n")
sys.stdout.write(
    json.dumps({"healthy": outcome != "unhealthy", "cache_mode": "sccache"})
)
raise SystemExit(0)
"""

JOURNALCTL_SCRIPT: typ.Final = """#!/usr/bin/env python3
import json
import pathlib
import sys

CONFIG = __CONFIG__

EXPECTED = [
    "--user",
    "--unit",
    "buildlimits-supervisor.service",
    "--no-pager",
    "--lines",
    "50",
]
ARGV = sys.argv[1:]
record = {"command": "journalctl", "argv": ARGV}
if ARGV != EXPECTED:
    record["rejected"] = True
with pathlib.Path(CONFIG["journal_log"]).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(record) + "\\n")
if ARGV != EXPECTED:
    sys.stderr.write("unsupported journal query\\n")
    raise SystemExit(2)
sys.stdout.write(pathlib.Path(CONFIG["journal_output"]).read_text(encoding="utf-8"))
"""
