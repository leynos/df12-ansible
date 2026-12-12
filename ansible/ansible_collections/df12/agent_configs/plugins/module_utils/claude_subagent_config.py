"""Preserve imports for the relocated claude_subagent_config utility.

Implementation and reuse scope are documented in claude_dom.
"""

from .claude_dom import (
    _IDENTIFIER_DESCRIPTION as _IDENTIFIER_DESCRIPTION,
)
from .claude_dom import (
    _IDENTIFIER_PATTERN as _IDENTIFIER_PATTERN,
)
from .claude_dom import (
    _PROJECT_AGENT_SEGMENTS as _PROJECT_AGENT_SEGMENTS,
)
from .claude_dom import (
    _USER_AGENT_DIR as _USER_AGENT_DIR,
)
from .claude_dom import (
    MANAGED_FRONTMATTER_KEYS as MANAGED_FRONTMATTER_KEYS,
)
from .claude_dom import (
    SCOPE_CONFIG as SCOPE_CONFIG,
)
from .claude_dom import (
    build_frontmatter as build_frontmatter,
)
from .claude_dom import (
    resolve_path as resolve_path,
)
from .claude_dom import (
    validate_identifiers as validate_identifiers,
)
from .claude_dom import (
    validate_subagent_params as validate_subagent_params,
)
