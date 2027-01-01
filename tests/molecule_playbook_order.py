"""Find a Molecule scenario's playbooks and the order that it runs them in.

Contract tests use this to ask what runs before ``prepare.yml``. Both the files
and the order come from ``molecule.yml`` where it sets them, and otherwise from
Molecule's defaults.
"""

import typing as typ
from pathlib import Path

import yaml

PREPARE_STEP = "prepare"
# Molecule's own order, as far as ``prepare``.
DEFAULT_FIRST_STEPS = ("cleanup", "destroy", "create")
# The files that Molecule takes for playbooks unless it is told otherwise.
DEFAULT_PLAYBOOKS = frozenset({
    *DEFAULT_FIRST_STEPS,
    PREPARE_STEP,
    "converge",
    "side_effect",
    "verify",
})


def _setting(scenario: Path, section: str, key: str) -> object:
    """Return one setting of a scenario's ``molecule.yml``.

    Returns
    -------
    object
        ``None`` when the file, its section or the key is absent.
    """
    path = scenario / "molecule.yml"
    config = yaml.safe_load(path.read_text("utf-8")) if path.is_file() else None
    match config:
        case {**sections}:
            settings = sections.get(section)
            return settings.get(key) if isinstance(settings, dict) else None
        case _:
            return None


def _configured(scenario: Path) -> dict[str, Path]:
    """Return the playbooks that ``provisioner.playbooks`` names, by step.

    Returns
    -------
    dict[str, pathlib.Path]
        Empty when the scenario keeps Molecule's default names.
    """
    playbooks = _setting(scenario, "provisioner", "playbooks")
    if not isinstance(playbooks, dict):
        return {}
    named = typ.cast("dict[str, object]", playbooks)
    return {step: scenario / str(name) for step, name in named.items()}


def _holds_settings(path: Path) -> bool:
    """Return whether a file holds settings, such as ``collections.yml``.

    Returns
    -------
    bool
        True for a mapping, which no playbook is, unless the file has the name
        of a playbook. That one is left for its reader to refuse.
    """
    if path.stem in DEFAULT_PLAYBOOKS:
        return False
    return isinstance(yaml.safe_load(path.read_text("utf-8")), dict)


def scenario_playbooks(scenario: Path) -> list[Path]:
    """Return every playbook that a scenario may run.

    Parameters
    ----------
    scenario
        Scenario directory.

    Returns
    -------
    list[pathlib.Path]
        The ``.yml`` files of the directory, without those that hold settings,
        and the files that ``molecule.yml`` names, sorted.
    """
    named = {path for path in _configured(scenario).values() if path.is_file()}
    beside = {path for path in scenario.glob("*.yml") if not _holds_settings(path)}
    return sorted({path.resolve() for path in beside | named})


def prepare_playbook(scenario: Path) -> Path:
    """Return the playbook that Molecule prepares a scenario with.

    Parameters
    ----------
    scenario
        Scenario directory.

    Returns
    -------
    pathlib.Path
        The configured file, or ``prepare.yml``. It may be absent.
    """
    return _configured(scenario).get(PREPARE_STEP, scenario / "prepare.yml")


def playbooks_before_prepare(scenario: Path) -> list[Path]:
    """Return the playbooks that run before a scenario is prepared.

    Parameters
    ----------
    scenario
        Scenario directory.

    Returns
    -------
    list[pathlib.Path]
        Existing playbooks in the order of ``scenario.test_sequence``. A
        sequence that never prepares puts every one of its playbooks first.
    """
    sequence = _setting(scenario, "scenario", "test_sequence")
    steps: list[str] = list(DEFAULT_FIRST_STEPS)
    if isinstance(sequence, list):
        steps = [str(step) for step in typ.cast("list[object]", sequence)]
        steps = steps[: steps.index(PREPARE_STEP)] if PREPARE_STEP in steps else steps
    configured = _configured(scenario)
    found = (configured.get(step, scenario / f"{step}.yml") for step in steps)
    return [path for path in found if path.is_file()]
