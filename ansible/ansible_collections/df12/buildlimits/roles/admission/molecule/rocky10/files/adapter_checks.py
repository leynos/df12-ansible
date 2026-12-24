"""Exercise what the compiler adapter does before and around admission.

The sccache scenarios otherwise use a stand-in compiler, so they cannot show
what ``build-limits-rustc`` does with a rustup proxy or with rust-cleanup's
build-tree lease descriptors, and they read the outcome history back. Each
subcommand prints one JSON document that ``tasks/request_labels.yml`` asserts
on.

Usage::

    adapter_checks.py lease-fds <adapter> <work>
    adapter_checks.py proxy-order <adapter> <status> <fifo> <tokens> <rustc> <work>
    adapter_checks.py record <adapter> <rustc> <store> <attribution> <work>
    adapter_checks.py retained <state> <work>

The script is standard-library only and runs under the managed host's
``/usr/bin/python3``.
"""

from __future__ import annotations

import json
import lzma
import os
import pathlib
import resource
import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives the adapter under test.
import sys
import time
import typing as typ

LEASE_VARIABLE = "RUST_CLEANUP_LEASE_FDS"
LEASE_FD = 9
DEADLINE_SECONDS = 120.0
# How long a killed child has to be reaped.
REAP_SECONDS = 10.0
# The supervisor refuses a request whose soft limit it cannot reach, and a task
# run through the container engine inherits a far higher one than its own.
NOFILE_LIMIT = 65536

_PROBE = """#!/usr/bin/python3
import json, os
print(json.dumps({{
    "variable": os.environ.get("{variable}"),
    "descriptor_open": os.path.exists("/proc/self/fd/{descriptor}"),
}}))
"""

# rustup's proxies are one program that picks its tool by name. This stand-in
# does the same through a link, and logs each call so that the order of the
# adapter's lookup and its admission can be observed.
_PROXY = """#!/bin/sh
printf '%s %s\\n' "${{0##*/}}" "$*" >>'{log}'
if [ "$*" = '--print sysroot' ]; then
    printf '%s\\n' '{sysroot}'
    exit 0
fi
exec '{sysroot}'/bin/"${{0##*/}}" "$@"
"""


class Build(typ.NamedTuple):
    """The adapter under test, the compiler it is given and where to build."""

    adapter: str
    rustc: str
    work: pathlib.Path


def _program(path: pathlib.Path, text: str) -> pathlib.Path:
    """Write one executable fixture program."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def lease_fds(adapter: str, work: pathlib.Path) -> dict[str, object]:
    """Run a toolchain query with a lease descriptor open and report its child.

    The adapter becomes the compiler for a query, so the probe sees exactly
    what a child of the adapter inherits.

    Returns
    -------
    dict[str, object]
        What the probe saw with the variable set, and with it unset as the
        control that shows the descriptor can reach a child at all.
    """
    probe = _program(
        work / "probe" / "rustc",
        _PROBE.format(variable=LEASE_VARIABLE, descriptor=LEASE_FD),
    )
    with (work / "lease").open("wb") as lease:
        os.dup2(lease.fileno(), LEASE_FD, inheritable=True)
    observed: dict[str, object] = {}
    for name, extra in (("leased", {LEASE_VARIABLE: str(LEASE_FD)}), ("control", {})):
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
            [adapter, str(probe), "-vV"],
            capture_output=True,
            check=True,
            env={**os.environ, **extra},
            pass_fds=(LEASE_FD,),
            text=True,
            timeout=DEADLINE_SECONDS,
        )
        observed[name] = json.loads(completed.stdout)
    os.close(LEASE_FD)
    return observed


def _compile_argv(build: Build, name: str) -> list[str]:
    """Return one cacheable library compile of a crate no earlier run built."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    crate = f"{name}_{time.monotonic_ns()}"
    source = build.work / f"{crate}.rs"
    source.write_text(f"pub fn {crate}() {{}}\n", encoding="utf-8")
    return [
        build.adapter,
        build.rustc,
        "--crate-name",
        crate,
        "--crate-type",
        "lib",
        "--edition",
        "2021",
        "--emit",
        "link",
        "--out-dir",
        str(build.work / "out"),
        str(source),
    ]


def _queued(status: str) -> int:
    """Read how many requests the supervisor holds queued."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
        [status, "--json"], capture_output=True, check=True, text=True, timeout=30
    )
    return int(json.loads(completed.stdout)["admission"]["queued"])


def _take_tokens(fifo: str, tokens: int) -> int:
    """Read every token out of the idle pool, so that the next request queues."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - Private fixture helper; its one-line contract is local.
    holder = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    taken = b""
    deadline = time.monotonic() + DEADLINE_SECONDS
    while len(taken) < tokens:
        try:
            taken += os.read(holder, tokens - len(taken))
        except BlockingIOError:
            if time.monotonic() > deadline:
                os.write(holder, taken)
                raise
            time.sleep(0.1)
    return holder


def proxy_order(build: Build, status: str, fifo: str, tokens: int) -> dict[str, object]:
    """Queue a proxy compile behind an empty pool and read the proxy's log.

    Returns
    -------
    dict[str, object]
        The calls the proxy had seen while the request was still queued, and
        how the compile ended once the tokens were returned.
    """
    sysroot = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
        [build.rustc, "--print", "sysroot"],
        capture_output=True,
        check=True,
        text=True,
        timeout=DEADLINE_SECONDS,
    ).stdout.strip()
    log = build.work / "proxy.log"
    log.write_text("", encoding="utf-8")
    proxy = _program(
        build.work / "proxy" / "rustup", _PROXY.format(log=log, sysroot=sysroot)
    )
    link = proxy.with_name("rustc")
    link.unlink(missing_ok=True)
    link.symlink_to(proxy.name)
    holder = _take_tokens(fifo, tokens)
    returned = False
    try:
        with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
            _compile_argv(build._replace(rustc=str(link)), "proxied")
        ) as compiling:
            try:
                deadline = time.monotonic() + DEADLINE_SECONDS
                while _queued(status) < 1 and compiling.poll() is None:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.2)
                observed: dict[str, object] = {
                    "queued": _queued(status),
                    "calls_while_queued": log.read_text("utf-8").splitlines(),
                }
                os.write(holder, b"+" * tokens)
                returned = True
                observed["returncode"] = compiling.wait(timeout=DEADLINE_SECONDS)
            except BaseException:
                # Leaving the block waits for the child without a bound, and a
                # queued child cannot end while the pool is empty.
                if not returned:
                    os.write(holder, b"+" * tokens)
                    returned = True
                compiling.kill()
                compiling.wait(timeout=REAP_SECONDS)
                raise
    finally:
        # A failed observation must still leave the pool as it was found.
        if not returned:
            os.write(holder, b"+" * tokens)
        os.close(holder)
    return observed


def _documents(store: pathlib.Path) -> list[dict[str, object]]:
    """Read every header and row of the active store."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    if not store.exists():
        return []
    return [json.loads(line) for line in store.read_text("utf-8").splitlines()]


def record(build: Build, store: pathlib.Path, attribution: str) -> dict[str, object]:
    """Compile until the active store holds an outcome row of the wanted kind.

    A counter-window label needs a quiet point before and after the compile, so
    one compile is not guaranteed to be labelled.

    Returns
    -------
    dict[str, object]
        The header versions of the active store and its matching rows.

    Raises
    ------
    RuntimeError
        If no matching row appears within the bounded wait.
    """
    deadline = time.monotonic() + DEADLINE_SECONDS
    while time.monotonic() < deadline:
        time.sleep(3)
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
            _compile_argv(build, "labelled"),
            check=True,
            timeout=DEADLINE_SECONDS,
        )
        time.sleep(3)
        documents = _documents(store)
        rows = [
            row
            for row in documents
            if "outcome" in row
            and attribution in {"any", row.get("outcome_attribution")}
        ]
        if rows:
            return {
                "versions": [d["version"] for d in documents if "format" in d],
                "rows": rows,
            }
    msg = f"no {attribution} outcome row appeared: {_documents(store)}"
    raise RuntimeError(msg)


def retained(state: pathlib.Path) -> dict[str, object]:
    """Read every document the outcome history holds, wherever it now lives.

    The archive command may have moved rows out of the active store into a
    sealed segment, and on into a compressed archive member.

    Returns
    -------
    dict[str, object]
        The headers and rows of all three places.
    """
    documents = _documents(state / "cache-outcomes.jsonl")
    for segment in sorted(state.glob("cache-outcomes.sealed/*.jsonl")):
        documents += _documents(segment)
    for member in sorted(state.glob("cache-outcomes.archive/*.jsonl.xz")):
        text = lzma.decompress(member.read_bytes()).decode("utf-8")
        documents += [json.loads(line) for line in text.splitlines()]
    return {"documents": documents}


def _observe(command: str, arguments: list[str], work: pathlib.Path) -> object:
    """Dispatch one subcommand."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    if command == "retained":
        return retained(pathlib.Path(arguments[0]))
    if command == "lease-fds":
        return lease_fds(arguments[0], work)
    if command == "proxy-order":
        adapter, status, fifo, tokens, rustc = arguments
        return proxy_order(Build(adapter, rustc, work), status, fifo, int(tokens))
    adapter, rustc, store, attribution = arguments
    return record(Build(adapter, rustc, work), pathlib.Path(store), attribution)


def main(argv: list[str]) -> int:
    """Run one subcommand and print its evidence.

    Returns
    -------
    int
        Zero once the observation was made.
    """
    work = pathlib.Path(argv[-1])
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(NOFILE_LIMIT, hard), hard))
    (work / "out").mkdir(parents=True, exist_ok=True)
    print(json.dumps(_observe(argv[0], argv[1:-1], work), sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
