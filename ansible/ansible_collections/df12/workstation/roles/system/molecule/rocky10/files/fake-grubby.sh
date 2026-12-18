#!/bin/bash
# A grubby stand-in for the system role scenario and its pytest harness.
#
# Containers share the host kernel and have no boot entries, so a real grubby
# has nothing to edit. This script keeps one `args` line per fake boot entry in
# fake-grubby.entries beside itself, answers `--info=ALL` from them, applies
# `--update-kernel=ALL` with `--args` and `--remove-args`, and appends every
# call to fake-grubby.log so a test can assert the exact arguments.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
entries="${here}/fake-grubby.entries"
log="${here}/fake-grubby.log"
printf '%s\n' "$*" >> "${log}"

print_info() {
    local index=0 line
    while IFS= read -r line; do
        printf 'index=%d\nkernel="/boot/vmlinuz-fake-%d"\nargs="%s"\nroot="/dev/fake"\n' \
            "${index}" "${index}" "${line}"
        index=$((index + 1))
    done < "${entries}"
}

# Mirror grubby: `--args=key=value` replaces an existing `key=` argument and
# `--remove-args=key=value` removes only that exact argument.
rewrite_entry() {
    local line="$1" argument key token result=()
    for token in ${line}; do
        for argument in "${requested[@]}"; do
            key="${argument#add:}"
            case "${argument}" in
                add:*) [[ "${token%%=*}" == "${key%%=*}" ]] && continue 2 ;;
                del:*) [[ "${token}" == "${argument#del:}" ]] && continue 2 ;;
            esac
        done
        result+=("${token}")
    done
    for argument in "${requested[@]}"; do
        [[ "${argument}" == add:* ]] && result+=("${argument#add:}")
    done
    printf '%s\n' "${result[*]}"
}

requested=()
for option in "$@"; do
    case "${option}" in
        --info=ALL) print_info; exit 0 ;;
        --update-kernel=ALL) ;;
        --args=*) requested+=("add:${option#--args=}") ;;
        --remove-args=*) requested+=("del:${option#--remove-args=}") ;;
        *) echo "fake grubby: unexpected argument ${option}" >&2; exit 2 ;;
    esac
done
if [[ ${#requested[@]} -eq 0 ]]; then
    echo "fake grubby: nothing to do" >&2
    exit 2
fi

updated="${entries}.new"
: > "${updated}"
while IFS= read -r line; do
    rewrite_entry "${line}" >> "${updated}"
done < "${entries}"
mv "${updated}" "${entries}"
