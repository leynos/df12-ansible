Feature: User-wide Weave enrolment through the global Git attributes file
  Operators converging the weave role get reviewed source types routed through
  the Weave merge driver in every repository, without enrolling data, Markdown
  or lock files, while each repository keeps a documented bypass.

  Scenario: A converge enrols reviewed source types user-wide
    Given an owner home without global Git attributes
    When the Weave enrolment converges
    Then the converge succeeds
    And an attribute-free repository resolves "probe.rs" to "weave"
    And an attribute-free repository resolves "src/nested/probe.py" to "weave"
    And an attribute-free repository resolves "probe.tsx" to "weave"
    And an attribute-free repository resolves "guide.md" to "unspecified"
    And an attribute-free repository resolves "config.toml" to "unspecified"
    And an attribute-free repository resolves "Cargo.lock" to "unspecified"

  Scenario: Reconverging an enrolled home changes nothing
    Given an owner home without global Git attributes
    When the Weave enrolment converges
    And the Weave enrolment converges again
    Then the converge succeeds without changes

  Scenario: A hand-removed enrolment block is repaired
    Given an owner home whose enrolment has converged
    When the managed enrolment block is removed by hand
    And the Weave enrolment converges again
    Then the converge succeeds with changes
    And the global attributes match the first converge

  Scenario: Legacy activation is migrated around operator lines
    Given an owner home with legacy Weave activation and operator lines
    When the Weave enrolment converges
    Then the converge succeeds
    And the global attributes hold the operator lines and the managed block

  Scenario: Enrolment preserves an existing attributes file's mode
    Given an owner home whose global attributes file has mode "0600"
    When the Weave enrolment converges
    Then the converge succeeds
    And the default global attributes file has mode "0600"

  Scenario: A symlinked attributes file keeps its target's mode
    Given an owner home whose global attributes file links to a "0600" file
    When the Weave enrolment converges
    Then the converge succeeds
    And the linked attributes target has mode "0600" and holds the managed block

  Scenario: A new attributes file is created world-readable
    Given an owner home without global Git attributes
    When the Weave enrolment converges
    Then the converge succeeds
    And the default global attributes file has mode "0644"

  Scenario: A configured core.attributesFile receives the enrolment
    Given an owner home whose core.attributesFile is "~/custom/attributes"
    When the Weave enrolment converges
    Then the converge succeeds
    And the file "custom/attributes" holds the managed block
    And the default global attributes file is absent
    And an attribute-free repository resolves "probe.rs" to "weave"

  Scenario: A relative core.attributesFile fails the converge
    Given an owner home whose core.attributesFile is "relative/attributes"
    When the Weave enrolment converges
    Then the converge fails reporting "core.attributesFile yields the relative path"
    And the default global attributes file is absent
    And nothing is created at the relative path "relative/attributes"

  Scenario: Legacy activation in a configured core.attributesFile is migrated
    Given an owner home whose core.attributesFile is "~/custom/attributes" and holds legacy Weave activation
    When the Weave enrolment converges
    Then the converge succeeds
    And the file "custom/attributes" holds the operator lines and the managed block
    And the default global attributes file is absent

  Scenario: The XDG configuration directory receives the enrolment
    Given an owner home with XDG_CONFIG_HOME set to "xdg"
    When the Weave enrolment converges
    Then the converge succeeds
    And the file "xdg/git/attributes" holds the managed block
    And an attribute-free repository resolves "probe.rs" to "weave"

  Scenario: A relative XDG_CONFIG_HOME fails the converge
    Given an owner home with XDG_CONFIG_HOME set to the relative path "xdg"
    When the Weave enrolment converges
    Then the converge fails reporting "XDG_CONFIG_HOME yields the relative path"
    And the default global attributes file is absent
    And nothing is created at the relative path "xdg/git/attributes"

  Scenario: A later global override fails the converge
    Given an owner home whose enrolment has converged
    When the operator appends "*.rs -merge" to the global attributes
    And the Weave enrolment converges again
    Then the converge fails reporting "does not route every enrolled"

  Scenario: Custom extensions are enrolled exactly
    Given an owner home without global Git attributes
    When the Weave enrolment converges with extensions "go,c++"
    Then the converge succeeds
    And the default global attributes file holds the managed block for "go,c++"
    And an attribute-free repository resolves "main.go" to "weave"
    And an attribute-free repository resolves "lib.c++" to "weave"
    And an attribute-free repository resolves "probe.rs" to "unspecified"

  Scenario: Data and Markdown cannot be enrolled user-wide
    Given an owner home without global Git attributes
    When the Weave enrolment converges with extensions "rs,MD"
    Then the converge fails reporting "must not enrol"
    And the default global attributes file is absent

  Scenario: Check mode writes no enrolment
    Given an owner home without global Git attributes
    When the Weave enrolment converges in check mode
    Then the converge succeeds
    And the default global attributes file is absent

  Scenario Outline: A repository bypasses user-wide enrolment
    Given an owner home whose enrolment has converged
    And a recording Weave driver is registered
    When a Rust conflict is merged in a repository with "<attributes>" in "<source>"
    Then the Weave driver <invocation>

    Examples:
      | attributes      | source          | invocation         |
      | none            | none            | was invoked        |
      | *.rs !merge     | info/attributes | was not invoked    |
      | *.rs merge=text | .gitattributes  | was not invoked    |
