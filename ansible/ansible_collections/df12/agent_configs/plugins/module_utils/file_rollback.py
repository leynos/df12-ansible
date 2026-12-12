"""Preserve imports for the relocated file_rollback utility.

Implementation and reuse scope are documented in file_backup.
"""

from .file_backup import (
    FileSnapshot as FileSnapshot,
)
from .file_backup import (
    restore_snapshot as restore_snapshot,
)
from .file_backup import (
    snapshot_path as snapshot_path,
)
