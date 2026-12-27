"""Property test for the systemd escaping of the cleaner unit's paths.

Whatever supported text a path holds, both command lines of the rendered
service must hand it over as one unchanged argument. The supported alphabet is
every Unicode character except control characters other than tab, surrogates
and noncharacters; the role refuses the rest before it writes the unit
(``tasks/unit_paths.yml``, tested by
``test_rust_cleanup_unit_path_refusal.py``). ``command_argv`` also rejects any
``%`` or ``$`` that systemd would expand.
"""

from __future__ import annotations

from hypothesis import example, given, settings
from hypothesis import strategies as st
from rust_cleanup_cargo_shim_support import SHIM_MARKER
from rust_cleanup_role_support import render_template
from rust_cleanup_systemd_support import command_argv, command_argvs
from test_rust_cleanup_unit_path_refusal import is_supported

# The characters systemd, the shell or the template treats specially are drawn
# often; the rest of the supported alphabet fills in around them.
_CHARACTERS = st.one_of(
    st.sampled_from("\\\"'%$` \t;{}#"),
    st.characters(exclude_categories=("Cc", "Cs")).filter(is_supported),
)
_PATHS = st.text(alphabet=_CHARACTERS, max_size=20).map(lambda tail: f"/{tail}")


@settings(max_examples=500, deadline=None, database=None)
@given(entrypoint=_PATHS, config=_PATHS, cargo=_PATHS)
@example(entrypoint="/a\u2028b", config="/a\u2029b", cargo="/a\tb")
@example(entrypoint='/\\"', config="/%%$$", cargo="/${HOME} %h \\")
def test_every_supported_path_arrives_as_one_argument(
    entrypoint: str, config: str, cargo: str
) -> None:
    """Every command line passes each path through unchanged.

    Parameters
    ----------
    entrypoint : str
        Generated path of the sweep command.
    config : str
        Generated path of the configuration file.
    cargo : str
        Generated path of the Cargo entry.
    """
    unit = render_template(
        "rust-cleanup.service.j2",
        rust_cleanup_entrypoint=entrypoint,
        rust_cleanup_manage_scan_roots=True,
        rust_cleanup_config_path=config,
        rust_cleanup_lease_cargo=True,
        rust_cleanup_cargo_shim_path=cargo,
        rust_cleanup_cargo_shim_marker=SHIM_MARKER,
        rust_cleanup_shim_repair=f"{cargo}-repair",
    )

    sweep = command_argv(unit, "ExecStart")[3:]
    repair, check = command_argvs(unit, "ExecStartPre")

    assert sweep == ["rust-cleanup", entrypoint, "--config", config], (
        f"the sweep's paths changed: {sweep!r}"
    )
    assert repair[1:] == [f"{cargo}-repair"], f"the repair's path changed: {repair!r}"
    assert check[3:] == ["check", SHIM_MARKER, cargo], (
        f"the drift check's path changed: {check!r}"
    )
