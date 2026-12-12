#!/bin/sh
# Stand-in for the Lody CLI. `login` records its call and succeeds.
#
# `daemon-runner` mirrors the real supervisor's process shape: it stays in the
# foreground as the unit's main process, starts `start` as a child with the
# supervision environment, and on SIGTERM stops the child and exits zero. The
# worker (`start`) records the environment it received, so the scenario can
# prove that the unit runs the supervisor rather than a bare worker.
log_dir="${HOME}/.local/state"
mkdir -p "${log_dir}"
printf '%s\n' "$*" >> "${log_dir}/fake-lody.log"
case "$1" in
daemon-runner)
	trap 'kill "${worker}" 2>/dev/null; wait "${worker}"; exit 0' TERM INT
	LODY_DAEMON_SUPERVISED=1 LODY_SUPERVISOR_CONTRACT=3 \
		LODY_SUPERVISOR_PID="$$" "$0" start &
	worker=$!
	wait "${worker}"
	# The worker ended without a stop request, which the real runner would
	# restart; the stand-in reports failure so systemd's Restart= is visible.
	exit 1
	;;
start)
	printf 'supervised=%s contract=%s supervisor_pid=%s\n' \
		"${LODY_DAEMON_SUPERVISED:-unset}" "${LODY_SUPERVISOR_CONTRACT:-unset}" \
		"${LODY_SUPERVISOR_PID:-unset}" > "${log_dir}/fake-lody-worker.env"
	# Stay a shell rather than exec `sleep`, so this process keeps the
	# `lody start` command line that the scenario and `sysdoctor` recognize.
	trap 'kill "${idle}" 2>/dev/null; exit 0' TERM INT
	sleep infinity &
	idle=$!
	wait "${idle}"
	;;
esac
