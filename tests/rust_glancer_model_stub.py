"""A local stand-in for the model API, so Claude Code can run without credentials.

Claude Code is pointed at this server with ``ANTHROPIC_BASE_URL``. The server
answers every main-turn request with the next scripted tool call, and ends with
a text reply once the script is done. Nothing here talks to a real model, so a
qualification run costs no inference quota and needs no credential.

Only the part of the Messages API that Claude Code's headless mode uses is
implemented: streamed responses carrying text or ``tool_use`` blocks, and the
token-count endpoint. A tool call may be marked retryable, so the stub can wait
out a language server that is still indexing: it repeats the call, with a new
call id and a pause, while the latest result for that call contains a marker
string, up to a fixed number of attempts.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time
import typing as typ
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Requests with this many tools or fewer are Claude Code's side requests, such
# as title generation, and never take a scripted step.
MAIN_TURN_MIN_TOOLS = 4


@dataclasses.dataclass(frozen=True, slots=True)
class ToolStep:
    """One scripted tool call.

    Attributes
    ----------
    tool : str
        Name of the tool Claude Code is asked to call.
    arguments : dict[str, object]
        The tool's input.
    retry_while : tuple[str, ...]
        Markers; while the call's latest result contains any of them, the call
        is repeated. Empty means the call is never repeated.
    max_attempts : int
        Total attempts allowed for a retryable call, the first included.
    pause_seconds : float
        Pause before each repeat.
    """

    tool: str
    arguments: dict[str, object]
    retry_while: tuple[str, ...] = ()
    max_attempts: int = 1
    pause_seconds: float = 0.0


@dataclasses.dataclass(frozen=True, slots=True)
class StepResult:
    """The result text that came back for one scripted call."""

    step: ToolStep
    text: str


@dataclasses.dataclass(slots=True)
class _Pending:
    """The call the stub is waiting on a result for."""

    step_index: int
    call_id: str
    attempt: int


def result_text(block: dict[str, typ.Any]) -> str:
    r"""Return the text of one ``tool_result`` content block.

    Parameters
    ----------
    block : dict[str, Any]
        A ``tool_result`` block from a request's messages.

    Returns
    -------
    str
        The result as text; non-text parts, such as tool references, are
        rendered as JSON so a test can still match on them.

    Examples
    --------
    >>> result_text({"content": "found it"})
    'found it'
    >>> result_text({"content": [{"type": "text", "text": "a"}, {"type": "x"}]})
    'a\n{"type": "x"}'
    """
    content = block.get("content")
    if isinstance(content, str):
        return content
    parts = [
        str(part["text"]) if part.get("type") == "text" else json.dumps(part)
        for part in typ.cast("list[dict[str, typ.Any]]", content or [])
    ]
    return "\n".join(parts)


def _tool_results(body: dict[str, typ.Any]) -> dict[str, str]:
    """Map each tool call id in a request to the text of its latest result.

    Returns
    -------
    dict[str, str]
        The latest result text for every call that has one.
    """
    results: dict[str, str] = {}
    for message in body.get("messages", []):
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                results[str(block["tool_use_id"])] = result_text(block)
    return results


def _sse(events: cabc.Iterable[tuple[str, dict[str, typ.Any]]]) -> bytes:
    """Encode server-sent events.

    Returns
    -------
    bytes
        The events in wire format.
    """
    return b"".join(
        f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in events
    )


def _message_events(
    block: dict[str, typ.Any], stop_reason: str
) -> list[tuple[str, dict[str, typ.Any]]]:
    """Build the event stream for one assistant message holding one block.

    Returns
    -------
    list[tuple[str, dict[str, Any]]]
        The events, in order.
    """
    started: dict[str, typ.Any] = {"type": block["type"]}
    if block["type"] == "text":
        started["text"] = ""
        delta = {"type": "text_delta", "text": block["text"]}
    else:
        started.update(id=block["id"], name=block["name"], input={})
        delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
    message = {
        "id": "msg_stub",
        "type": "message",
        "role": "assistant",
        "model": "stub",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return [
        ("message_start", {"type": "message_start", "message": message}),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": started},
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": delta},
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 5},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]


class ModelStub:
    """A scripted model API served on a loopback port.

    Parameters
    ----------
    steps : Sequence[ToolStep]
        The tool calls to issue, in order.
    after_result : Callable[[ToolStep, str], None] | None
        Called, under the stub's lock, with each step and the result text of
        its call, so a test can observe the host at the moment a result came
        back, for example to list the language server processes alive then.

    Attributes
    ----------
    results : list[StepResult]
        Each call's step and result text, in the order they came back.
    """

    def __init__(
        self,
        steps: cabc.Sequence[ToolStep],
        after_result: cabc.Callable[[ToolStep, str], None] | None = None,
    ) -> None:
        """Prepare the stub with its script; nothing listens until started.

        Parameters
        ----------
        steps
            The scripted tool calls, in order.
        after_result
            An optional callback run with each step and its result text.
        """
        self._steps = list(steps)
        self._after_result = after_result
        self._lock = threading.Lock()
        self._pending: _Pending | None = None
        self._next_step = 0
        self._emitted = 0
        self.results: list[StepResult] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        """The base URL to give Claude Code as ``ANTHROPIC_BASE_URL``."""
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> ModelStub:
        """Start serving.

        Returns
        -------
        ModelStub
            This stub.
        """
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop serving."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        """Build the request handler bound to this stub.

        Returns
        -------
        type[BaseHTTPRequestHandler]
            A handler class that answers from this stub's script.
        """
        stub = self

        class Handler(BaseHTTPRequestHandler):
            """Answer Messages API requests from the stub's script."""

            def log_message(self, format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing] - the stdlib hook's signature
                """Keep the test output free of per-request lines."""

            def do_POST(self) -> None:
                """Answer one POST."""
                length = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                if "count_tokens" in self.path:
                    self._reply(json.dumps({"input_tokens": 1}).encode(), "json")
                else:
                    self._reply(stub.respond(body), "sse")

            def do_GET(self) -> None:
                """Answer model-listing probes with an empty list."""
                self._reply(json.dumps({"data": []}).encode(), "json")

            def _reply(self, data: bytes, kind: str) -> None:
                """Send a complete response."""
                self.send_response(200)
                media = "text/event-stream" if kind == "sse" else "application/json"
                self.send_header("content-type", media)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler

    def respond(self, body: dict[str, typ.Any]) -> bytes:
        """Return the streamed reply to one Messages API request.

        Parameters
        ----------
        body : dict[str, Any]
            The decoded request.

        Returns
        -------
        bytes
            The server-sent events to send.
        """
        is_main_turn = len(body.get("tools", [])) >= MAIN_TURN_MIN_TOOLS
        block: dict[str, typ.Any] = {"type": "text", "text": "ok"}
        stop_reason = "end_turn"
        if is_main_turn:
            with self._lock:
                call = self._next_call(_tool_results(body))
            if call is None:
                block = {"type": "text", "text": "SCRIPT-COMPLETE"}
            else:
                block, stop_reason = call, "tool_use"
        return _sse(_message_events(block, stop_reason))

    def _next_call(self, results: dict[str, str]) -> dict[str, typ.Any] | None:
        """Decide the next call, given the results seen so far (lock held).

        Returns
        -------
        dict[str, Any] | None
            The ``tool_use`` block to send, or ``None`` when the script is done.
        """
        pending = self._pending
        if pending is not None and pending.call_id in results:
            step = self._steps[pending.step_index]
            text = results[pending.call_id]
            self.results.append(StepResult(step, text))
            if self._after_result is not None:
                self._after_result(step, text)
            if self._should_repeat(step, text, pending.attempt):
                time.sleep(step.pause_seconds)
                return self._emit(pending.step_index, pending.attempt + 1)
            self._pending = None
        if self._pending is not None:
            return self._emit(self._pending.step_index, self._pending.attempt)
        if self._next_step >= len(self._steps):
            return None
        self._next_step += 1
        return self._emit(self._next_step - 1, 1)

    @staticmethod
    def _should_repeat(step: ToolStep, text: str, attempt: int) -> bool:
        """Report whether a result calls for another attempt of the same step.

        Returns
        -------
        bool
            True while a retry marker is present and attempts remain.
        """
        return attempt < step.max_attempts and any(
            marker in text for marker in step.retry_while
        )

    def _emit(self, step_index: int, attempt: int) -> dict[str, typ.Any]:
        """Issue (or re-issue) a step under a fresh call id.

        Returns
        -------
        dict[str, Any]
            The ``tool_use`` block to send.
        """
        self._emitted += 1
        call_id = f"toolu_stub_{self._emitted}"
        self._pending = _Pending(step_index, call_id, attempt)
        step = self._steps[step_index]
        return {
            "type": "tool_use",
            "id": call_id,
            "name": step.tool,
            "input": step.arguments,
        }
