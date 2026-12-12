# ADR-007: Configuration-File-Driven Model Deployment for goose

## Status

Accepted

## Context

ADR-006 provisioned goose's MCP extensions, hints, plugins, recipes, and skills
through the module-based three-layer pattern, but it never configured which
language models goose can talk to. goose's active model was left to whatever
`GOOSE_PROVIDER`/`GOOSE_MODEL` an operator set by hand, and there was no
declarative way to register endpoints such as DeepSeek or OpenRouter — unlike
Factory Droid, whose custom models are already deployed from a data catalogue
(`factory_droid_model`).

The requirement is a configuration-file-driven model deployment for goose,
keyed by harness + host + model-provider API keys held in Ansible Vault, and to
provision on a headless host:

- DeepSeek over its Anthropic-compatible endpoint
  (`https://api.deepseek.com/anthropic`) with models `deepseek-v4-pro`,
  `deepseek-v4-pro[1m]` (a 1M-token window), and `deepseek-v4-flash`.
- OpenRouter over its OpenAI-compatible endpoint
  (`https://openrouter.ai/api/v1`) with models `minimax/minimax-m3` and
  `nvidia/nemotron-3-ultra-550b-a55b`.

goose's native config-file-driven model mechanism is a custom-provider JSON
document at `~/.config/goose/custom_providers/<name>.json`, carrying `name`,
`engine` (`anthropic` | `openai` | `ollama`), `display_name`, `description`,
`api_key_env`, `base_url`, a `models` list of `{name, context_limit}` entries,
`headers`, `supports_streaming`, and `requires_auth`. API keys must not live in
`config.yaml`; goose resolves a provider's `api_key_env` from the system
keyring or, on headless or CI hosts without a keyring, from a flat
`~/.config/goose/secrets.yaml`. Custom-provider model entries carry only `name`
and `context_limit` — there is no per-model display name in this mechanism (the
Droid `displayName` has no goose analogue).

## Decision

Deploy goose models through the same module-based three-layer pattern as the
other surfaces. Add two collection modules:

- `goose_custom_provider` writes one provider JSON document per file under
  `~/.config/goose/custom_providers/`, owning the whole document and reusing
  the shared `clean_dict`, `expand_path`, `load_json_file`,
  `write_json_if_changed`, `remove_path`, and `resolve_scoped_config_path`
  helpers. It holds no secret material.
- `goose_secret` upserts a flat `key -> value` entry into `secrets.yaml`,
  redacting the value in its result. Because it performs a read-modify-write on
  the shared file, callers serialize looped invocations with `throttle: 1` and
  set `no_log: true`.

Add `goose_custom_providers` and `goose_secrets` role variables and two loops
to the reusable `df12.agent_configs.goose` role. Wire the deployment into the
site-local `agent_tools` role with a data catalogue,
`agent_tools_goose_model_providers`, and an `agent_tools_goose_models_enabled`
guard, mirroring the existing Droid models loop. The secret value is sourced
from a new encrypted per-host vault file in the site layer, holding a
per-provider key mapping under a `goose` key. The file's location supplies the
host dimension; the `goose` key supplies the harness dimension; the provider
key supplies the provider dimension. Both loops are gated on the runtime-config
flag, the goose-models guard, and the provider token being defined on the host.

The 1M window is expressed as `context_limit: 1000000` on the
`deepseek-v4-pro[1m]` entry; the slug itself selects the window server-side, so
no separate beta header is needed for the DeepSeek endpoint. Register the
models only — do not force a default `GOOSE_PROVIDER`/`GOOSE_MODEL`; operators
select the active model themselves.

`GOOSE_PREDEFINED_MODELS` is intentionally not introduced. It is an environment
variable rather than a configuration file, so it does not fit a
configuration-file-driven deployment, and it is the only mechanism that could
carry friendly per-model labels.

## Consequences

- Positive: goose models are deployed declaratively from a data catalogue, with
  API keys held in Ansible Vault and keyed by harness + host + provider, never
  committed in plaintext.
- Positive: `goose_custom_provider` and `goose_secret` follow the established
  module-per-surface pattern and reuse the shared helpers, so they inherit the
  same idempotence and check-mode behaviour as the other modules.
- Positive: secrets land in `secrets.yaml` for headless hosts, matching goose's
  documented keyring-fallback path.
- Negative: custom-provider JSON cannot carry per-model display names, so the
  friendly labels available for Factory Droid (for example "DeepSeek V4 Pro
  1M") have no goose analogue; models appear under their slug only.
- Neutral: models are registered but not defaulted, so an operator must still
  set `GOOSE_PROVIDER`/`GOOSE_MODEL` (or pick interactively) to use them.
