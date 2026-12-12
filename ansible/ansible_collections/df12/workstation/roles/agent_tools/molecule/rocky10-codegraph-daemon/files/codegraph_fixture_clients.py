"""Launch and inspect thin CodeGraph clients in transient user services."""

from __future__ import annotations

import select
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import typing as typ

from codegraph_fixture_ownership import (
    client_properties,
)
from codegraph_fixture_systemd import (
    CLIENT_TIMEOUT_SECONDS,
    OWNER_HOME,
    owner_argv,
    runtime_environment,
)

if typ.TYPE_CHECKING:
    import pathlib

LAUNCHER = OWNER_HOME / ".local" / "bin" / "codegraph-mcp"
SIMULATION_SLICE = "lody-codegraph-simulation.slice"
CLIENT_PREFIX = "lody-codegraph-client-"
JSONRPC_REQUEST = b'{"jsonrpc":"2.0","id":'
JSONRPC_METHOD = b',"method":"fixture/ping"}\n'
JSONRPC_RESPONSE_PREFIX = b'{"jsonrpc":"2.0","id":'
JSONRPC_RESPONSE_SUFFIX = b',"result":{"fixture":true}}\n'
DAEMON_UNAVAILABLE = b"[codegraph-mcp-daemon-unavailable]"


def client_argv(unit: str, repository: pathlib.Path) -> list[str]:
    """Build a no-shell transient service command for one guarded client.

    The launch mirrors the clients' shipped registration: the launcher path,
    no arguments, ``CODEGRAPH_ENGINE=1`` and the worktree as the working
    directory. The ``--mcp``/``--stdio`` flags are accepted but have no effect,
    so passing them here would exercise an invocation no client performs and
    leave the empty-argument path unproven.

    Parameters
    ----------
    unit
        Unique transient service unit name.
    repository
        Working directory inherited by the guarded client.

    Returns
    -------
    list[str]
        Command arguments that run as the owner and keep the client in the
        simulated Lody slice of the owner's user manager.
    """
    return owner_argv([
        "/usr/bin/systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "--quiet",
        "--service-type=exec",
        f"--slice={SIMULATION_SLICE}",
        f"--unit={unit}",
        f"--working-directory={repository}",
        "--setenv=CODEGRAPH_ENGINE=1",
        str(LAUNCHER),
    ])


def run_down_client(index: int, repository: pathlib.Path) -> None:
    """Require a client service to fail without MCP output while the unit is down.

    Parameters
    ----------
    index
        Unique suffix for this transient client service.
    repository
        Ordinary or linked Git worktree used as the launch directory.

    Raises
    ------
    RuntimeError
        If the client starts successfully while the unit is down or writes
        unexpected MCP output.
    """
    unit = f"{CLIENT_PREFIX}down-{index}.service"
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - client argv is explicit and never shell-expanded.
        client_argv(unit, repository),
        input=b"",
        capture_output=True,
        check=False,
        cwd=repository,
        env=runtime_environment(),
        timeout=CLIENT_TIMEOUT_SECONDS,
        shell=False,
    )
    failed_clearly = result.returncode != 0 and DAEMON_UNAVAILABLE in result.stderr
    if not failed_clearly or result.stdout:
        message = (
            f"down client {unit} did not fail clearly: rc={result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
        raise RuntimeError(message)


def start_client(
    index: int, repository: pathlib.Path
) -> tuple[str, subprocess.Popen[bytes]]:
    """Start one active launcher in a transient simulated Lody service.

    Parameters
    ----------
    index
        Unique suffix for the transient client service.
    repository
        Ordinary or linked Git worktree used as the launch directory.

    Returns
    -------
    tuple[str, subprocess.Popen[bytes]]
        Service unit name and process retaining the MCP stdio pipes.
    """
    unit = f"{CLIENT_PREFIX}active-{index}.service"
    # The caller owns this live process and collects its pipes after relay.
    # pylint: disable=consider-using-with
    process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - client argv is explicit and never shell-expanded.
        client_argv(unit, repository),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=repository,
        env=runtime_environment(),
        shell=False,
    )
    client_properties(unit)
    return unit, process


def send_request(process: subprocess.Popen[bytes], request_id: int) -> bytes:
    """Send JSON-RPC and require the stand-in engine's byte-exact response.

    Parameters
    ----------
    process
        Active client process with open MCP pipes.
    request_id
        Response identifier to include in the request.

    Returns
    -------
    bytes
        The exact newline-terminated JSON-RPC response bytes.

    Raises
    ------
    RuntimeError
        If the stdio pipes are absent or the exact response does not arrive.
    """
    if process.stdin is None or process.stdout is None:
        message = "client service did not inherit MCP stdin and stdout"
        raise RuntimeError(message)
    process.stdin.write(JSONRPC_REQUEST + str(request_id).encode() + JSONRPC_METHOD)
    process.stdin.flush()
    ready, _, _ = select.select([process.stdout], [], [], CLIENT_TIMEOUT_SECONDS)
    if not ready:
        message = f"client {request_id} received no JSON-RPC response"
        raise RuntimeError(message)
    response = process.stdout.readline()
    expected = (
        JSONRPC_RESPONSE_PREFIX + str(request_id).encode() + JSONRPC_RESPONSE_SUFFIX
    )
    if response != expected:
        message = (
            f"client {request_id} response changed bytes: "
            f"expected {expected!r}, got {response!r}"
        )
        raise RuntimeError(message)
    return response


def collect_client_result(
    unit: str,
    process: subprocess.Popen[bytes],
    *,
    expected_status: int,
    close_stdin: bool,
) -> tuple[bytes, bytes]:
    """Collect one client's exit and bounded output after EOF or socket loss.

    Parameters
    ----------
    unit
        Transient service name included in failure diagnostics.
    process
        Client process whose MCP pipes are collected.
    expected_status
        Required exit status for the shutdown scenario.
    close_stdin
        Close MCP input to request normal EOF; leave it open for socket loss.

    Returns
    -------
    tuple[bytes, bytes]
        Captured stdout and stderr from the transient client.

    Raises
    ------
    RuntimeError
        If the client returns an unexpected status or loses its output pipes.
    """
    if close_stdin:
        status, stdout, stderr = _finish_client_after_eof(unit, process)
    else:
        status, stdout, stderr = _finish_client_after_disconnect(unit, process)
    if status != expected_status:
        message = (
            f"client service {unit} exited {status}, expected {expected_status}; "
            f"stdout={stdout!r}, stderr={stderr!r}"
        )
        raise RuntimeError(message)
    return stdout, stderr


def _finish_client_after_eof(
    unit: str,
    process: subprocess.Popen[bytes],
) -> tuple[int, bytes, bytes]:
    """Close MCP input, drain both outputs, then collect the normal exit.

    Returns
    -------
    tuple[int, bytes, bytes]
        Exit status, stdout, and stderr in that order.
    """
    if process.stdin is not None:
        process.stdin.close()
    stdout, stderr = _read_client_output(unit, process)
    status = process.wait(timeout=CLIENT_TIMEOUT_SECONDS)
    return status, stdout, stderr


def _finish_client_after_disconnect(
    unit: str,
    process: subprocess.Popen[bytes],
) -> tuple[int, bytes, bytes]:
    """Wait for socket-loss exit before draining its output pipes.

    Returns
    -------
    tuple[int, bytes, bytes]
        Exit status, stdout, and stderr in that order.
    """
    status = process.wait(timeout=CLIENT_TIMEOUT_SECONDS)
    stdout, stderr = _read_client_output(unit, process)
    return status, stdout, stderr


def _read_client_output(
    unit: str,
    process: subprocess.Popen[bytes],
) -> tuple[bytes, bytes]:
    """Read both output streams after requiring the child's capture pipes.

    Returns
    -------
    tuple[bytes, bytes]
        Captured stdout and stderr.

    Raises
    ------
    RuntimeError
        If either child output pipe is absent.
    """
    if process.stdout is None or process.stderr is None:
        message = f"client service {unit} lost its stdio pipes"
        raise RuntimeError(message)
    return process.stdout.read(), process.stderr.read()


def stop_clients(clients: list[tuple[str, subprocess.Popen[bytes]]]) -> None:
    """Close remaining client pipes after an assertion or recovery failure.

    Parameters
    ----------
    clients
        Scope names and process handles for active MCP clients.
    """
    for unit, process in clients:
        if process.poll() is not None:
            continue
        try:
            collect_client_result(
                unit,
                process,
                expected_status=1,
                close_stdin=True,
            )
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=CLIENT_TIMEOUT_SECONDS)
