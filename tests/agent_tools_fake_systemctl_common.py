"""Shared constants and state for the fake systemd manager.

The fake executable cannot import repository modules at runtime, so the
modules beside it in ``fake-bin`` form a small self-contained package. This
module holds the parts both the legacy responses and the strict CodeGraph
engine model need.
"""

import dataclasses

CODEGRAPH_UNIT = "codegraph-daemon.service"
LODY_UNIT = "lody-daemon.service"
# The engine is a *system* unit running as its own UID, so the launcher queries
# the system manager. The retired user unit above stays because the role must
# still be able to observe and remove it.
ENGINE_UNIT = "codegraph-engine.service"
ENGINE_LIVENESS_TIMER = "codegraph-engine-liveness.timer"
FAKE_SYSTEMCTL_LOG_ENV = "AGENT_TOOLS_FAKE_SYSTEMCTL_LOG"
FAKE_SYSTEMCTL_STATE_ENV = "AGENT_TOOLS_FAKE_SYSTEMCTL_STATE"
FAKE_SYSTEMCTL_STATE_FILE = "systemctl-state.json"
FAKE_SYSTEMCTL_RUNTIME_ENV = "AGENT_TOOLS_FAKE_RUNTIME_DIR"
ENGINE_USER_SCOPE_MESSAGE = (
    f"fake systemctl: {ENGINE_UNIT} is a system unit; a --user request for it "
    "is a regression"
)
ENGINE_USER_SCOPE_REFUSAL = ((), (ENGINE_USER_SCOPE_MESSAGE,), 1)
FAKE_SYSTEMCTL_OPTIONS_CONFLICT = (
    "provide either fake systemctl state or options, not both"
)


@dataclasses.dataclass(frozen=True, slots=True)
class FakeEngineModel:
    """Fixture-owned engine units for the strict fake manager.

    Parameters
    ----------
    unit_files : dict[str, str]
        Unit name to the fixture file whose existence decides presence.
    strict : bool, default=True
        Refuse lifecycle commands for absent units and commands outside the
        modelled set, recording each refusal as a violation.
    violations_log : str | None, default=None
        JSON-lines file receiving refused argument vectors.
    initial_states : dict[str, dict[str, object]] | None, default=None
        Per-unit initial ``runtime`` and ``enabled`` values used until a
        transition persists its own state.
    """

    unit_files: dict[str, str]
    strict: bool = True
    violations_log: str | None = None
    initial_states: dict[str, dict[str, object]] | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class FakeSystemctlState:
    """Reported states for the fake ``systemctl`` executable.

    Parameters
    ----------
    runtime_state : str, default="active"
        Legacy runtime state for the retired user unit and the engine.
    unit_file_state : str | None, default=None
        Legacy ``is-enabled`` result for the retired user unit.
    lody_runtime_state : str, default="active"
        Runtime state reported for the Lody user service.
    show_properties : dict[str, str] | None, default=None
        Launcher overrides for the CodeGraph ``show`` properties.
    engine_model : FakeEngineModel | None, default=None
        Fixture-owned engine units. When set, the model answers every
        systemctl call instead of the legacy fixed responses.
    engine_units : dict[str, dict[str, object]] | None, default=None
        Persisted runtime and enablement transitions. The fake rewrites this
        field; tests read it through the factory.
    """

    runtime_state: str = "active"
    unit_file_state: str | None = None
    lody_runtime_state: str = "active"
    show_properties: dict[str, str] | None = None
    engine_model: FakeEngineModel | None = None
    engine_units: dict[str, dict[str, object]] | None = None


FakeSystemctlOptions = FakeSystemctlState
