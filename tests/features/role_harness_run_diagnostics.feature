Feature: A role test that stops says where it stopped
  A developer whose role test fails without a failed task reads, in the
  assertion message, how the run ended and what it was doing.

  Scenario: A run stops without a failed task
    Given a role test whose Ansible process is killed during a task
    When the developer runs the role
    Then the assertion message gives the exit status -9
    And the assertion message names the task file and line
    And the assertion message ends with the output and standard error
