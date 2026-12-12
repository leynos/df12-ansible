"""Repository paths for the ``rust_crates`` Rocky 10 Molecule scenario.

Both the scenario contract tests and the fake Cargo failure tests need these
paths. Keeping them here lets each test module import them from a plain
helper rather than from a sibling ``test_*`` module, so importing one test
module never drags in another's collection.
"""

from coderabbit_cli_test_utils import REPO_ROOT

SCENARIO_DIR = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/molecule/rocky10"
)
FAKE_CARGO = SCENARIO_DIR / "files/fake-cargo.py"
