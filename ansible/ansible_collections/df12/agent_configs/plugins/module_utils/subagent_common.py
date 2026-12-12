# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Preserve imports for the shared subagent provisioning helpers.

The implementation and reuse scope are documented in :mod:`subagents`.
"""

from .subagents import (
    ScopeConfig as ScopeConfig,
)
from .subagents import (
    SubagentOperationContext as SubagentOperationContext,
)
from .subagents import (
    resolved_scope as resolved_scope,
)
from .subagents import (
    resolved_slug as resolved_slug,
)
from .subagents import (
    run_identifier_validation as run_identifier_validation,
)
from .subagents import (
    run_markdown_file_operation as run_markdown_file_operation,
)
from .subagents import (
    run_path_resolution as run_path_resolution,
)
from .subagents import (
    run_present_frontmatter_build as run_present_frontmatter_build,
)
from .subagents import (
    validate_extra_frontmatter_against_managed_keys,
)
from .subagents import (
    validate_identifier_fields as validate_identifier_fields,
)
from .subagents import (
    validate_optional_string_fields as validate_optional_string_fields,
)

__all__ = [
    "ScopeConfig",
    "SubagentOperationContext",
    "resolved_scope",
    "resolved_slug",
    "run_identifier_validation",
    "run_markdown_file_operation",
    "run_path_resolution",
    "run_present_frontmatter_build",
    "validate_extra_frontmatter_against_managed_keys",
    "validate_identifier_fields",
    "validate_optional_string_fields",
]
