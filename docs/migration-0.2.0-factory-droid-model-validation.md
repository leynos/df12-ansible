# Migrating to 0.2.0: Factory Droid custom model validation

## What changed

The `df12.agent_configs.factory_droid_model` module now rejects a
`state: present` request when any required value is missing, empty, or contains
only whitespace. The required values are `model`, `display_name`, `base_url`,
and `api_key`. The module reports the missing or blank parameter names before
updating Factory Droid's settings file.

## Who is affected

Custom model tasks that previously supplied an empty string or whitespace-only
value for one of the required fields now fail validation. The `agent_tools`
role's DeepSeek model configuration already supplies non-blank values.

## Operator actions

Review direct `factory_droid_model` tasks and variables used to populate their
required fields. For `state: present`, provide a non-blank value for each
required field. To remove a custom model, use `state: absent` and provide its
non-blank `model` identifier; the other three fields are not required for
removal.

## Further reading

- [Users' guide](users-guide.md), section "Factory Droid DeepSeek Models".
