"""A converge after a dry run on the same harness must really converge.

ansible-runner keeps the command line it was last given in
``env/cmdline`` under its private data directory and reads it back when a later
run passes none. ``RoleHarness.check`` passes ``--check``, so without clearing
that file every later ``converge`` on the same harness silently ran as a dry
run: it reported changes and made none.
"""

import pathlib

from role_harness import RoleHarness, SuccessfulRoleResult


def test_converge_after_check_writes_the_marker(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    """A real run after a dry run changes the host.

    Parameters
    ----------
    role_harness : RoleHarness
        Fixture: a harness for the example marker role.
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    marker_path = tmp_path / "marker"
    variables: dict[str, object] = {"example_marker_path": str(marker_path)}

    dry_run = role_harness.check(variables)
    assert not marker_path.exists(), "a dry run must not create the marker"
    converged = role_harness.converge(variables)

    assert isinstance(dry_run, SuccessfulRoleResult), dry_run
    assert isinstance(converged, SuccessfulRoleResult), converged
    assert marker_path.exists(), "converge after check must create the marker"
