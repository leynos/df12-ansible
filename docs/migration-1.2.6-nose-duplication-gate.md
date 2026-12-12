# Migrating to 1.2.6: pinned code-duplication check

## What changed

`make lint` now runs a blocking code-duplication check over the maintained
production Python roots. It uses the pinned Rust detector `nose 0.20.0`, not
the unrelated Python package with the same name. New unallowed families can
therefore fail local lint and pull-request CI.

The gate also provides `make duplication` for a standalone check and
`make duplication-allow` for recording a reviewed exception. The exception
contract matches the full set of a family's member locations and requires a
specific reason.

## Who is affected

- Contributors changing maintained production Python must pass the new gate
  through `make lint`.
- Pull requests that add a family to the detector's ranked surface must remove
  the repeated logic or record a reviewed, location-keyed exception.
- Test trees and fixtures remain outside the scan scope.

## Operator actions

No host provisioning change is required. `make lint` provisions the pinned
binary with `df12-duplication install`. Provisioning requires access to the
trusted prebuilt release artefact and x86-64 Linux; Linux or WSL is supported.
Compilation fallback is disabled, and native Windows is unsupported.

When the gate reports a family, inspect the witnesses and decide whether the
logic belongs in one shared helper. If the copies must remain separate, use
`make duplication-allow` with their exact locations and a reason reviewers can
reassess. Do not add a broad wildcard or raise thresholds to make the run pass.

## Verifying the change

Run the same blocking check used by CI:

```bash
make lint
```

The gate exits `0` when every reported family is clean or allowed, `1` when an
unallowed family remains, and `2` for configuration or tool errors. The
detector ranks the top 30 families before exceptions; a passing run covers that
ranked surface and does not prove that lower-ranked duplication is absent.

## Further reading

- [Users' guide](users-guide.md#code-duplication-check), the contributor-facing
  commands and exit behaviour.
- [Developers' guide](developers-guide.md#code-duplication-gate), the gate's
  implementation and maintenance details.
- [ADR 0021](adrs/adr-0021-code-duplication-gate.md), the adopted policy and
  known ranking limitation.
