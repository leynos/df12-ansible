# Developers' Guide: Role Variable Contracts

## Documentation Anchors

- defaults source: Use `defaults/main.yml` for non-secret, low-precedence public
  defaults. This is the place for configurable package lists, agent clients,
  repositories, models, service settings, and enabled-by-default booleans that
  preserve current host behaviour. Defaults must not contain plaintext secrets,
  owner hostnames, private repository URLs, Ansible Vault variable names,
  Secure Shell (SSH) key paths, or inventory assumptions.
- argument spec source: Use `meta/argument_specs.yml` as the public schema and
  documentation for role variables. It should record types, required flags,
  choices, list element types, and nested options where Ansible can validate
  them. When an argument spec documents defaults, those defaults must match the
  value in `defaults/main.yml`; the defaults file remains the source Ansible
  uses for the actual variable value.
- vars internal only: `vars/main.yml` is internal. It is not a public interface.
  Do not put package profiles, repository lists, agent client policy, model
  lists, service enablement policy, or secret source names there unless a later
  accepted decision explains why the value must have high precedence.
- required secret ownership: Required secrets stay site-local. Collection roles
  may accept secret values as variables, but they must not choose the owner's
  Vault variable names or secret file paths. Document whether each secret is
  required by default, required only when a feature flag is enabled, or
  optional.
- secret log suppression: Secret-bearing tasks must use `no_log: true`, or
  equivalent suppression per item, and roles must fail early with a clear
  validation message when an enabled feature lacks a required secret.
- feature flag convention: Feature flags are role-prefixed booleans in
  collection defaults, for example `<role_name>_install`,
  `<role_name>_enable_<capability>`, or `<role_name>_manage_<resource>`.
  Document the default and the disabled behaviour for each flag: whether the
  role removes the resource, leaves it untouched, or stops managing it from
  that run onwards. Broader `dev_env_*` flags may remain in
  `ansible/group_vars/all/main.yml`; site-local orchestration translates them
  into collection role variables when composing extracted roles.
- site-local wrapper policy: Keep site-local wrappers responsible for concrete
  owner policy. Site-local inputs include private repositories, Vault variable
  names, package selections, owner-user paths, service enablement for the
  current hosts, and cross-role ordering. This keeps the reusable role
  independent of the owner's managed-host profile while still letting the site
  playbook preserve current behaviour.
- role validation expectation: Validate new or changed role variable contracts
  before switching `ansible/site.yml` to an extracted role. Use pytest
  documentation-contract or static role tests for the written contract,
  Molecule with Podman when role runtime behaviour changes, `ansible-lint` for
  changed Ansible artefacts, and the repository formatting, linting,
  typechecking, and test gates before review.
