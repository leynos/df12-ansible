"""Documentation contract patterns and snapshot anchors.

These constants are the data half of the documentation contracts. They are
kept apart from the projection logic in :mod:`documentation_projection` so
both the pytest suite and the snapshot maintenance CLI share one definition,
and so neither module outgrows the repository's module-size limit.

Each pattern pairs a human-readable label with a regular expression that must
match somewhere in the named documentation section. Each snapshot anchor adds
a third element: a literal snippet located in the live documentation, whose
containing line is copied verbatim into the generated snapshot. That keeps the
snapshot an independent oracle -- it cannot be satisfied by editing this file
alone.
"""

from __future__ import annotations

import typing as typ

DEVELOPERS_GUIDE_PATTERNS: typ.Final[tuple[tuple[str, str], ...]] = (
    ("normative ADR", r"`docs/adrs/adr-0002-collection-boundary\.md`"),
    ("collection surface", r"`df12\.agent_configs`"),
    ("package surface", r"`df12\.packaging`"),
    ("site-local boundary", r"site-local"),
    ("switch target", r"`ansible/site\.yml`"),
    ("provisioning baseline", r"`make site`"),
    ("check baseline", r"`make check`"),
    ("intentional delta rule", r"intentional"),
    ("ordering rule", r"ordering semantics"),
    ("wrapper rule", r"wrapper"),
    ("pytest validation", r"pytest"),
    ("molecule validation", r"Molecule"),
    ("podman validation", r"Podman"),
    ("documentation gates", r"documentation gates"),
)

ROLE_VARIABLE_CONTRACT_PATTERNS: typ.Final[tuple[tuple[str, str], ...]] = (
    (
        "defaults source",
        r"`defaults/main\.yml`.*non-secret.*low-precedence.*public defaults",
    ),
    (
        "argument spec source",
        r"`meta/argument_specs\.yml`.*public schema.*types.*required",
    ),
    (
        "vars internal only",
        r"`vars/main\.yml`.*internal.*not.*public interface",
    ),
    (
        "required secret ownership",
        r"required secrets.*site-local",
    ),
    (
        "secret log suppression",
        r"secret-bearing tasks.*`no_log: true`",
    ),
    (
        "feature flag convention",
        r"feature flags.*role-prefixed booleans",
    ),
    (
        "site-local wrapper policy",
        r"site-local.*private repositories.*Vault variable names.*package selections",
    ),
    (
        "role validation expectation",
        r"pytest.*Molecule.*Podman",
    ),
)

ROLE_VARIABLE_CONTRACT_SNAPSHOT_ANCHORS: typ.Final[tuple[tuple[str, str, str], ...]] = (
    (
        "defaults source",
        "defaults come from `defaults/main.yml`",
        "`defaults/main.yml`",
    ),
    (
        "argument spec source",
        "argument specs come from `meta/argument_specs.yml`",
        "`meta/argument_specs.yml`",
    ),
    (
        "vars internal only",
        "`vars/main.yml` remains internal",
        "`vars/main.yml` is internal",
    ),
    (
        "required secret ownership",
        "required secrets stay site-local",
        "required secrets stay site-local",
    ),
    (
        "secret log suppression",
        "secret tasks use `no_log: true`",
        "`no_log: true`",
    ),
    (
        "feature flag convention",
        "feature flags use role-prefixed booleans",
        "role-prefixed booleans",
    ),
    (
        "site-local wrapper policy",
        "site-local wrappers own owner policy",
        "site-local wrappers responsible",
    ),
    (
        "role validation expectation",
        "runtime role changes use Molecule with Podman",
        "Molecule with Podman",
    ),
)

ADR_002_PATTERNS: typ.Final[tuple[tuple[str, str], ...]] = (
    ("collection ownership", r"Reusable collection code owns"),
    ("site-local ownership", r"Site-local orchestration owns"),
    ("agent collection", r"`df12\.agent_configs`"),
    ("package collection", r"`df12\.packaging`"),
    ("playbook ownership", r"site playbook owns host orchestration"),
    ("no wholesale moves", r"must not move a local role wholesale"),
    ("compatibility rule", r"compatibility rule"),
    ("site command", r"`make site`"),
    ("check command", r"`make check`"),
    ("wrapper allowance", r"wrapper"),
)

ADR_002_NORMATIVE_PATTERNS: typ.Final[tuple[tuple[str, str], ...]] = (
    (
        "collection ownership",
        (
            r"Reusable collection code owns behaviour.*documented variables.*"
            r"without the owner's hostnames.*Vault\s+files.*SSH keys.*"
            r"private repositories.*preferred package profile"
        ),
    ),
    (
        "site-local ownership",
        (
            r"Site-local orchestration owns the concrete managed-host profile.*"
            r"packages\s+are installed.*private repositories\s+are cloned.*"
            r"vaulted\s+secrets are passed.*services are enabled"
        ),
    ),
    (
        "compatibility baseline",
        (
            r"Extracted roles must satisfy the compatibility rule.*"
            r"`docs/developers-guide\.md`.*`ansible/site\.yml`.*"
            r"`make site`.*`make check`.*managed-host profile"
        ),
    ),
)
