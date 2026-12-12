# Git role

Configure an account's global Git settings: the committer identity and every
entry of `git_settings`, a list of `name` and `value` mappings that is empty by
default. A site that wants an opt-in `git difft` alias sets `alias.difft` to
`-c diff.external=difft diff`. The role removes `diff.external` from the
account's global file when present, instead of making Difftastic the default
diff engine. A value inherited from a file included by the global config is
left unmanaged and reported.

Run the role as the account whose global Git settings it should manage, not as
root: it writes that account's global file. Set `git_user_name` and
`git_user_email` to choose the committer identity; the defaults derive a
placeholder from the account's login and host name. See the
[Git configuration guide](../../../../../../docs/git-configuration.md) for
migration, usage, verification, and the owner-user Molecule regression coverage.
