# ADR-006: Integrate the goose Agent via Native Configuration Modules

## Status

Accepted

## Context

goose is Block's open-source on-machine AI agent. Unlike the agents already
provisioned by this repository, goose stores its configuration in a distinct
set of native files: Model Context Protocol servers live as entries under the
`extensions` mapping in `~/.config/goose/config.yaml`; the system prompt is a
plain-text `~/.config/goose/.goosehints` file; hooks are delivered as Open
Plugins bundles under `~/.agents/plugins/<slug>/`; sub-agents are YAML recipes
under `~/.config/goose/recipes/<slug>.yaml`; and skills are `SKILL.md` bundles
under `~/.agents/skills/<slug>/`.

The repository separates reusable, agent-specific configuration into the
`df12.agent_configs` collection, while site-local policy lives in the site-local
`agent_tools` role (recorded in ADR-002). Three agents already follow this
module-based three-layer pattern: collection modules, a reusable collection
role with a Molecule scenario, and `agent_tools` wiring driven by a data-driven
catalogue. goose's file surfaces have no existing module, and several of them
(extensions, recipes) are YAML documents requiring idempotent read-modify-write
updates of a single named entry without disturbing unrelated keys.

ADR-005 (structured config modules and registry coordination) establishes the
philosophy these YAML surfaces must follow: configuration files are owned
jointly by the operator and the automation, so a module should address one key
or named entry, parse the document into a real data structure, write back only
the addressed node when it actually changed, and leave unrelated keys and
operator edits intact. ADR-005 implements that contract for JSON (`json_file`)
and TOML (`toml_file`); goose's `config.yaml` `extensions` mapping needs the
same contract for YAML. ADR-005 also describes the heavier two-surface
coordination that Codex sub-agents need — a per-subagent file plus a
`[agents.<slug>]` registry entry kept consistent with snapshot-restore
rollback. goose recipes deliberately do not need that machinery: a recipe is a
single self-contained YAML file that goose loads directly, with no separate
registry entry to keep in lockstep.

Two design questions had no obvious answer. First, whether to add the
named-YAML-entry read-modify-write logic to the shared module-utility helper or
to keep it local to the goose modules. Second, how to exercise the reusable
role end-to-end without the goose CLI's network installer running in CI.

## Decision

Provision goose through the established module-based three-layer pattern. Add
five collection modules — `goose_extension`, `goose_hints`, `goose_plugin`,
`goose_recipe`, and `goose_skill` — each writing goose's native file shape,
plus a reusable `df12.agent_configs.goose` role that composes them. Wire the
role into `agent_tools` and `site.yml`, and register goose in the
`agent_tools_agents` catalogue with its native `~/.agents/skills` directory.

Add a shared `manage_named_yaml_entry` helper to the collection's
`agent_config_common` module utility rather than duplicating read-modify-write
logic per module. Both `goose_extension` (under `extensions`) and future
YAML-backed modules reuse it, keeping the idempotent merge-or-remove semantics
in one tested place. The helper is the YAML named-entry analogue of ADR-005's
`json_file` and `toml_file` primitives: it addresses one entry in a mapping,
preserves unrelated keys, and writes back only on a real change. goose recipes,
plugins, hints, and skills are each a single self-contained file or directory,
so they need no registry coordination or snapshot-restore rollback of the kind
ADR-005 introduced for Codex sub-agents.

Validate the role with a Podman-backed Molecule scenario that installs a
trivial fake `goose` binary at `~/.local/bin/goose` before convergence. The
installation task is guarded by `creates: ~/.local/bin/goose`, so the stub
short-circuits the real network installer while the rest of the role runs
unchanged. `verify.yml` asserts the five rendered artefacts: the three
extensions in `config.yaml`, the `.goosehints` managed block, the quality-gate
plugin `hooks.json` mapping, the wyvern and scribe recipe YAML files, and the
skill directory under `~/.agents/skills/`.

## Consequences

- Positive: goose joins the same data-driven catalogue and subagent manifest as
  the other agents, so local policy is added through role variables without
  editing the collection.
- Positive: the shared `manage_named_yaml_entry` helper gives one tested
  implementation of named-entry YAML upserts for current and future modules.
- Positive: the fake-binary Molecule strategy proves the full role behaviour on
  Rocky 10 without network access or the real installer, mirroring the
  established DeepSeek-TUI fake-Bun approach.
- Neutral: goose reads skills from `~/.agents/skills`, which is distinct from
  Claude Code's `~/.claude/skills`; the two directories are managed separately
  and do not double-load.
- Negative: goose's quality-gate hook fires only on `SessionEnd`, the single
  lifecycle event documented by the reference artefact, rather than on every
  turn as some other agents support.
