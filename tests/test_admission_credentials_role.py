"""Exercise the admission credential preflight through real Ansible.

The preflight runs before any admission unit is installed. Its job is to refuse
a user manager whose process credentials lack the device group, with a failure
that names the automatic recovery and the operator fallback, and to accept a
manager that holds the group in any of the three ways a file access check does.
"""

from __future__ import annotations

import pathlib

import pytest
from admission_credentials_role_support import (
    CLIENT_UID,
    TASK_GROUP,
    TASK_READ,
    TASK_REFUSE,
    TASK_UNREADY,
    CredentialCase,
    CredentialScenario,
    failure_message,
    task_names,
)

pytest_plugins = ("admission_credentials_role_fixtures",)

UNIT_INSTALL_TASK = "Stand in for the first unit install"


def _events(case: CredentialCase) -> list[dict[str, object]]:
    """Return the events the last run recorded, in emission order.

    Parameters
    ----------
    case
        The fixture whose recorded events are returned.

    Returns
    -------
    list[dict[str, object]]
        The run's events.
    """
    return list(case.events)


def _running_substitutes(case: CredentialCase) -> list[str]:
    """Return the command lines of substitutes that are still running.

    Parameters
    ----------
    case
        The fixture whose substitute directory is searched for.

    Returns
    -------
    list[str]
        One command line per surviving process.
    """
    executable = str(case.root / "bin" / "systemctl").encode()
    survivors: list[str] = []
    for cmdline in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
        try:
            arguments = cmdline.read_bytes()
        except OSError:
            continue
        if executable in arguments:
            survivors.append(arguments.replace(b"\0", b" ").decode())
    return survivors


def test_a_stale_manager_is_refused_before_any_unit_install(
    credential_case: CredentialCase,
) -> None:
    """The refusal precedes installation and names both recovery paths."""
    result = credential_case.run(CredentialScenario(groups=(4242,)))
    assert not result.is_successful(), result
    events = _events(credential_case)
    message = failure_message(events, TASK_REFUSE)
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "does not hold the" in message, message
    assert "guild" in message, message
    assert str(CLIENT_UID) in message, message
    assert "guildmaster" in message, "the automatic recovery is named"
    assert "at a quiet\n      point" in message or "quiet point" in message, (
        "the standalone fallback is named"
    )
    assert "restarting the supervisor alone does not help" in message, message
    assert not credential_case.sentinel.exists(), "no unit may be installed"
    names = task_names(events)
    assert TASK_REFUSE in names, names
    assert UNIT_INSTALL_TASK not in names, names


def test_a_current_manager_proceeds_to_installation(
    credential_case: CredentialCase,
) -> None:
    """A manager that holds the group lets the role continue."""
    result = credential_case.run(CredentialScenario(groups=(990, 4242)))
    assert result.is_successful(), result
    assert credential_case.sentinel.exists(), "installation follows acceptance"


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            CredentialScenario(gid_fields=(990, 990, 990, 990), groups=()),
            id="real-and-filesystem-gid",
        ),
        pytest.param(
            CredentialScenario(gid_fields=(4242, 4242, 4242, 990), groups=()),
            id="filesystem-gid-only",
        ),
        pytest.param(CredentialScenario(groups=(4242, 990)), id="supplementary-group"),
    ],
)
def test_every_identifier_that_authorises_access_is_accepted(
    credential_case: CredentialCase, scenario: CredentialScenario
) -> None:
    """A file access check accepts the filesystem or supplementary set."""
    result = credential_case.run(scenario)
    assert result.is_successful(), (result, scenario)


def test_the_effective_and_bookkeeping_identifiers_grant_no_authority(
    credential_case: CredentialCase,
) -> None:
    """Only the filesystem and supplementary identifiers matter."""
    result = credential_case.run(
        CredentialScenario(gid_fields=(4242, 990, 990, 4242), groups=())
    )
    assert not result.is_successful(), result
    message = failure_message(_events(credential_case), TASK_REFUSE)
    assert "does not hold the" in message, message


def test_a_group_absent_from_the_host_is_refused(
    credential_case: CredentialCase,
) -> None:
    """No process can hold a group the host does not define."""
    result = credential_case.run(CredentialScenario(group_present=False))
    assert not result.is_successful(), result
    message = failure_message(_events(credential_case), TASK_GROUP)
    assert "does not exist" in message, message
    assert not credential_case.sentinel.exists(), "no unit may be installed"


def test_a_delayed_manager_bus_is_waited_for(
    credential_case: CredentialCase,
) -> None:
    """A restarting manager is waited for, not reported as missing."""
    result = credential_case.run(
        CredentialScenario(
            groups=(990, 4242), state_sequence=("starting", "starting", "running")
        )
    )
    assert result.is_successful(), result
    # One probe before the credential read retries twice, then the re-check
    # after it succeeds on its first attempt.
    attempts = int(credential_case.attempts_path.read_text(encoding="utf-8"))
    assert attempts == 4, "both readiness probes retry within the same budget"


def test_an_unready_manager_fails_with_its_reported_state(
    credential_case: CredentialCase,
) -> None:
    """A manager that never answers fails with the state it reported."""
    result = credential_case.run(
        CredentialScenario(groups=(990, 4242), manager_state="starting")
    )
    assert not result.is_successful(), result
    message = failure_message(_events(credential_case), TASK_UNREADY)
    assert "starting" in message, message
    assert f"user@{CLIENT_UID}.service" in message, message
    assert not credential_case.sentinel.exists(), "no unit may be installed"


def test_a_manager_that_never_answers_is_cut_off_by_the_bound(
    credential_case: CredentialCase,
) -> None:
    """The role's own bound ends a probe that hangs, before anything installs."""
    result = credential_case.run(
        # Far longer than the bound, yet finite if the bound is ever lost.
        CredentialScenario(groups=(990, 4242), readiness_delay_seconds=30),
        ready_retries=1,
        ready_timeout=1,
    )
    assert not result.is_successful(), result
    message = failure_message(_events(credential_case), TASK_UNREADY)
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "did not answer" in message, message
    assert not credential_case.sentinel.exists(), "no unit may be installed"
    assert not _running_substitutes(credential_case), "no probe may outlive the run"


def test_the_preflight_is_read_only(
    credential_case: CredentialCase,
) -> None:
    """Acceptance changes nothing; only the query and the assertion run."""
    result = credential_case.run(CredentialScenario(groups=(990, 4242)))
    assert result.is_successful(), result
    assert result.changed_count == 0, result
    names = task_names(_events(credential_case))
    assert TASK_READ in names, names
    assert not credential_case.mutating_calls(), "the preflight changes nothing"
