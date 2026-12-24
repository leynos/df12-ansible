# Migrating to 0.2.0: subagent scripts

## What changed

The `agent_tools` role installs the scripts that the subagent manifest declares
in `agent_tools_subagent_scripts`, from the same `agent-helper-scripts`
checkout as the manifest, and removes those it marks `absent`.

The role now reads the manifest straight after it updates its repository
checkouts, and before it writes anything else. A missing or malformed manifest
therefore stops the run earlier than before.

A dry run no longer fails on a host that the role has not yet cloned
`agent-helper-scripts` to. It reports that the subagent manifest is not read.
It skips the helper copies while `~/.local/bin` does not exist, and says so.

## Who is affected

A checkout whose manifest has no `agent_tools_subagent_scripts` key installs no
script.

## Operator actions

None. If `~/.local/bin` already holds a directory named like a declared script,
or a link to a directory named like a present one, the role stops and names it;
move it and run the role again.

## Further reading

- [Users' guide](users-guide.md#subagent-scripts), section "Subagent scripts".
