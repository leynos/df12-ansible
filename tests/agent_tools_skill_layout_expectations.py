"""The independently expected agent_tools skill matrix.

The verifier must observe every skill the role promises for each configured
agent. These expectations are written out here, rather than read from the
role's production variables, so a mistake in the matrix under test cannot
silently agree with itself. Both the static wiring tests and the behavioural
tests build their assertions from this one source.

Paths are relative to the managed home directory.
"""

RELATIVE_ROOTS = (
    ".agents/skills",
    ".claude/skills",
    ".cursor/skills",
    ".factory/skills",
)
"""The four reusable agent roots, in the order the verifier declares them."""

COMMON_SKILLS = (
    "agent-helper-skill",
    "nextest",
    "vidai-mock",
    "git-donkey-worktrees",
    "rust-skill",
    "python-skill",
    "df12-documentation-skill",
    "agent-browser",
)
"""The reusable pack set published to every supported agent."""

DEEPSEEK_SKILLS = (
    "agent-helper-skill",
    "nextest",
    "vidai-mock",
    "git-donkey-worktrees",
    "rust-skill",
    "python-skill",
    "df12-documentation-skill",
    "agent-browser",
)
"""DeepSeek's individually managed skills, including the browser pack."""

RELATIVE_PAIRS = [(root, name) for root in RELATIVE_ROOTS for name in COMMON_SKILLS] + [
    (".deepseek/skills", name) for name in DEEPSEEK_SKILLS
]
"""Every expected ``(root, skill)`` pair relative to the managed home."""
