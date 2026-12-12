Feature: bash-completion provisioning on Rocky Linux 10
  Operators provisioning a Rocky Linux 10 host receive the pinned
  bash-completion release rather than the outdated distribution package, loaded
  automatically in login shells and able to load completions on demand.

  Background:
    Given a provisioned Rocky Linux 10 instance

  Scenario: The pinned bash-completion release is installed
    When the installed bash-completion package version is queried
    Then the reported package version is "1:2.18.0-1.el10"

  Scenario: bash-completion loads in an interactive login shell
    When an interactive login shell reports the bash-completion version
    Then the reported shell version is "2 18"

  Scenario: Completions load on demand in a non-interactive shell
    When a non-interactive shell loads the completion for "tar"
    Then a completion is registered for "tar"
