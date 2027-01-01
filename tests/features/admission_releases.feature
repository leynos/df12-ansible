Feature: Side-by-side releases of the admission package
  The admission role installs each build beside the ones in use and switches
  the public links to it, so a command is never missing.

  Background:
    Given the old build is active

  Scenario: An upgrade keeps the previous release
    When the host moves to the new build
    Then every command runs the new build
    And the old release is still installed

  Scenario: A rollback uses the release already installed
    When the host moves to the new build
    And the host moves to the old build
    Then every command runs the old build
    And the new release does not count as active

  Scenario: Only the current and previous releases are kept
    When the host moves to the new build
    And the host moves to the newest build
    And unused releases are retired
    Then the old release is removed
    And the new release is still installed

  Scenario: A release that a process runs from is not retired
    When the host moves to the new build
    And the host moves to the newest build
    And unused releases are retired while the old release is in use
    Then the old release is still installed

  Scenario: An interrupted build is not used and is rebuilt
    Given an interrupted build of the new release
    When the host moves to the new build
    Then every command runs the new build

  Scenario: A damaged active release is not rebuilt in place
    Given the active release has lost a command
    When the host moves to the old build
    Then every command runs the old build
    And the directory that was damaged is kept

  Scenario: A changed repository with the same commit is built beside
    When the host moves to the old build from another repository
    Then the active release is a second one for the old commit
