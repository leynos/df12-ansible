"""The Molecule scenario targets the Makefile schedules, public and private.

The public Makefile schedules the public scenarios. The private ``site.mk``
adds its own scenario at a fixed position through
``SITE_MOLECULE_SCENARIO_TARGETS``. The expectation is written out here, rather
than read from the Makefile, so a scenario dropped from either layer fails the
contract tests; an exported tree, which has no ``site.mk``, expects only the
public targets.
"""

from __future__ import annotations

from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT

PUBLIC_MOLECULE_SCENARIO_TARGETS = (
    "molecule-scenario-packages-rocky10",
    "molecule-scenario-packages-rocky10-gh-clean",
    "molecule-scenario-packages-rocky10-gh-epel-current",
    "molecule-scenario-packages-rocky10-gh-migration",
    "molecule-scenario-packages-rocky10-gh-local-origin",
    "molecule-scenario-packages-rocky10-gh-opt-out",
    "molecule-scenario-packages-rocky10-gh-partial-keyring",
    "molecule-scenario-system-rocky10",
    "molecule-scenario-system-rocky10-forwarding",
    "molecule-scenario-shellcheck-rocky10",
    "molecule-scenario-shellcheck-rocky10-link",
    "molecule-scenario-infra-tools-rocky10",
    "molecule-scenario-infra-tools-rocky10-update",
    "molecule-scenario-user-rocky10",
    "molecule-scenario-bash-completion-rocky10",
    "molecule-scenario-sccache-user-rocky10",
    "molecule-scenario-agent-tools-rocky10",
    "molecule-scenario-agent-tools-rocky10-codegraph-daemon",
    "molecule-scenario-uv-tools-rocky10",
    "molecule-scenario-node-packages-rocky10",
    "molecule-scenario-mcp-cli-rocky10",
    "molecule-scenario-paths-rocky10",
    "molecule-scenario-rustup-rocky10",
    "molecule-scenario-rust-crates-rocky10",
    "molecule-scenario-rust-cleanup-rocky10",
    "molecule-scenario-rust-glancer-rocky10",
    "molecule-scenario-lody-diagnostics-rocky10",
    "molecule-scenario-vk-watch-rocky10",
    "molecule-scenario-dafny-rocky10",
    "molecule-scenario-dafny-rocky10-update",
    "molecule-scenario-coderabbit-cli-rocky10",
    "molecule-scenario-cursor-cli-rocky10",
    "molecule-scenario-deepseek-tui-rocky10",
    "molecule-scenario-goose-rocky10",
    "molecule-scenario-guildmaster-rocky10",
    "molecule-scenario-admission-rocky10",
    "molecule-scenario-admission-rocky10-manager-refresh",
)
# The private Playwright migration scenario sits after the CodeGraph scenario in
# the scheduled order, where ``SITE_MOLECULE_SCENARIO_TARGETS`` places it.
SITE_MOLECULE_SCENARIO_TARGET = (
    "molecule-scenario-agent-tools-playwright-migration-rocky10"
)
SITE_MAKEFILE = REPO_ROOT / "site.mk"
_SITE_ANCHOR = "molecule-scenario-agent-tools-rocky10-codegraph-daemon"


def _scheduled_targets() -> tuple[str, ...]:
    """Return the scheduled scenario targets in order, with the site's when present.

    An exported tree has no ``site.mk``, so it schedules the public targets only.

    Returns
    -------
    tuple[str, ...]
        The scheduled targets, in scheduling order.
    """
    if not SITE_MAKEFILE.is_file():
        return PUBLIC_MOLECULE_SCENARIO_TARGETS
    anchor = PUBLIC_MOLECULE_SCENARIO_TARGETS.index(_SITE_ANCHOR) + 1
    return (
        *PUBLIC_MOLECULE_SCENARIO_TARGETS[:anchor],
        SITE_MOLECULE_SCENARIO_TARGET,
        *PUBLIC_MOLECULE_SCENARIO_TARGETS[anchor:],
    )


MOLECULE_SCENARIO_TARGETS = _scheduled_targets()


def combined_makefile_text() -> str:
    """Return the Makefile text with ``site.mk`` appended when it exists.

    Returns
    -------
    str
        The text of every Make file that declares scenario targets.
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    if SITE_MAKEFILE.is_file():
        text += "\n" + SITE_MAKEFILE.read_text(encoding="utf-8")
    return text
