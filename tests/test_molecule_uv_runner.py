"""Regression tests for the uv-managed Molecule runner.

The Makefile's side of the lock: the runner variables a recipe reaches, the
locked projects' manifests, and the scenario defaults a direct invocation
inherits. The workflow's side -- the interpreter version, driver selection,
records and cache keys it declares -- is held by
`tests/test_molecule_workflow_contract.py`, and the resolution comparison
between the recorder and the gate's runner by
`tests/test_molecule_toolchain_record_contract.py`.

See docs/developers-guide.md, "The Molecule toolchain".
"""

from __future__ import annotations

import tomlkit
import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT

MANAGED_UV_PYTHON_PREFERENCE = "only-managed"
ANSIBLE_REQUIREMENTS = REPO_ROOT / "ansible" / "requirements.yml"
# The two locked projects. Named here rather than imported from the lock
# contract so that retargeting a project is a failure in both files rather than
# a silently consistent pair.
MOLECULE_TOOLCHAIN_PROJECT = "tools/molecule"
BDD_PROJECT = "tools/molecule-bdd"
PRERUN_COLLECTION_PREREQUISITES = {"containers.podman", "ansible.posix"}
MOLECULE_DRIVER_DEFAULT = "${CONTAINER_DRIVER:-podman}"


def _collection_names_from_requirements() -> set[str]:
    """Return collection names declared in the global Ansible requirements."""
    content = yaml.safe_load(ANSIBLE_REQUIREMENTS.read_text(encoding="utf-8"))
    collections = content.get("collections", []) if isinstance(content, dict) else []

    return {
        collection["name"]
        for collection in collections
        if isinstance(collection, dict) and isinstance(collection.get("name"), str)
    }


def test_podman_molecule_runner_uses_managed_python() -> None:
    """Podman Molecule must avoid system Python packages leaking into uv venvs.

    The preference is declared in each locked project's manifest rather than as
    a shell prefix on the runner. A prefix is inherited by everything the
    command launches — including the test suites, whose children invoke uv on
    their own behalf — and a leaked preference makes uv refuse the flag forms
    those children pass. Reading the manifests is therefore the assertion that
    the choice is still made, in the place where it has no side effects.
    """
    for project in (MOLECULE_TOOLCHAIN_PROJECT, BDD_PROJECT):
        manifest = tomlkit.parse(
            (REPO_ROOT / project / "pyproject.toml").read_text(encoding="utf-8")
        )
        preference = manifest["tool"]["uv"].get("python-preference")

        assert preference == MANAGED_UV_PYTHON_PREFERENCE, (
            f"{project} must resolve its interpreter from uv's managed set; got "
            f"{preference!r}"
        )


def test_molecule_runner_selects_the_locked_driver_extra() -> None:
    """The runner must select the driver through the locked project's extra.

    The retired form named an unpinned requirement string — ``--with
    'molecule-plugins[<driver>]'`` — which uv resolved afresh on every run, so
    the plugin version behind a scenario was whatever the index held that
    morning. The extra is the same selection expressed against a resolution
    that is committed and verified, so the assertion moved from "the runner
    names the driver" to "the runner selects it from the lock".
    """
    makefile_text = MAKEFILE.read_text(encoding="utf-8")

    required_fragments = (
        "MOLECULE_DRIVER ?=",
        "MOLECULE_DRIVER_CHOICES = podman docker",
        "MOLECULE_TOOLCHAIN_EXTRA ?= $(MOLECULE_DRIVER)",
        "--extra $(MOLECULE_TOOLCHAIN_EXTRA)",
        "--project $(abspath $(MOLECULE_TOOLCHAIN_PROJECT))",
        "--locked",
    )
    assert all(fragment in makefile_text for fragment in required_fragments), (
        "the Molecule runner must select the selected driver's plugin from the lock"
    )
    assert "--with 'molecule-plugins" not in makefile_text, (
        "an unpinned driver requirement reintroduces the resolution this lock removes"
    )


def test_molecule_runner_defaults_draw_from_the_lock() -> None:
    """The bare defaults must resolve the pinned tools, not the caller's PATH.

    The lane's setup step runs ``molecule-dependencies`` on its own, before
    ``make test-podman`` supplies its overrides, and the step that used to
    install a Galaxy client beside it is gone. A default of ``ansible-galaxy``
    would therefore fail on a clean checkout with a command-not-found, after
    the image pull and about a minute into the job, rather than running the
    pinned tool. Asserting the shape of the default is what keeps the two in
    step: the wiring contract proves the *override* reaches the recipe, so a
    bare default passes every other test in this file.
    """
    makefile_text = MAKEFILE.read_text(encoding="utf-8")

    assert "MOLECULE ?= $(MOLECULE_PODMAN_RUN)" in makefile_text, (
        "the default Molecule runner must come from the locked project"
    )
    assert "ANSIBLE_GALAXY ?= $(ANSIBLE_GALAXY_PODMAN_RUN)" in makefile_text, (
        "the default Galaxy client must come from the locked project"
    )


def _molecule_recipe_invocations(makefile_text: str) -> list[str]:
    """Return each Molecule invocation recipe with line continuations joined.

    Makefile recipes span several backslash-continued physical lines; joining
    them yields one logical string per ``$(MOLECULE) test`` invocation so each
    scenario block can be inspected as a whole rather than by aggregate counts.

    Returns
    -------
    list[str]
    Returned value.
    """
    logical_lines: list[str] = []
    buffer: list[str] = []
    for raw_line in makefile_text.splitlines():
        stripped = raw_line.rstrip()
        if stripped.endswith("\\"):
            buffer.append(stripped[:-1].strip())
            continue
        buffer.append(stripped.strip())
        logical_lines.append(" ".join(buffer))
        buffer = []
    if buffer:
        logical_lines.append(" ".join(buffer))
    return [line for line in logical_lines if "$(MOLECULE) test" in line]


def test_molecule_target_exports_driver_to_each_scenario() -> None:
    """Every Molecule invocation must export and pass the selected driver."""
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    invocations = _molecule_recipe_invocations(makefile_text)

    assert invocations, "expected at least one Molecule invocation in the Makefile"
    for invocation in invocations:
        assert "CONTAINER_DRIVER=$(MOLECULE_DRIVER)" in invocation, (
            f"Molecule recipe must export CONTAINER_DRIVER: {invocation}"
        )
        assert "-d $(MOLECULE_DRIVER)" in invocation, (
            f"Molecule recipe must pass -d $(MOLECULE_DRIVER): {invocation}"
        )


def test_molecule_scenarios_keep_static_podman_driver_default() -> None:
    """Direct Molecule invocations should still default to the Podman driver."""
    molecule_files = sorted(REPO_ROOT.glob("ansible/**/molecule/rocky10/molecule.yml"))

    assert molecule_files, "Assertion condition failed"
    for molecule_file in molecule_files:
        scenario = yaml.safe_load(molecule_file.read_text(encoding="utf-8"))

        assert scenario["driver"]["name"] == MOLECULE_DRIVER_DEFAULT, (
            "Assertion condition failed"
        )


def test_global_ansible_requirements_include_prerun_collection_dependencies() -> None:
    """CI should install collections ansible-compat can require during prerun."""
    collection_names = _collection_names_from_requirements()

    assert collection_names >= PRERUN_COLLECTION_PREREQUISITES, (
        "Assertion condition failed"
    )
