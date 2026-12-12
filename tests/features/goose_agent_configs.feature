Feature: goose agent configuration modules
  Operators can provision goose configuration through reusable Ansible modules
  without replacing unrelated user-managed settings.

  Scenario: Provision goose extension, hints, plugin, recipe, and skill files
    Given an empty goose home directory
    When the goose modules provision a repository toolset
    Then the extension is written to the goose config file
    And the hints block is written to the goosehints file
    And the plugin manifest and hooks are written to the plugin directory
    And the recipe is written to the goose recipes directory
    And the skill bundle is written to the goose skills directory
