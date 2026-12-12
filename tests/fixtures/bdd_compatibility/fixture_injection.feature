Feature: Pytest BDD fixture compatibility
  Scenario: Parsed steps can inject and consume a target fixture
    Given a recorded value of 17
    When the recorded value is increased by 4
    Then the resulting value is 21
