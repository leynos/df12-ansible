# Migrating hosts to the upstream GitHub CLI package

## What changes

The `packages` role now installs `gh` from GitHub's official `gh-cli` RPM
repository instead of EPEL, and no longer lists `gh` in the general package
list (site issue 502). EPEL's build lags the 2.105.0 release that adds
`gh event listen` (Event Streams), which the agents' CI-watching guidance needs.

On a host that already has EPEL's `gh`, the first `make site` replaces it with
the `gh-cli` build, whatever EPEL's version: the role reads the installed
package's signature and, when it was not signed by a pinned GitHub key, runs one
`dnf distro-sync gh` with `epel*` disabled and `gh-cli` enabled. A
GitHub-signed `gh` that dnf recorded as coming from another origin, such as a
local RPM file, is reinstalled from `gh-cli` with `dnf reinstall gh`, and the
run ends only when dnf reports `gh-cli` as the origin. The role also adds
`/etc/yum.repos.d/gh-cli.repo` and imports GitHub's two signing keys. It leaves
EPEL's repository files, every other package's source, and the user's
`~/.config/gh` alone.

## Who should read this

- Operators of existing managed hosts, who must run the playbook once and
  confirm that `gh` comes from `gh-cli`.
- Operators of fresh hosts, who need to do nothing beyond the normal
  provisioning run.
- Anyone who pins or scripts against EPEL's `gh`, whose version and source now
  change.

## Impact at a glance

| Priority | Area               | What to do                                                      |
| -------- | ------------------ | --------------------------------------------------------------- |
| Required | Every managed host | Run `make site`; confirm `gh --version` and `rpm -qi gh`.       |
| Optional | Hosts keeping EPEL | Set `packages_gh_manage_upstream: false` before the first run.  |
| None     | Fresh host         | Provision normally; the playbook installs the upstream package. |

_Table 1: Obligations when adopting the upstream `gh` package._

## 1. Run the playbook on an existing host

Run this from the control environment. The target drives `ansible-playbook`
against `ansible/inventory.ini`, so one invocation can affect every host the
inventory targets, not only the machine you run it on:

```bash
make site
```

On the managed host, confirm the version and the source:

```bash
gh --version
rpm -qi gh | grep -E '^(Version|Packager|Source RPM)'
dnf repoquery --installed --qf '%{from_repo}' gh
```

The version must be 2.105.0 or newer, the packager `GitHub`, and the source
repository `gh-cli`. `rpm -q --qf '%{RSAHEADER:pgpsig}\n' gh` should name key ID
`5612b36462313325`.

A replacement can downgrade as well as upgrade: if EPEL ever carried a newer
`gh` than `gh-cli`, the host moves to the `gh-cli` build. Running `gh` sessions
keep the old binary until they restart.

## 2. The new failure mode

The role never falls back to EPEL. When `gh-cli` cannot supply
`packages_gh_minimum_version` (default `2.105.0`), the run fails with:

```text
Cannot install gh 2.105.0 or newer from the gh-cli repository
(https://cli.github.com/packages/rpm); EPEL is deliberately not used as a
fallback. dnf reported: ...
```

A key file whose SHA-256 differs from `packages_gh_key_sha256` also fails the
run, at the download. Both are deliberate: check the repository or GitHub's
installation guidance, then update the pinned values, rather than lowering the
policy to pass.

A dry run (`make check`) on a host that already has the key and repository
validates the installed `gh` unless it predicts a change; where it predicts an
install, a key import or a replacement it skips the post-install assertions,
because the read-only queries still see the unchanged host.

## 3. Opting out

Set `packages_gh_manage_upstream: false` for the host. The role then stops
managing the repository, the key and the version check, and installs `gh` from
the repositories already enabled (EPEL on Rocky 10). It never removes an
existing upstream repository, key or package, so opting out after a migration
needs the rollback below.

## 4. Roll back to EPEL

The users' guide documents the rollback procedure:
[Rolling back to EPEL](users-guide.md#rolling-back-to-epel). In short: set the
opt-out, remove the repository file and the key file, remove the two
`gpg-pubkey` packages, then run `sudo dnf distro-sync gh`.

## What does not need to change

User configuration and authentication under `~/.config/gh` are untouched, and
the binary stays at `/usr/bin/gh`. No other role depends on the package's
source, and no other package's repository selection changes.

## Migration checklist

- [ ] Decide per host whether to opt out with `packages_gh_manage_upstream`.
- [ ] From the control environment, run `make site`. It targets every host in
      `ansible/inventory.ini`.
- [ ] On each managed host, confirm `gh --version` is 2.105.0 or newer.
- [ ] On each managed host, confirm `rpm -qi gh` shows packager `GitHub` and
      `dnf repoquery --installed --qf '%{from_repo}' gh` prints `gh-cli`.
- [ ] Confirm `gh event listen --help` prints usage without credentials.

## Common errors and fixes

- **Error:** `EPEL is deliberately not used as a fallback`
  - **Fix:** `gh-cli` could not supply the minimum version. Check the host can
    reach `cli.github.com`, then re-run.
- **Error:** a checksum mismatch downloading the signing key
  - **Fix:** GitHub may have rotated the key. Compare the published checksum
    and fingerprints in GitHub's installation guide with the role defaults.
- **Error:** `unknown command "event" for "gh"`
  - **Fix:** The host still has an older `gh`. Run `make site` and confirm the
    version.
- **Error:** the event command asks for `gh auth login`
  - **Fix:** The command exists. Authenticate, or see the users' guide on
    Event Streams preview access.
