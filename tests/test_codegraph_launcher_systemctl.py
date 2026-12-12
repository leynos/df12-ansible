"""Tests for trusted systemctl identity lookup in the CodeGraph launcher.

Run with::

    uv run pytest tests/test_codegraph_launcher_systemctl.py
"""

from __future__ import annotations

import os
import pathlib

from agent_tools_fake_systemctl_factory import read_systemctl_calls
from codegraph_launcher_engine_utils import (
    configure_engine,
    create_git_repository,
    start_stand_in_engine,
    stop_stand_in_engine,
)
from codegraph_launcher_test_utils import (
    LauncherInvocation,
    create_launcher_harness,
    lody_workspace_path,
    run_launcher,
)


def test_systemctl_lookup_ignores_a_client_controlled_path(
    tmp_path: pathlib.Path,
) -> None:
    """An inherited PATH entry cannot replace the trusted unit query."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine)
        planted_bin = harness.root / "planted-bin"
        planted_bin.mkdir()
        planted_systemctl = planted_bin / "systemctl"
        planted_log = harness.root / "planted-systemctl.log"
        planted_systemctl.write_text(
            "#!/bin/sh\nprintf 'called\\n' > \"$CODEGRAPH_PLANTED_SYSTEMCTL_LOG\"\n"
            "exit 1\n",
            encoding="utf-8",
        )
        planted_systemctl.chmod(0o755)
        environment = dict(harness.environment)
        environment["PATH"] = os.pathsep.join((str(planted_bin), environment["PATH"]))
        environment["CODEGRAPH_PLANTED_SYSTEMCTL_LOG"] = str(planted_log)

        result = run_launcher(
            harness,
            LauncherInvocation(cwd=repository),
            environment=environment,
        )

        assert result.returncode == 0, result.stderr.decode()
        assert not planted_log.exists(), (
            "unit identity must come from the fixed executable path"
        )
        assert len(read_systemctl_calls(harness.systemctl_log)) == 1, (
            "the fixed systemctl executable must answer the bounded query"
        )
    finally:
        stop_stand_in_engine(engine)
