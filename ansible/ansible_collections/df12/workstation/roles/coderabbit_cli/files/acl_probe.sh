#!/bin/sh
# Report the mode a new file receives inside a directory, then delete it.
#
# The probe exists to expose inherited default ACLs: a default ACL overrides
# `umask`, and `chmod` cannot clear it after the fact. Creation is exclusive
# (`set -C`) so a stale probe left by an interrupted run is never reopened and
# mistaken for a fresh result, and numbered names keep concurrent role runs
# off each other's probe.
#
# The caller passes the path prefix; on success the script prints the creation
# mode and the chosen path (for example `600 /home/me/.coderabbit/.acl-probe.0`)
# on standard output. A failed create advances to the next name only when that
# name then exists; any other failure, and an exhausted range, print a
# `[coderabbit-cli-auth-acl]` diagnostic and exit non-zero.
#
# A peer can create a probe, make this create fail, and delete it again before
# the existence check below. The name is then free but this run had been told it
# was taken, so a failed create whose name no longer exists is retried on the
# same name, a bounded number of times, before it counts as a real failure.
set -u
umask 077
set -C
base=$1
n=0
vanished=0
while [ "$n" -lt 10 ]; do
    probe="$base.$n"
    if (printf "" > "$probe") 2>/dev/null; then
        mode=$(stat -c %a "$probe" 2>/dev/null) || mode=
        if ! rm -f "$probe" 2>/dev/null; then
            printf '[coderabbit-cli-auth-acl] could not remove the ACL ' >&2
            printf 'probe %s; remove it by hand, then run the role again.\n' \
                "$probe" >&2
            exit 1
        fi
        case $mode in
            [0-7][0-7][0-7] | [0-7][0-7][0-7][0-7])
                printf '%s %s\n' "$mode" "$probe"
                exit 0
                ;;
        esac
        printf '[coderabbit-cli-auth-acl] could not read the mode of the ' >&2
        printf 'ACL probe %s (stat reported %s); check the filesystem tools, ' \
            "$probe" "${mode:-nothing}" >&2
        printf 'then run the role again.\n' >&2
        exit 1
    fi
    if [ -e "$probe" ]; then
        n=$((n + 1))
        continue
    fi
    if [ "$vanished" -lt 100 ]; then
        vanished=$((vanished + 1))
        continue
    fi
    printf '[coderabbit-cli-auth-acl] could not create the ACL probe %s; ' \
        "$probe" >&2
    printf 'check the filesystem and permissions, then run the role again.\n' >&2
    exit 1
done
printf '[coderabbit-cli-auth-acl] every probe name from %s.0 to %s.9 is ' \
    "$base" "$base" >&2
printf 'already taken by an interrupted run; remove those files, then run ' >&2
printf 'the role again.\n' >&2
exit 1