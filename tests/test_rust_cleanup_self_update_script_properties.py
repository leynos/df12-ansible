"""No settings file makes the self-update reader break its exit contract.

Whatever the bytes, it prints a known mode and succeeds, or gives one line and
status 1. The script runs in this process, where ``sys.exit`` with a message is
what the interpreter turns into that line and status.
"""

from __future__ import annotations

import contextlib
import io
import json
import runpy
import sys
import tempfile
from pathlib import Path
from unittest import mock

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from rust_cleanup_role_support import ROLE

_SCRIPT = ROLE / "files/read_auto_self_update.py"
_MODES = ("enable", "disable", "check-only")

_VALUES = st.one_of(
    # JSON's string escapes are TOML's, so this reaches newlines and controls.
    st.text().map(json.dumps),
    st.sampled_from([json.dumps(mode) for mode in _MODES]),
    st.integers().map(str),
    st.integers(min_value=1, max_value=30_000).map(lambda n: "0x" + "f" * n),
    st.integers(min_value=1, max_value=30_000).map(lambda n: "9" * n),
    st.integers(min_value=1, max_value=5_000).map(lambda n: "[" * n + "]" * n),
    st.sampled_from(["true", "1979-05-27", "{}", "[1, 'a']", "'a'"]),
    st.text(),
)
_FILES = st.one_of(
    st.binary(),
    st.text().map(lambda text: text.encode("utf-8", "surrogatepass")),
    _VALUES.map(
        lambda value: f"auto_self_update = {value}\n".encode("utf-8", "surrogatepass")
    ),
)


def _run(path: Path) -> tuple[object, str]:
    """Run the script on ``path``; return its exit argument and output."""
    output = io.StringIO()
    status: object = 0
    with (
        mock.patch.object(sys, "argv", ["-", str(path)]),
        contextlib.redirect_stdout(output),
    ):
        try:
            runpy.run_path(str(_SCRIPT), run_name="__main__")
        except SystemExit as stop:
            status = stop.code
    return status, output.getvalue()


@settings(
    max_examples=400,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(content=_FILES)
@example(content=b'auto_self_update = "\xff"')
@example(content=b'auto_self_update = "a\\nb\\u0000"')
@example(content=b"auto_self_update = " + b"[" * 100_000)
@example(content=b"auto_self_update = 0x" + b"f" * 20_000)
@example(content=b"x = " + b"9" * 5_000)
def test_any_file_gives_a_mode_or_one_line(content: bytes) -> None:
    """Success prints a known mode; failure prints one line and nothing else.

    Parameters
    ----------
    content : bytes
        The settings file.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.toml"
        path.write_bytes(content)

        status, output = _run(path)

    if status == 0:
        assert output in {f"{mode}\n" for mode in _MODES}, f"printed {output!r}"
    else:
        assert isinstance(status, str), f"not the one-line failure: {status!r}"
        assert status.startswith(f"cannot read {path}: "), status
        assert status.splitlines() == [status], f"more than one line: {status!r}"
        assert not output, f"printed on failure: {output!r}"
