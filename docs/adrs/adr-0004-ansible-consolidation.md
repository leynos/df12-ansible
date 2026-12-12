# ADR-004: Consolidate Provisioning Around Ansible

## Status

Accepted

## Context

The repository previously shipped a parallel shell-based bootstrap path
(`shiny-new-pc.sh`, `bootstrap-common`, and a suite of `bin/install-*` scripts)
alongside the Ansible playbook. The two paths diverged in tool selection,
Python version assumptions, and agent-skills deployment strategy, creating
maintenance overhead and test-coverage gaps. The workspace-local `agent-skills`
tree was duplicated across the repository and the deployed environment.

## Decision

Remove the shell bootstrap path entirely and designate the Ansible playbook as
the sole supported provisioning mechanism. Agent helper executables and skills
are sourced at deploy time from the `agent-helper-scripts` repository rather
than from a checked-in tree. Python validation gates target Python 3.12, via
`PYTHON_VERSION` in the Makefile, to match Rocky 10 managed hosts.

## Consequences

- Positive: single provisioning surface to maintain and test; agent-skills
  content is versioned and deployed independently.
- Positive: Python version assumption is explicit and overridable.
- Negative: contributors without a Rocky 10 host must override
  `PYTHON_VERSION` manually, as documented in the Makefile.
- Neutral: Fedora contributors lose the `shiny-new-pc.sh` shortcut and should
  use the Ansible playbook or override `PYTHON_VERSION` locally.
