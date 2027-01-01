Feature: Idle scratch directories are removed, and nothing else

  Background:
    Given a scratch directory that has been idle for days
    And a glob list naming it

  Scenario: An idle directory is removed
    When the sweep runs
    Then the directory is gone
    And the report says it was removed

  Scenario: A directory in use is kept
    Given a process working in the directory
    When the sweep runs
    Then the directory is still there
    And the report says why it was kept

  Scenario: An interrupted removal is restored
    Given a sweep was killed while removing the directory
    When the sweep runs
    Then the directory has its name back
    And the report says it was restored

  Scenario: A dry run changes nothing
    When the sweep runs as a dry run
    Then the directory is still there
    And the report says it would be removed
