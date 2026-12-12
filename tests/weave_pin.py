"""The Weave version pin the role installs, read from its single source.

``rust_crates_weave_version`` in the role defaults is the only place the pin
lives; tests that render the role's Jinja expressions import ``WEAVE_PIN`` so
they follow the role rather than repeating the number.
"""

from pathlib import Path

from test_yaml_task_utils import load_yaml_mapping

RUST_CRATES_DEFAULTS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/defaults/main.yml"
)
WEAVE_PIN = str(load_yaml_mapping(RUST_CRATES_DEFAULTS)["rust_crates_weave_version"])
