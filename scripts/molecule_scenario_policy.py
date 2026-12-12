"""Define immutable policy for bounded Molecule scenario scheduling.

The module holds pure decisions only: worker counts, scenario identities,
cleanup target mapping, and the commands and log names a run is made of. Host
facts arrive as arguments and the results are domain values that adapters
translate, so nothing here reads the process environment, the filesystem, child
processes, or signals, and every function is deterministic and unit-testable
without infrastructure.
"""

import dataclasses
import hashlib
import re

MAX_SUFFIX_LENGTH = 40
MAX_IDENTIFIER_LENGTH = 64
IDENTIFIER_DIGEST_LENGTH = 8
# A digest needs a separator and at least one visible character, otherwise the
# function could bound the result but no longer tell two raw values apart.
IDENTIFIER_MIN_LENGTH = IDENTIFIER_DIGEST_LENGTH + 2
FALLBACK_IDENTIFIER = "scenario"
CPU_DIVISOR = 3
MIN_WORKERS = 2
MAX_WORKERS = 10
SAFE_NAME_PATTERN = re.compile(r"[^A-Za-z0-9_.-]+")
CPU_COUNT_ERROR = "cpu_count must be at least one"
ORDINAL_ERROR = "ordinal must not be negative"
IDENTIFIER_LIMIT_ERROR = f"limit must be at least {IDENTIFIER_MIN_LENGTH}"
CLEANUP_TARGET_ERROR = "not a private scenario target"
SCENARIO_TARGET_PREFIX = "molecule-scenario-"
CLEANUP_TARGET_PREFIX = "molecule-cleanup-"


class SchedulerError(RuntimeError):
    """Report a domain failure of the scenario scheduler.

    Catching this base keeps callers at the scheduler boundary: a further
    domain failure joins the family without every ``except`` clause widening to
    a built-in, while an unexpected ``RuntimeError`` still surfaces as a defect
    rather than being absorbed as one more scenario outcome.
    """


class ScenarioStartError(SchedulerError):
    """Report that a scenario's child process could not be launched.

    A launch failure is a domain outcome rather than an adapter detail: the
    scheduler records a start failure and stops admitting scenarios, while a
    storage failure such as an unopenable log must still surface as its own
    error. Translating at the point of launch keeps those two apart instead of
    letting one ``except OSError`` conflate them.

    The details travel as attributes as well as prose, so a caller at the
    scheduler boundary can name the scenario and the reason without parsing the
    message.

    Parameters
    ----------
    target:
        Private Make target whose child process could not be launched.
    reason:
        Description of the launch failure, taken from the adapter's
        :class:`OSError`.

    Attributes
    ----------
    target : str
        Private ``molecule-scenario-*`` target that could not be started.
    reason : str
        Why the child process could not be launched.
    """

    def __init__(self, target: str, reason: str) -> None:
        """Record the scenario that would not start and the reason why."""
        super().__init__(f"Unable to start {target}: {reason}")
        self.target = target
        self.reason = reason


@dataclasses.dataclass(frozen=True, slots=True)
class RunnerConfig:
    """Configuration for one bounded scenario run.

    Parameters
    ----------
    jobs:
        Maximum number of active scenario processes.
    run_suffix:
        Unique identity inherited from the top-level Make invocation.
    make:
        Make executable used to invoke private scenario targets.
    targets:
        Ordered private Make targets to schedule.
    """

    jobs: int
    run_suffix: str
    make: str
    targets: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class ScenarioCommand:
    """Name one private Make target to invoke for a scenario.

    The command is a domain value: it names the program, the target, and the
    identity the scenario's containers carry, and says nothing about how a
    process platform renders or launches it. An adapter turns it into an
    argument vector and the environment variables the Makefile reads.

    Parameters
    ----------
    program:
        Make executable that owns the private targets.
    target:
        Private ``molecule-scenario-*`` or ``molecule-cleanup-*`` target.
    suffix:
        Bounded instance identity the scenario's containers are named after.
    """

    program: str
    target: str
    suffix: str


def scenario_command(
    config: RunnerConfig, target: str, ordinal: int
) -> ScenarioCommand:
    """Return the command that runs *target* for the scenario at *ordinal*.

    The suffix is derived from the run identity and the ordinal here, so a
    scenario and its matching destroy target are handed the same one.

    Parameters
    ----------
    config:
        Scheduler configuration naming the Make executable and run identity.
    target:
        Private Make target to invoke.
    ordinal:
        Zero-based scenario position within the run.

    Returns
    -------
    ScenarioCommand
        Command naming the program, the target, and the scenario's instance
        suffix.

    Examples
    --------
    >>> config = RunnerConfig(
    ...     jobs=1,
    ...     run_suffix="agent-one-101",
    ...     make="make",
    ...     targets=("molecule-scenario-packages-rocky10",),
    ... )
    >>> command = scenario_command(
    ...     config, "molecule-scenario-packages-rocky10", 0
    ... )
    >>> (command.program, command.target, command.suffix)
    ('make', 'molecule-scenario-packages-rocky10', 'agent-one-101-s01')
    """
    return ScenarioCommand(
        program=config.make,
        target=target,
        suffix=scenario_suffix(config.run_suffix, ordinal),
    )


def bounded_identifier(value: str, *, limit: int = MAX_IDENTIFIER_LENGTH) -> str:
    """Return a safe, bounded name that still identifies *value*.

    Two distinct raw values must never collapse onto one identifier. Sanitising
    can merge them (``a/b`` and ``a-b`` both sanitise to ``a-b``), stripping
    dashes and the empty-string fallback are equally lossy, and truncation
    discards characters outright. Whenever the sanitised value is not a faithful
    representation of *value*, a short digest of the raw value is appended
    before truncation so the identifier stays unique.

    Parameters
    ----------
    value:
        Raw identity, such as a Make target name or a retained log stem.
    limit:
        Maximum length of the returned identifier. Distinct raw values are
        guaranteed to stay distinct only when *limit* is at least
        ``IDENTIFIER_MIN_LENGTH``, which is the smallest length that can carry
        a digest and a separator.

    Returns
    -------
    str
        Container-safe identifier no longer than *limit* characters.

    Raises
    ------
    ValueError
        If *limit* is below ``IDENTIFIER_MIN_LENGTH``.

    Examples
    --------
    >>> bounded_identifier("molecule-scenario-goose-rocky10")
    'molecule-scenario-goose-rocky10'
    """
    if limit < IDENTIFIER_MIN_LENGTH:
        raise ValueError(IDENTIFIER_LIMIT_ERROR)
    safe_value = SAFE_NAME_PATTERN.sub("-", value).strip("-") or FALLBACK_IDENTIFIER
    if safe_value == value and len(safe_value) <= limit:
        return safe_value
    digest = hashlib.sha256(value.encode()).hexdigest()[:IDENTIFIER_DIGEST_LENGTH]
    visible_length = limit - len(digest) - 1
    return f"{safe_value[:visible_length]}-{digest}"


def default_worker_count(cpu_count: int) -> int:
    """Return the bounded CPU-scaled Molecule worker count.

    The floor keeps even a small host overlapping rather than serial, and the
    cap bounds the load one run can put on a large host; between the two the
    count grows by one worker for every three processors.

    Parameters
    ----------
    cpu_count:
        Available processor count, discovered by the caller and passed in so
        this decision stays a pure function of a host fact.

    Returns
    -------
    int
        ``max(2, min(10, cpu_count // 3))``.

    Raises
    ------
    ValueError
        If *cpu_count* is less than one.

    Examples
    --------
    >>> default_worker_count(24)
    8
    >>> default_worker_count(32)
    10
    >>> default_worker_count(4)
    2
    """
    if cpu_count < 1:
        raise ValueError(CPU_COUNT_ERROR)
    return max(MIN_WORKERS, min(MAX_WORKERS, cpu_count // CPU_DIVISOR))


def scenario_suffix(run_suffix: str, ordinal: int) -> str:
    """Derive a safe, bounded suffix for one scenario.

    Two distinct top-level identities must never collapse onto the same
    scenario suffix. Sanitising a run identity can make it collide with an
    already-safe identity (``a/b`` sanitises to ``a-b``), stripping dashes and
    substituting the empty-string fallback are equally lossy, and truncation
    discards characters outright. Whenever the sanitised identity is not a
    faithful representation of *run_suffix*, a short digest of the raw
    identity is appended before truncation so the suffix stays unique.

    Parameters
    ----------
    run_suffix:
        Top-level run identity generated by the Makefile or supplied by the
        operator.
    ordinal:
        Zero-based scenario position within the run.

    Returns
    -------
    str
        Container-safe scenario identity no longer than 40 characters.

    Raises
    ------
    ValueError
        If *ordinal* is negative.

    Examples
    --------
    >>> scenario_suffix("agent-one-101", 0)
    'agent-one-101-s01'
    """
    if ordinal < 0:
        raise ValueError(ORDINAL_ERROR)
    safe_run_suffix = SAFE_NAME_PATTERN.sub("-", run_suffix).strip("-") or "run"
    scenario_token = f"-s{ordinal + 1:02d}"
    available_length = MAX_SUFFIX_LENGTH - len(scenario_token)
    if safe_run_suffix != run_suffix or len(safe_run_suffix) > available_length:
        digest = hashlib.sha256(run_suffix.encode()).hexdigest()[:8]
        visible_length = available_length - len(digest) - 1
        safe_run_suffix = f"{safe_run_suffix[:visible_length]}-{digest}"
    return f"{safe_run_suffix}{scenario_token}"


def scenario_cleanup_target(scenario_target: str) -> str:
    """Return the explicit destroy target matching one scenario target.

    Parameters
    ----------
    scenario_target:
        Private ``molecule-scenario-*`` Make target to clean up.

    Returns
    -------
    str
        Matching ``molecule-cleanup-*`` Make target.

    Raises
    ------
    ValueError
        If *scenario_target* is not a private scenario target. Re-running the
        unchanged target would re-run the scenario instead of cleaning it up.
    """
    if not scenario_target.startswith(SCENARIO_TARGET_PREFIX):
        message = f"{CLEANUP_TARGET_ERROR}: {scenario_target}"
        raise ValueError(message)
    scenario_name = scenario_target.removeprefix(SCENARIO_TARGET_PREFIX)
    return f"{CLEANUP_TARGET_PREFIX}{scenario_name}"
