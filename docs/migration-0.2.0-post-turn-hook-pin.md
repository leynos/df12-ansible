# Migration guide: v0.1.0 to v0.2.0 (pinned post-turn quality hook)

## Who should read this

Operators of hosts managed by the `uv_tools` role, and authors of playbooks
that call `df12.packaging.uv_tool` directly.

The role no longer installs `post-turn-quality-stop-hook` from the upstream
default branch alongside the other floating tools. It installs the hook from
one commit, `uv_tools_post_turn_hook_rev`, in
`uv_tools_post_turn_hook_repository`. The hook runs at the end of every agent
turn, so an unreviewed upstream change would otherwise run on every managed
host. The commit pinned at the time of writing is the `v0.1.0` release tag's
commit, `1b2879b1f5e63137b8a26cd2030f1c28f6ae5be5`; the role defaults are the
source of truth for the current value.

On each run the role reads the hook's `uv-receipt.toml` and replaces the hook,
in place, with `uv tool install --force --reinstall` when:

- the receipt does not record the pinned repository and commit, which includes
  an install made from the unpinned requirement;
- the receipt is absent; or
- the `post-turn-quality-stop-hook` command the receipt names is missing, is not
  a regular file, or is not executable.

The role never uninstalls the hook. It fails before changing anything when the
pin is not a full lower-case commit, or when the repository is not an `https`
URL without credentials or whitespace. It processes the other `uv_tools`
entries first and then reads the hook's receipt; if the receipt exists but
cannot be read, the run fails at that point and the hook is not reinstalled.

`df12.packaging.uv_tool` gained an opt-in `reinstall` option, default `false`.
When it is `true` the module runs `uv tool install --force --reinstall` even
though the tool is already installed. The module does not read the receipt, so
the caller decides when to ask for it.

uv does not make the replacement atomic. It can remove the old command, or
recreate the tool environment, before it writes the new one, so the hook can be
briefly missing while a reinstall runs. An agent turn that ends in that moment
can miss the hook. This happens only after a pin change or a repair, never on a
host that is already current.

## Impact at a glance

| Priority    | Area                                       | What to do                                                  |
| ----------- | ------------------------------------------ | ----------------------------------------------------------- |
| Required    | Hosts with an unpinned or absent hook      | Apply the playbook once; the hook is replaced or installed. |
| Required    | Managed hosts                              | Ensure `git` is installed; uv fetches the commit with it.   |
| Recommended | Hosts with a damaged hook command          | Expect one repair reinstall on the next run; confirm it.    |
| Optional    | Playbooks calling `df12.packaging.uv_tool` | Nothing, unless you want to set the new `reinstall` option. |
| Optional    | Maintainers bumping the hook               | Change only `uv_tools_post_turn_hook_rev`, then apply.      |
| Optional    | Rollback                                   | Set the previous full commit and apply.                     |

_Table 1: Obligations when moving from v0.1.0 to v0.2.0._

## 1. Apply the playbook

```bash
make site
```

The first run replaces an unpinned hook once and reports `changed`. Later runs
report no change. Schedule the first run for a quiet moment on a host where
agents are active, because of the brief window above. `--check` reports a
pending reinstall without performing it.

## 2. Confirm the pin

The receipt records the source as an inline `git` field. This command prints it
whether uv or the test fixture wrote the receipt:

```bash
grep -o 'git = "[^"]*"' "$(uv tool dir)/post-turn-quality-stop-hook/uv-receipt.toml"
```

The value ends in `?rev=` followed by the pinned commit, for example
`git = "https://github.com/leynos/post-turn-quality-stop-hook?rev=<commit>"`.
Then confirm that the command runs:

```bash
test -x "$(command -v post-turn-quality-stop-hook)" && echo executable
```

## 3. Bump the pin (maintainers)

1. Resolve the new release tag to its commit:

   ```bash
   git ls-remote https://github.com/leynos/post-turn-quality-stop-hook \
     'refs/tags/<tag>^{}'
   ```

2. Replace `uv_tools_post_turn_hook_rev` in
   `ansible/ansible_collections/df12/workstation/roles/uv_tools/defaults/main.yml`
   with that commit, mirror it in the same option of
   `ansible/ansible_collections/df12/workstation/roles/uv_tools/meta/argument_specs.yml`,
   and update the tag named in the comment above it. Those two lines are the
   only places the commit is named.
3. Apply the playbook. Every host reinstalls the hook once.

## 4. Roll back (optional)

Set `uv_tools_post_turn_hook_rev` to the previous full commit and apply the
playbook. The receipt then differs from the pin, so each host reinstalls the
earlier commit in place. A host cannot be returned to the floating, unpinned
install: the role no longer manages the hook that way.

Rolling the role back to a release before this change leaves the pinned hook
installed. That release treats any installed copy as current, so it does not
touch it.

## What does not need to change

- Inventory and group variables: the pin lives in the role defaults.
- Other `uv_tools` entries still float and are installed as before.
- A host whose receipt already records the pinned commit is left unchanged, as
  long as the command the receipt names exists and is an executable regular
  file. A host with a damaged command is repaired, not left alone.
- Calls to `df12.packaging.uv_tool` that omit `reinstall` behave as before.

## Migration checklist

- [ ] Confirm `git` is installed on each managed host.
- [ ] Apply the playbook at a quiet moment for the first reinstall.
- [ ] Confirm the receipt's `git` field ends in the pinned commit.
- [ ] Confirm `post-turn-quality-stop-hook` is executable.
- [ ] Re-run the playbook and confirm it reports no change.

## Common errors and fixes

- **Error:** the pin assertion fails with a message that begins:
  `uv_tools_post_turn_hook_rev must be the full 40-digit lower-case commit`
  - **Fix:** Set the revision to a 40-character lower-case hex commit, not a
    tag, branch, abbreviated or upper-case SHA, and set the repository to a
    plain `https` URL.
- **Error:** uv fails to install the hook with:
  `cause: Git executable not found. Ensure that Git is installed and available.`
  - **Fix:** Install `git` on the managed host and re-run the playbook.
- **Error:** the `Read the post-turn quality hook receipt` task fails with:
  `file is not readable: <path>/post-turn-quality-stop-hook/uv-receipt.toml`
  - **Fix:** Repair the file's permissions, or remove the damaged tool
    environment, then re-run. The role does not reinstall the hook over an
    unreadable receipt.

See the [users' guide](users-guide.md#post-turn-quality-hook-pin) for the
variables and the receipt checks.
