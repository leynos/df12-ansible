"""Fixture scripts shared by coderabbit_cli role behaviour tests.

The harness owns the successful fake CLI. These constants replace it for the
failure paths: a rejected credential that echoes the key on stderr, a failed
verification with a known status, a signal-terminated version check, and a
version check that outlives the command timeout.
"""

from __future__ import annotations

AUTH_FAILURE_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "set -euo pipefail\n"
    'if [ "${1:-}" = "auth" ] && [ "${2:-}" = "login" ]; then\n'
    '  printf "authentication rejected for key %s\\n" "${4:-}" >&2\n'
    "  exit 1\n"
    "fi\n"
    "exit 0\n"
)

# A version check that fails with a non-zero status and output proves the role
# surfaces the verification command's return code and bounded diagnostic.
VERIFICATION_FAILURE_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "set -euo pipefail\n"
    'if [ "${1:-}" = "-V" ] || [ "${1:-}" = "--version" ]; then\n'
    '  printf "unsupported binary format\\n" >&2\n'
    "  exit 3\n"
    "fi\n"
    "exit 0\n"
)

# A version check killed by a signal has no ordinary exit status, which is one
# of the shapes the module reports without an `rc`.
SIGNALLED_STATUS_SCRIPT = (
    "#!/usr/bin/env bash\n"
    'if [ "${1:-}" = "-V" ] || [ "${1:-}" = "--version" ]; then\n'
    '  kill -SEGV "$$"\n'
    "fi\n"
    "exit 0\n"
)

# A version check that outlives the installer's command timeout is the other
# shape with no real exit status.
TIMEOUT_SCRIPT = (
    "#!/usr/bin/env bash\n"
    'if [ "${1:-}" = "-V" ] || [ "${1:-}" = "--version" ]; then\n'
    "  sleep 60\n"
    "fi\n"
    "exit 0\n"
)
