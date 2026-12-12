#!/bin/bash
# Seed a realistic pre-migration ~/.lody tree as the Molecule owner.
#
# Two bare repositories with linked worktrees whose paths contain spaces, and a
# hard-linked file pair, so the shared-storage migration has the shapes that
# can silently break: path quoting, worktree back-references and link counts.
# Also creates a checkout outside ~/.lody for the launcher's refusal check.
set -euo pipefail

home=/home/cgowner
# Owners with private groups commonly use umask 002; the migration must not
# leave the resulting group-write bit on a tree the engine's group can reach.
umask 002

git_as_fixture() {
    git -c user.name=Fixture -c user.email=fixture@example.invalid \
        -c init.defaultBranch=main "$@"
}

seed_repository() {
    local name="$1" seed
    seed="$(mktemp -d)"
    git_as_fixture init --quiet "${seed}"
    mkdir -p "${seed}/src/nested"
    printf 'fixture\n' > "${seed}/tracked.txt"
    printf 'nested\n' > "${seed}/src/nested/module.txt"
    git_as_fixture -C "${seed}" add .
    git_as_fixture -C "${seed}" commit --quiet -m "fixture ${name}"
    mkdir -p "${home}/.lody/repos/${name}/worktrees"
    # `--no-hardlinks` keeps the bare repository independent of the seed, so the
    # only hard links left are the ones recorded below.
    git_as_fixture clone --quiet --bare --no-hardlinks "${seed}" \
        "${home}/.lody/repos/${name}/bare.git"
    rm -rf "${seed}"
}

add_worktree() {
    local name="$1" id="$2"
    git_as_fixture --git-dir="${home}/.lody/repos/${name}/bare.git" \
        worktree add --quiet -b "fixture-${id// /-}" \
        "${home}/.lody/repos/${name}/worktrees/${id}"
}

seed_repository "project one"
add_worktree "project one" "alpha tree"
add_worktree "project one" "beta tree"
add_worktree "project one" "scratch tree"
seed_repository "project two"
add_worktree "project two" "gamma tree"

alpha="${home}/.lody/repos/project one/worktrees/alpha tree"
ln "${alpha}/tracked.txt" "${alpha}/tracked-link.txt"

# A repository the launcher must refuse: a real checkout, but not under Lody.
outside="${home}/outside repo"
mkdir -p "${outside}"
git_as_fixture init --quiet "${outside}"
printf 'outside\n' > "${outside}/tracked.txt"
git_as_fixture -C "${outside}" add .
git_as_fixture -C "${outside}" commit --quiet -m outside
