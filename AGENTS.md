# Assistant instructions

## Code style and structure

- **Code is for humans.** Write code with clarity and empathy—assume a tired
  teammate will need to debug it at 3 a.m.
- **Comment *why*, not *what*.** Explain assumptions, edge cases, trade-offs,
  or complexity. Don't echo the obvious.
- **Clarity over cleverness.** Be concise, but favour explicit over terse or
  obscure idioms. Prefer code that's easy to follow.
- **Use functions and composition.** Avoid repetition by extracting reusable
  logic. Prefer generators or comprehensions, and declarative code to
  imperative repetition when readable.
- **Small, meaningful functions.** Functions should have a clear purpose,
  single responsibility, and obey command/query segregation.
- **Clear commit messages.** Commit messages should be descriptive, explaining
  what was changed and why.
- **Use consistent spelling and grammar.** Comments must use en-GB-oxendict
  ("-ize" / "-yse" / "-our") spelling and grammar, with the exception of
  references to external APIs.
- **Document public APIs comprehensively.** Public functions, classes, and
  methods must have comprehensive NumPy-style docstrings, including clear
  examples that demonstrate usage and outcome where appropriate. This applies
  to Python packages, Ansible modules and module utilities, helper scripts, and
  tests.
- **Keep private helper docstrings concise.** Prefer single-line docstrings for
  private helpers. When a private helper needs an explanatory paragraph,
  inspect whether that need exposes conflated responsibilities, an unclear
  command/query boundary, or another CQRS or cohesion failure:
  - Split the helper when it performs distinct query and command
    responsibilities or combines unrelated concerns.
  - Extract a focused helper when doing so makes the invariant or boundary
    local and simpler.
  - Keep the helper intact when its responsibility is cohesive and the
    explanation documents an unavoidable local constraint; retain the
    paragraph in that case.
- **Structure private helper docstrings selectively.** Use structured
  NumPy-style sections for private helpers only when they describe non-obvious
  behaviour.
- **Keep test documentation meaningful.** Test documentation should omit
  examples that only restate the test logic.
- **Keep file size manageable.** Keep every linted Python file at or below the
  400-line Pylint `max-module-lines` ceiling, including collection modules,
  module utilities, and tests. The default `make lint` CI run must include the
  collection tree so it enforces this ceiling. Extract cohesive helpers into
  `plugins/module_utils/` or split tests by responsibility; do not raise the
  threshold or perform unrelated mechanical splits. When modifying a large
  Ansible module, preserve clear entry points and module documentation.
- **Name things precisely.** Use clear, descriptive variable and function
  names. For booleans, prefer names with `is`, `has`, or `should`.
- **Structure logically.** Each file should encapsulate a coherent module.
  Group related code (for example, models + utilities + fixtures) close
  together.
- **Group by feature, not layer.** Colocate views, logic, fixtures, and helpers
  related to a domain concept rather than splitting by type.
- **Use clear file boundaries.** Each module, component, collection, and role
  should have an obvious responsibility and avoid accidental coupling.

## Documentation maintenance

- **Reference:** Use the Markdown files within `docs/` as the source of truth
  for project requirements and architectural decisions. Start with
  [developers' guide](docs/developers-guide.md), [users' guide](docs/users-guide.md),
  the relevant ADR, and [roadmap](docs/roadmap.md) when orienting within the
  project.
- **Update:** When decisions are made, requirements change, dependencies are
  added or removed, or architectural patterns evolve, proactively update the
  relevant files in `docs/`.
- **Design decisions:** Record substantive decisions in the relevant design
  document. For major decisions, capture an ADR and reference it from the
  related documentation.
- **User-facing behaviour:** Update [users' guide](docs/users-guide.md) for
  provisioning behaviour or operator-facing changes.
- **Internal interfaces:** Document internally facing interfaces and practices
  in [developers' guide](docs/developers-guide.md) or the relevant component
  documentation.
- **Style:** All documentation must adhere to the
  [documentation style guide](docs/documentation-style-guide.md).

## Change quality and committing

- **Atomicity:** Aim for small, focused, atomic changes. Each change and
  subsequent commit should represent a single logical unit of work.
- **Quality gates:** Before considering a change complete or proposing a
  commit, ensure all of the following are met:
  - New functionality or behaviour changes are fully validated by relevant
    unit and behavioural tests.
  - Bug fixes include a failing test before the fix and a passing test
    afterwards.
  - Code passes lint checks.
  - Formatting is correct and validated.
- **For Python files:**
  - **Testing:** Pass all relevant unit, behavioural, property, snapshot, and
    role-contract tests with `make test`.
  - **Linting:** Pass `make lint`. This runs Ruff, the PyPy-backed Pylint
    runner, the DF12 Pylint tier, strict Skylos dead-code detection over
    production modules, Interrogate at 100% docstring coverage, and the
    blocking code-duplication gate. Interrogate
    reads its policy from `[tool.interrogate]` in `pyproject.toml` and scans
    `INTERROGATE_PATHS`: `tests/`, `scripts/` (including the CI helpers),
    `site/tools/`, and all of `ansible/` except nested uv storage, so
    deployable modules, test modules, and Molecule fixtures are all counted;
    `make interrogate` runs it alone and fails on any `MISSED` row. The
    `make lint` target also runs the spelling sub-gate, which covers tracked
    sources and Markdown. Plain `make lint` includes both collections' modules,
    module utilities, full unit-test roots, and both Python Molecule fake-command
    fixtures under the agent_configs roles. Use this override for a narrowed
    collection-only lint run:

    ```bash
    COLLECTION_PYTHON_PATHS="\
    ansible/ansible_collections/df12/agent_configs/plugins/modules \
    ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
    ansible/ansible_collections/df12/agent_configs/plugins/doc_fragments \
    ansible/ansible_collections/df12/agent_configs/tests \
    ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/molecule/rocky10/files/fake-bun.py \
    ansible/ansible_collections/df12/agent_configs/roles/goose/molecule/rocky10/files/fake-goose.py \
    ansible/ansible_collections/df12/packaging/plugins/modules \
    ansible/ansible_collections/df12/packaging/plugins/module_utils \
    ansible/ansible_collections/df12/packaging/tests"
    make lint \
      PYTHON_PATHS="${COLLECTION_PYTHON_PATHS}" \
      PYLINT_TARGETS="${COLLECTION_PYTHON_PATHS}"
    ```

  - **Dead-code exceptions:** Prefer a typed
    `[[tool.skylos.dead_code.entrypoints]]` rule for a verified runtime caller.
    Use `make skylos-allow SYMBOL='<symbol>' REASON='<reason>'` only when that
    boundary cannot be modelled. Both values must contain a non-whitespace
    character; do not use `NAME`, because WSL may inject it as a hostname.
    Record only verified false positives.

  - **Formatting:** Run `make fmt-python` after Python edits; it applies the
    pinned Ruff formatter and import sort to `PYTHON_PATHS` only. Pass
    `make check-fmt`, the non-mutating Python verification gate, before
    committing; it checks the formatter and reports import-order drift with
    `ruff check --select I --diff`, which prints a diff without rewriting
    files. `make fmt` runs both scoped formatters.
  - **Typechecking:** Pass `make typecheck`. This checks the
    repository tests and CodeRabbit installer modules with `ty`.
  - **Public boundary:** `make public-boundary` runs within `make lint`. It
    classifies every tracked path against `public-manifest.txt`,
    `site/private-paths.txt` and `site/split-pending.txt`, then scans the
    public-bound paths for the private identifiers in
    `site/private-denylist.txt`. It runs in block mode
    (`PUBLIC_BOUNDARY_MODE=block`), so a finding in a public-bound path, an
    unclassified path or a doubly classified path fails the gate. Classify
    every new file; see the developers' guide, "Public boundary guard".
  - **Duplication:** Pass `make duplication`, which `make lint` also runs. It
    scores the maintained production roots with the pinned nose detector and
    fails while any family in the top-30 ranked surface is unsuppressed.
    Extract genuinely shared logic into one helper at the layer that owns the
    concept; otherwise record a considered exception with
    `make duplication-allow FIRST='path[::name]' [SECOND='path[::name]'] REASON='...'`,
    which must account for every member of the family. `REASON` must be
    specific and reviewable; never auto-baseline the initial scan or use a
    repository-wide wildcard. `top = 30` is a ranking budget, not a
    completeness guarantee, so a green run says nothing about lower-ranked
    duplication. See
    [ADR 0021](docs/adrs/adr-0021-code-duplication-gate.md) and the developers'
    guide.
  - Temporary lint suppressions, including any module-line exception, must
    link to a tracked issue that contains the removal plan.
- **For Ansible files:**
  - **Static and unit testing:** Pass `make test`. This includes parsed-YAML
    role and playbook contracts, pytest tests that execute modules through the
    repository harnesses, and both collection-local unit-test trees.
  - **Site syntax:** When changing `ansible/site.yml`, inventory wiring, site
    variables, or roles used by the site playbook, run the developers' guide's
    syntax-only invocation with its documented Ansible environment:

    ```bash
    export PACKAGING_MODULES=./ansible/ansible_collections/df12/packaging/plugins/modules
    export AGENT_MODULES=./ansible/ansible_collections/df12/agent_configs/plugins/modules
    export ANSIBLE_LIBRARY="${PACKAGING_MODULES}:${AGENT_MODULES}"
    ANSIBLE_CONFIG=./ansible/site.cfg \
    ANSIBLE_COLLECTIONS_PATH=./ansible/ansible_collections \
    ANSIBLE_MODULE_UTILS=./ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
    ansible-playbook -i ansible/inventory.ini ansible/site.yml --syntax-check
    ```

    Run `make check` separately for the inventory-backed `--check --diff` dry
    run. It connects over SSH to each host in `ansible/inventory.ini` as that
    host's `ansible_user`. Before running it, probe that access without
    prompting, for example
    `ssh -o BatchMode=yes -o ConnectTimeout=10 root@example-host true`.
    If the probe fails, skip `make check`: do not retry it, work around it, or
    change keys, inventory or SSH configuration to make it pass. A skipped
    `make check` is not a failed or outstanding gate, so it must not block a
    commit or hold a stop hook open. Report that it was skipped and why, so the
    operator can run it from a host with access.
  - **Public Ansible lint:** Run `make ansible-lint` for changes to a public
    role, the example playbook in `examples/` or a Molecule scenario. It runs
    with no inventory, vault or private file, so it also runs in an exported
    tree, and it uses `.ansible-lint-public.yml`.
  - **Makefile layers:** `Makefile` is complete on its own; `site.mk` (private)
    adds the inventory-backed targets and extends each gate through the
    `SITE_*` hook variables. Run `make SITE_MK= <gate>` to see a gate as the
    public tree sees it. Never name an inventory, vault, `site/`, `python/` or
    private role in `Makefile`.
  - **Export rehearsal:** After a change that adds, moves or reclassifies a
    path, run `make export-rehearsal EXPORT_DIR=<empty directory outside the
    repository>`. It exports the public paths and runs the public gates there;
    it refuses while `site/split-pending.txt` has an entry.
  - **Ansible lint:** Run `make ansible-lint-site` for changes to the site
    playbook or the site roles under `ansible/roles`, and for the Molecule
    scenario playbooks of those roles and of the `df12.workstation` roles. The
    target supplies the in-tree collection, module, and module-utils paths and
    handles the absent-vault case; do not replace it with a bare
    `ansible-lint ansible/site.yml` invocation.
    `make ansible-lint-site` covers only the site playbook, the site roles and
    the Molecule scenario playbooks; it follows the `df12.workstation` roles the
    site playbook names. Lint collection-owned roles directly under the default
    strict profile with the developers' guide's documented Ansible environment.
    Exclude the role's `molecule` directory (its helper task files are not
    playbooks, and `make ansible-lint-site` lints the scenario playbooks), and
    keep the default collection paths so that `community.general` resolves. For
    example:

    ```bash
    export PACKAGING_MODULES=ansible/ansible_collections/df12/packaging/plugins/modules
    export AGENT_MODULES=ansible/ansible_collections/df12/agent_configs/plugins/modules
    export ANSIBLE_LIBRARY="${AGENT_MODULES}:${PACKAGING_MODULES}"
    ANSIBLE_COLLECTIONS_PATH=ansible/ansible_collections:~/.ansible/collections:/usr/share/ansible/collections \
    ANSIBLE_MODULE_UTILS=ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
    ansible-lint ansible/ansible_collections/df12/workstation/roles/uv_tools \
      --exclude ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule
    ```

  - **End-to-end role coverage:** Run `make test-podman` on a Podman-capable
    host when changing a role, playbook, module, module utility, or Molecule
    scenario whose behaviour affects managed hosts. The target runs the
    repository's Rocky 10 Molecule scenarios through uv-managed Ansible and
    Molecule dependencies.
  - **Repository-owned gates:** `yamllint` is installed by the development
    environment but is not a standalone repository gate, and `ansible-test` is
    not wired into this repository's Makefile or CI. Do not substitute either
    for the Makefile-backed pytest, Ansible-lint, syntax, or Molecule gates.
- **For Markdown files (`.md` only):**
  - **Linting:** Pass `make markdownlint`.
  - **Mermaid diagrams:** Pass `make nixie`.
- **Committing:**
  - Only changes that meet all applicable quality gates should be committed.
  - Write clear, descriptive commit messages following these rules:
    - Use the imperative mood in the subject line.
    - Keep the subject around 50 characters or fewer.
    - Separate the body with a blank line and explain *what* and *why* in
      lines wrapped at approximately 72 columns.
    - Use Markdown for formatted text inside the body.
  - Do not commit changes that fail any applicable quality gate.

## Refactoring heuristics and workflow

- **Recognizing refactoring needs:** Regularly assess the codebase for
  refactoring opportunities. Consider refactoring when you observe:
  - **Long methods/functions:** functions that are excessively long or try to
    do too many things.
  - **Duplicated code:** identical or very similar code blocks.
  - **Complex conditionals:** deeply nested or overly complex conditionals.
  - **Large code blocks for single values:** significant logic dedicated to
    calculating or deriving one value.
  - **Primitive obsession / data clumps:** simple values frequently passed
    together that may indicate a missing abstraction.
  - **Excessive parameters:** functions or modules requiring too many
    parameters.
  - **Feature envy:** functions that focus more on another component's data
    than their own.
  - **Shotgun surgery:** one change that forces many files to be edited.
- **Abstraction / module utility / helper policy:** Before adding an
  abstraction, Ansible module utility, or helper:
  - Sweep the repository to confirm there is no equivalent helper, module, or
    abstraction.
  - Document the new abstraction's intended scope and reuse policy.
  - Record the decision in the relevant ADR or developers' guide section.
- **Post-commit review:** After functional changes or bug fixes that meet
  quality gates, review changed code and adjacent areas using these heuristics.
- **Separate atomic refactors:** Implement required refactoring in a separate
  atomic commit after the functional change and pass all relevant gates again.

## Python verification and testing

- Use pytest for unit and contract tests and pytest-bdd for behavioural tests.
  Cover happy paths, unhappy paths, and relevant edge cases.
- Keep repository-level role and module contracts in `tests/`, collection unit
  tests beside their collection under
  `ansible/ansible_collections/<namespace>/<collection>/tests/unit`, and script
  tests in `scripts/tests`. `make test` is the source of truth for those pytest
  roots. The Molecule-adjacent fake-uv tests are outside that gate; run them
  directly:

  ```bash
  uv run --with pytest --with hypothesis pytest -v \
    ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule/rocky10/tests
  ```

- Use the repository's Ansible module fixtures and helpers rather than
  inventing a second module execution harness. Use the `ansible-runner` role
  harness for local role behaviour that can be exercised without a container.
- Use Syrupy snapshots when multivariant rendered output or configuration
  format consistency is relevant. Snapshots must capture focused,
  reviewer-useful contracts and be paired with semantic assertions. Normalize
  timestamps, paths, random identifiers, ordering-dependent mappings,
  hostnames, and environment-specific values before snapshotting.
- Add end-to-end Molecule tests when a change affects managed-host workflows,
  role integration, system packages, services, or owner-user configuration.
- Use Hypothesis when a change introduces an invariant over a range of inputs,
  states, orderings, paths, or transitions.
- Run relevant unit, behavioural, property, snapshot, and end-to-end suites
  before and after each change.

## Ansible development and testing

- Treat collections, modules, module utilities, roles, playbooks, inventory,
  and Molecule scenarios as first-class code.
- Preserve the repository's accepted mixed layout:
  - Reusable agent-configuration and packaging modules live in
    `ansible/ansible_collections/df12/agent_configs` and
    `ansible/ansible_collections/df12/packaging`.
  - The public provisioning roles live in
    `ansible/ansible_collections/df12/workstation/roles` and are addressed as
    `df12.workstation.<role>`.
  - Site-local orchestration and host-specific policy live in the site wrapper
    roles under `ansible/roles`, `ansible/site.yml`, `ansible/group_vars`, and
    `ansible/host_vars`.
  - Do not move a site wrapper into a collection merely because it uses a
    collection module. Follow
    [ADR 002](docs/adrs/adr-0002-collection-boundary.md) and document the role
    variable contract before changing that boundary.
- Put reusable Python module logic in collection-owned `plugins/modules` and
  `plugins/module_utils`; keep host-specific wiring in roles and playbooks.
- Maintain Ansible module metadata and examples alongside the implementation.
  Apply the Python docstring policy to module helpers and utilities as well as
  ordinary Python packages and tests.
- Add or update pytest unit tests for module and module-utility logic in the
  owning collection's `tests/unit` tree. Use repository-level tests for
  site-role wiring, parsed YAML contracts, and cross-collection behaviour.
- Use pytest-bdd for operator-visible provisioning behaviour, Syrupy for stable
  rendered artefacts, and Hypothesis for meaningful invariants; do not add a
  tool merely to satisfy a checklist.
- Use Molecule for managed-host behaviour. Scenarios use Rocky Linux 10,
  default to the Podman driver, and exercise dependency, destroy, syntax,
  create, prepare, converge, idempotence, verify, and final destroy where the
  scenario requires those stages.
- Always run Molecule through `make test-podman` for the full gate. The
  Makefile supplies collection and module paths and a uv-managed Molecule
  environment. Focused `molecule converge` or `molecule verify` commands are
  useful during development but do not replace the full target.
- Preserve test isolation. Every platform name and persistent fact-cache path
  must include `MOLECULE_INSTANCE_SUFFIX`. Let the Makefile generate its
  bounded user/branch/process suffix locally, and set a unique explicit suffix
  in CI or unusual manual runs.
- Run repository gates sequentially: do not start several local gate or test
  runs at the same time on one machine. Development machines have limited
  resources and may host many agents at once, and nothing bounds the total load
  if each of them launches concurrent runs, so each agent runs one gate at a
  time.
  - The rule does not forbid parallelism inside a single run, which that run's
    own configuration bounds: `PYTEST_XDIST` for `make test`,
    `PYTEST_ADMISSION_XDIST` (`-n 2` by default) for
    `make test-admission-transitions`, and `MOLECULE_JOBS` for
    `make test-podman`. Nor does it restrict parallelism in CI, including
    several runners where warranted.
  - Locally, give an explicit worker count that the machine's cores and memory
    can carry, for example `PYTEST_XDIST="-n 4"`. Do not use `-n auto`, which
    takes every core of a shared machine. It suits a CI runner dedicated to the
    job, as `lint-test` expects. If `CI_RUNNER_LABEL` points that job at a
    runner that is not dedicated, it needs an explicit count.
  - Do not add external `make -j` parallelism, run private scenario targets
    concurrently, or overlap a gate with another gate.
- Keep the supported driver wiring intact: `MOLECULE_DRIVER` selects the
  installed OCI runtime, `CONTAINER_DRIVER` carries it into scenario
  configuration, and CI pins Podman explicitly.
- Use each scenario's `prepare.yml` for deterministic Rocky 10 prerequisites,
  `converge.yml` for applying the role, and `verify.yml` for observable
  assertions. Preserve idempotence coverage unless the scenario documents why
  it is not applicable.
- Keep collection and role documentation in `docs/users-guide.md` and
  developer workflow details in `docs/developers-guide.md` current with each
  change.
- After each major implementation milestone, run
  `coderabbit review --agent`, address every still-valid concern, and record
  the outcome in the relevant ExecPlan when the work has one.

## Markdown guidance

- Validate Markdown using `make markdownlint`.
- Run `make fmt-markdown` after Markdown edits to format Markdown and fix
  table markup; `make fmt` runs both scoped formatters.
- Validate Mermaid diagrams with `make nixie`.
- Wrap Markdown paragraphs and bullets at 80 columns.
- Wrap code blocks at 120 columns.
- Do not wrap tables or headings.
- Use dashes for list bullets.
- Use GitHub-flavoured Markdown footnotes (`[^1]`).

<!-- typos-config-builder:agents-md:start -->

## Spelling

- `make spelling` runs the pinned `typos-config-builder gate`, which
  regenerates `typos.toml` from the shared en-GB-oxendict dictionary and
  `typos.local.toml`, then checks spelling and the shared phrase corrections.
- `typos.toml` is generated: never edit it by hand. Put narrow
  repository-specific exceptions in `typos.local.toml`, as exact or full-line
  patterns rather than bare accepted words.
- When `make spelling` changes `typos.toml`, commit the regenerated file. If
  the change is unrelated to your work, commit it in a separate base pull
  request and stack your branch on it, so each review diff stays focused.

<!-- typos-config-builder:agents-md:end -->

## Project documentation

Record design decisions in the relevant design document. For substantive
decisions, record an ADR following the documentation style guide and reference
it from the related developer or user documentation.

Update `docs/users-guide.md` for changes to provisioning or operator-facing
behaviour. Document internally facing interfaces and practices in
`docs/developers-guide.md` or the relevant component documentation.

## Python development guidelines

For Python development, refer to the detailed guidelines in `.rules/`:

- [Python code style guidelines](.rules/python-00.md) — Core Python 3.12 style
  conventions.
- [Python context managers](.rules/python-context-managers.md) — Best
  practices for context managers.
- [Python exceptions and logging][python-exceptions] — Raising and handling
  exceptions and logging.
- [Python generators](.rules/python-generators.md) — Generator and iterator
  patterns.
- [Python project configuration](.rules/python-pyproject.md) —
  `pyproject.toml` and packaging.
- [Python return patterns](.rules/python-return.md) — Function return
  conventions.
- [Python typing](.rules/python-typing.md) — Type annotation best practices.

[python-exceptions]: .rules/python-exception-design-raising-handling-and-logging.md

## Key takeaway

These practices help maintain a high-quality Ansible and Python codebase and
support reliable collaboration.
