"""The fake `systemctl` that the sccache memory role tests run.

`SYSTEMCTL` is the text of a Python script. `sccache_memory_host` writes it as
`systemctl` on the fixture role's `PATH`, with the paths of a fake unit in the
file that `MEMORY_TEST_FAKE` names, so the tests named
`test_buildlimits_sccache_memory*` run the real task files and modules against
it. It answers `show` from the unit's drop-ins, reads them again at
`daemon-reload`, writes the control group files where the emulated systemd
version would, and leaves runtime drop-ins at `set-property`. It can also be
told not to answer, not to reload, or to fail one verb once, and it records
every call.
"""

SYSTEMCTL = """\
import json
import os
import sys
from pathlib import Path

FAKE = json.loads(Path(os.environ["MEMORY_TEST_FAKE"]).read_text())
UNIT = FAKE["unit"]
STATE = Path(FAKE["state"])
GROUP = Path(FAKE["group"])
FILES = {
    "MemoryHigh": "memory.high",
    "MemoryMax": "memory.max",
    "MemorySwapMax": "memory.swap.max",
}
ARGS = sys.argv[1:]


def control():
    return Path(os.environ["XDG_RUNTIME_DIR"], "systemd/user.control", UNIT + ".d")


def as_bytes(value):
    if value == "infinity":
        return value
    scale = 1024 ** (" KMGT".index(value[-1])) if value[-1] in "KMGT" else 1
    return str(int(value.rstrip("KMGT")) * scale)


def drop_ins():
    found = [*Path(FAKE["drop_ins"]).glob("*.conf"), *control().glob("*.conf")]
    return sorted(found, key=lambda path: path.name)


def on_disk():
    properties = dict.fromkeys(FILES, "infinity") | {"OOMPolicy": "stop"}
    for drop_in in drop_ins():
        for line in drop_in.read_text().splitlines():
            name, separator, value = line.partition("=")
            if separator and name in FILES:
                properties[name] = as_bytes(value)
            elif separator and name == "OOMPolicy":
                properties[name] = value
    return properties


def loaded():
    return json.loads(STATE.read_text())


def fail_once(verb):
    '''Report failure, after the work, the first time *verb* runs.'''
    spent = STATE.with_name("failed-once")
    if FAKE["fails_once"] == verb and not spent.exists():
        spent.touch()
        sys.exit("Failed to " + verb + ": Connection timed out")


def write_kernel(name, value):
    if FAKE["active"] != "yes":
        return
    if value != "infinity":
        value = str(int(value) // 4096 * 4096)
    (GROUP / FILES[name]).write_text(("max" if value == "infinity" else value) + "\\n")


with Path(FAKE["trace"]).open("a") as trace:
    trace.write(os.environ.get("XDG_RUNTIME_DIR", "-") + " " + " ".join(ARGS) + "\\n")

if FAKE["manager"] == "silent":
    sys.exit("Failed to connect to bus: Connection refused")
if "daemon-reload" in ARGS:
    if FAKE["manager"] == "stuck":
        sys.exit("Failed to reload daemon: Connection timed out")
    STATE.write_text(json.dumps(on_disk()))
    if FAKE["systemd"] >= 258:
        for name in FILES:
            write_kernel(name, loaded()[name])
    fail_once("daemon-reload")
elif "set-property" in ARGS:
    control().mkdir(parents=True, exist_ok=True)
    state = loaded()
    for assignment in ARGS[ARGS.index(UNIT) + 1 :]:
        name, value = assignment.split("=", 1)
        (control() / f"50-{name}.conf").write_text(f"[Service]\\n{name}={value}\\n")
        state[name] = as_bytes(value)
        write_kernel(name, state[name])
    STATE.write_text(json.dumps(state))
    fail_once("set-property")
elif "show" in ARGS:
    print("ControlGroup=" + (FAKE["cgroup"] if FAKE["active"] == "yes" else ""))
    print("NeedDaemonReload=" + ("no" if on_disk() == loaded() else "yes"))
    print("DropInPaths=" + " ".join(map(str, drop_ins())))
    for name, value in loaded().items():
        print(f"{name}={value}")
"""
