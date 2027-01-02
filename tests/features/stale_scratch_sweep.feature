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

  Scenario: A file written recently keeps its directory
    Given a file in the directory was modified just now
    When the sweep runs
    Then the directory is still there
    And the report says it was kept as recent

  @real_change_time
  Scenario: A new directory with old modification times is kept
    When the sweep runs
    Then the directory is still there
    And the report says it was kept as recent

  @real_change_time
  Scenario: A directory unchanged for longer than the idle age is removed
    When the sweep runs two days later
    Then the directory is gone
    And the report says it was removed

  Scenario: Reading a file does not keep its directory
    Given a file in the directory was read just now
    When the sweep runs
    Then the directory is gone

  Scenario: A symbolic link is removed and not followed
    Given the directory holds a link to a directory elsewhere
    When the sweep runs
    Then the directory is gone
    And the directory elsewhere is untouched

  Scenario: A read-only tree is removed
    Given the directory holds a read-only tree
    When the sweep runs
    Then the directory is gone
    And the report says it was removed
