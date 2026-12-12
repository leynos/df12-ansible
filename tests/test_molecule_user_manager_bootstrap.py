"""Contract tests for the shared systemd user-manager bootstrap.

Scenarios declaring ``molecule_support_user_manager_uid`` must start the real
user manager through the shared support role. Discovery and validation live in
:mod:`molecule_user_manager_bootstrap_contract`; the real scenarios, the shared
task file's structure, and synthetic trees proving the validator rejects a
non-compliant fixture are all covered here.
"""

import collections.abc as cabc
import copy
import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml
from molecule_rocky10_bootstrap_contract import REPO_ROOT
from molecule_user_manager_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    BOOTSTRAP_TASKS_FROM,
    CAPABILITY_VARIABLE,
    discover_user_manager_scenarios,
    load_shared_block,
    scenario_violations,
    shared_task_violations,
)

SCENARIOS = discover_user_manager_scenarios(REPO_ROOT)
_MOLECULE_YML = f"""\
---
provisioner:
  name: ansible
  inventory:
    group_vars:
      all:
        {CAPABILITY_VARIABLE}: 0
"""
_ENVIRONMENT = f'  environment:\n    XDG_RUNTIME_DIR: "/run/user/{{{{ {CAPABILITY_VARIABLE} }}}}"\n'
_BOOTSTRAP = (
    f"    - name: Bootstrap the systemd user manager\n"
    f"      ansible.builtin.include_role:\n        name: {BOOTSTRAP_ROLE}\n"
    f"        tasks_from: {BOOTSTRAP_TASKS_FROM}\n"
)
_INLINE_START = (
    "    - name: Start manager\n      ansible.builtin.systemd:\n"
    "        name: user@0.service\n        state: started\n"
)


def _play(tasks: str, environment: str = _ENVIRONMENT) -> str:
    """Return a one-play playbook around *tasks*."""
    return f"---\n- name: Play\n  hosts: all\n{environment}\n  tasks:\n{tasks}"


def _scenario(root: Path, prepare_tasks: str, environment: str = _ENVIRONMENT) -> Path:
    """Write a synthetic scenario and return its ``molecule.yml``."""
    directory = root / "ansible/roles/demo/molecule/demo"
    directory.mkdir(parents=True)
    (directory / "molecule.yml").write_text(_MOLECULE_YML, encoding="utf-8")
    (directory / "prepare.yml").write_text(_play(prepare_tasks), encoding="utf-8")
    for name in ("converge.yml", "verify.yml"):
        body = _play("    - ansible.builtin.ping:\n", environment)
        (directory / name).write_text(body, encoding="utf-8")
    return directory / "molecule.yml"


def test_the_codegraph_daemon_scenario_declares_the_capability() -> None:
    """Discovery must find the scenario that motivated the bootstrap."""
    names = {path.parent.name for path in SCENARIOS}

    assert "rocky10-codegraph-daemon" in names, (
        "a scenario that needs a real user manager must declare the capability"
    )


@pytest.mark.parametrize("molecule_yml", SCENARIOS, ids=lambda p: p.parent.name)
def test_declaring_scenarios_use_the_shared_bootstrap(molecule_yml: Path) -> None:
    """Every discovered scenario satisfies the shared-bootstrap contract."""
    assert not scenario_violations(molecule_yml), (
        f"{molecule_yml.parent.name} must bootstrap the user manager through "
        f"{BOOTSTRAP_ROLE} tasks_from={BOOTSTRAP_TASKS_FROM}"
    )


def test_the_shared_bootstrap_satisfies_its_structural_contract() -> None:
    """Start, wait, probe, then diagnostics and the original failure."""
    assert not shared_task_violations(load_shared_block()), (
        "the shared bootstrap must prove readiness and propagate its failure"
    )


def test_a_compliant_synthetic_scenario_passes(tmp_path: Path) -> None:
    """The positive control proves the validator can accept a scenario."""
    assert not scenario_violations(_scenario(tmp_path, _BOOTSTRAP)), (
        "a scenario using the shared bootstrap must satisfy the contract"
    )


def test_a_new_scenario_without_the_bootstrap_is_rejected(tmp_path: Path) -> None:
    """A newly declared scenario cannot bypass the shared setup."""
    molecule_yml = _scenario(tmp_path, "    - ansible.builtin.ping:\n")

    assert molecule_yml in discover_user_manager_scenarios(tmp_path), (
        "the new scenario must be discovered from its declaration"
    )
    assert scenario_violations(molecule_yml), (
        "a declaring scenario without the shared include must fail"
    )


def test_an_inline_user_manager_start_is_rejected(tmp_path: Path) -> None:
    """Starting user@ inside prepare.yml duplicates the shared bootstrap."""
    assert scenario_violations(_scenario(tmp_path, _BOOTSTRAP + _INLINE_START)), (
        "an inline user@ start beside the bootstrap must fail the contract"
    )


def test_a_hard_coded_runtime_directory_is_rejected(tmp_path: Path) -> None:
    """The runtime directory must follow the declared UID."""
    literal = '  environment:\n    XDG_RUNTIME_DIR: "/run/user/0"\n'

    assert scenario_violations(_scenario(tmp_path, _BOOTSTRAP, literal)), (
        "a literal /run/user/0 must fail once the UID is parameterized"
    )


type _Mutation = tuple[str, cabc.Callable[[dict[str, typ.Any]], None]]


def _block_mutations() -> list[_Mutation]:
    """Return breakages of how the block starts the manager."""

    def keep_logind_masked(task: dict[str, typ.Any]) -> None:
        """Leave systemd-logind masked, as the base image ships it."""
        task["block"][0]["ansible.builtin.systemd"]["masked"] = True

    def start_manager_first(task: dict[str, typ.Any]) -> None:
        """Start the user manager before logind is unmasked."""
        task["block"].insert(0, task["block"].pop(3))

    def drop_pam_override(task: dict[str, typ.Any]) -> None:
        """Start the manager without the account-phase overlay."""
        task["block"].pop(2)

    def swap_probe(task: dict[str, typ.Any]) -> None:
        """Run the readiness probe before the start."""
        task["block"].reverse()

    def ignore_errors(task: dict[str, typ.Any]) -> None:
        """Hide a start failure with ignore_errors."""
        task["block"][0]["ignore_errors"] = True

    return [
        ("logind-stays-masked", keep_logind_masked),
        ("manager-before-logind", start_manager_first),
        ("no-pam-override", drop_pam_override),
        ("probe-before-start", swap_probe),
        ("ignore-errors", ignore_errors),
    ]


def _rescue_mutations() -> list[_Mutation]:
    """Return breakages of how the rescue propagates the failure."""

    def drop_fail(task: dict[str, typ.Any]) -> None:
        """Remove the final failing task."""
        task["rescue"].pop()

    def lose_original(task: dict[str, typ.Any]) -> None:
        """Drop the remembered original error from the failure."""
        task["rescue"][-1]["ansible.builtin.fail"]["msg"] = "failed"

    def drop_diagnostics(task: dict[str, typ.Any]) -> None:
        """Remove every diagnostic task from the rescue."""
        task["rescue"] = [task["rescue"][0], task["rescue"][-1]]

    return [
        ("no-final-fail", drop_fail),
        ("original-error-lost", lose_original),
        ("no-diagnostics", drop_diagnostics),
    ]


def _mutations() -> list[_Mutation]:
    """Return every named in-place breakage of the shared bootstrap."""
    return [*_block_mutations(), *_rescue_mutations()]


@pytest.mark.parametrize(
    ("label", "mutate"), _mutations(), ids=[label for label, _ in _mutations()]
)
def test_a_broken_shared_bootstrap_is_rejected(
    label: str, mutate: cabc.Callable[[dict[str, typ.Any]], None]
) -> None:
    """Each structural breakage of the shared tasks must be reported."""
    broken = copy.deepcopy(load_shared_block())
    mutate(typ.cast("dict[str, typ.Any]", broken))

    assert shared_task_violations(broken), f"{label} must violate the contract"


def test_the_rescue_diagnostics_render_without_a_resolved_account() -> None:
    """The diagnostics must render when the account was never looked up.

    A root run skips the getent task, and a failure before it -- the 224/PAM
    failure the bootstrap explains -- leaves ``getent_passwd`` undefined.
    ``first`` runs before ``default``, so a fallback applied to the filtered
    value would never be reached and the loop would fail to render, replacing
    the real error with a template error.
    """
    block = load_shared_block()
    rescue = typ.cast("list[dict[str, typ.Any]]", block["rescue"])
    diagnostics = next(task for task in rescue if "ansible.builtin.command" in task)
    getent_entries = [
        typ.cast("list[str]", entry["argv"])
        for entry in typ.cast("list[dict[str, typ.Any]]", diagnostics["loop"])
        if entry["argv"][:1] == ["getent"]
    ]

    assert len(getent_entries) == 2, "passwd and shadow must both be diagnosed"
    for entry in getent_entries:
        account = entry[2]
        assert "default({" in account and "| first }}" in account, (
            "the fallback must wrap the mapping, so an undefined fact renders"
        )
        assert "| first | default" not in account, (
            "filtering before the fallback cannot survive an undefined fact"
        )

    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    for entry in getent_entries:
        rendered = environment.from_string(entry[2]).render(ansible_facts={})
        assert rendered.strip() == "nobody", (
            f"an unresolved account must render a real name; got {rendered!r}"
        )
    resolved = {"getent_passwd": {"builder": ["x", "1000", "1000", "Builder"]}}
    assert (
        environment
        .from_string(getent_entries[0][2])
        .render(ansible_facts=resolved)
        .strip()
        == "builder"
    ), "a resolved account must still be named rather than falling back"


def test_the_shared_file_parses_as_a_task_list() -> None:
    """Guard the loader's assumption that the file is plain YAML."""
    path = REPO_ROOT / (
        "ansible/ansible_collections/df12/agent_configs/roles/"
        "molecule_support/tasks/user_manager_bootstrap.yml"
    )

    assert isinstance(yaml.safe_load(path.read_text(encoding="utf-8")), list), (
        "the shared bootstrap must be a task list"
    )
