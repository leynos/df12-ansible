# Migrating to the standalone buildlimits package

This note covers the migration planned for the next minor release of the
`df12.buildlimits` collection, version `0.2.0`.

## What changed

Provisioning no longer deploys the vendored `python/build_limits` package; its
source remains in this repository until PR #321. Provisioning instead installs
the `buildlimits` distribution from
[leynos/buildlimits](https://github.com/leynos/buildlimits) at the commit that
the `admission` role pins in `admission_package_rev`. The console scripts are
`build-limits-metrics`, `build-limits-outcome-archive`, `build-limits-recover`,
`build-limits-rustc`, `build-limits-rustdoc`, `build-limits-status` and
`build-limits-supervisor`. The uv tool environment is now `buildlimits`, and
the package needs Python 3.14. See
[ADR 0022](adrs/adr-0022-adopt-standalone-buildlimits.md).

The pinned release also adds the cache-outcome retention settings and the
archive command. A recording host moving to it needs the documented two-pass
rollout: install and restart with recording off, then opt in with the policy
and timer at a quiet point. A recording-off pass omits every retention key, so
a package that predates them can still parse `supervisor.toml`.

The role variables `admission_package_source` and `admission_source_dir` no
longer exist. The role accepts `admission_package_repository`,
`admission_package_rev` and `admission_python` instead.

## Before you apply it

- The managed host needs `git` and network access to GitHub. The controller no
  longer needs `rsync`.
- A host that already runs the release with the graceful supervisor restart
  (buildlimits pull request 14 or later) needs no preparation.
- A host that still runs the vendored package, or any earlier release, takes
  the older, disruptive stop on this first restart: queued builds are refused
  and running compiler groups are terminated. Pause builds first, and apply
  only when `build-limits-status` reports `held 0` and `no requests waiting`.

## Apply it

1. Run `make site` (or the owner's play) as usual.
2. The role installs the pinned commit with `uv tool install --force`, which
   replaces the `~/.local/bin/build-limits-*` links, whatever tool owned them.
3. The role restarts the supervisor with
   `systemctl --user restart buildlimits-supervisor.service`. From the pinned
   release this waits for running compiler groups, so the play may take as long
   as the longest running compile.
4. After the supervisor reports healthy on the new code, the role removes the
   old `build-limits` tool environment and `~/.local/src/build-limits`.

A tree you staged by hand, for example `~/.local/src/buildlimits`, belongs to
you; the role leaves it alone. Delete it once the host is provisioned.

### A recording host moving from an older package

A host that already records cache outcomes takes two passes. The first installs
the pinned package and restarts the supervisor with recording off, so the new
readers are in place before the recorder and its retention keys are:

<!-- tested-example: build-limits-recording-first-pass -->
```bash
PACKAGING_MODULES=./ansible/ansible_collections/df12/packaging/plugins/modules
AGENT_MODULES=./ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_CONFIG=./ansible/ansible.cfg \
ANSIBLE_COLLECTIONS_PATH=./ansible/ansible_collections:~/.ansible/collections:/usr/share/ansible/collections \
ANSIBLE_LIBRARY="${PACKAGING_MODULES}:${AGENT_MODULES}" \
ANSIBLE_MODULE_UTILS=./ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible-playbook -i ansible/inventory.ini ansible/site.yml \
  -e build_limits_cache_outcomes=off \
  -e build_limits_cache_outcomes_archive_enabled=false
```

The first pass also disables the archive timer, because the role refuses an
enabled timer without recording. Confirm that `uv tool list` shows
`buildlimits` and no `build-limits`, and that `build-limits-status --json`
reports `admission.ready: true` without a `cache_outcomes` section. Then, at a
quiet point, run `make site` without the overrides to apply the host's `record`
setting, its retention policy and the archive timer. The second pass is the
same ordinary invocation as [Apply it](#apply-it); only a recording host needs
the first pass.

## Verify

```bash
uv tool list
build-limits-status
systemctl --user show buildlimits-supervisor.service --property=MainPID,ActiveState
```

`uv tool list` shows `buildlimits` and no `build-limits`. `build-limits-status`
reports `healthy`. A second run of the play reports no change.

## Roll back

Rollback to a release from before the graceful restart requires a quiet point.
Pause new builds and wait for `build-limits-status` to report `held 0` and
`no requests waiting`. Stop `buildlimits-supervisor.service` first so its
`Restart=always` policy cannot restart the supervisor and its wanted cache.
Then stop `buildlimits-sccache.service`. Verify both units are inactive or
failed, both `MainPID` values are `0`, and both cgroups are empty before setting
`admission_package_rev` to an earlier commit and running the play. The
currently running supervisor drains compiler groups gracefully, but the older
release may refuse to start over a cache that is live or cannot be verified
stopped and empty.
