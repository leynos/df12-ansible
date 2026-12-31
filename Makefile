# A variable assigned on the command line is recursive, and make expands it
# whenever it exports it to a child process. That includes every `$(shell ...)`
# call made while parsing this file, so a run identity carrying `$(shell ...)`
# or `$$(...)` would run during parsing, before any recipe or guard could
# reject it. Rewrite such a value as a simply expanded variable first: the
# text is stored rather than expanded, and the explicit `export` keeps the
# child environments it had before. The value is validated once the suffix
# variable is defined, further down this file.
ifneq ($(filter command line,$(origin MOLECULE_INSTANCE_SUFFIX)),)
override MOLECULE_INSTANCE_SUFFIX := $(value MOLECULE_INSTANCE_SUFFIX)
export MOLECULE_INSTANCE_SUFFIX
endif

# The Makefile is the public half of the gates. Everything that needs the
# inventory, the credentials, the private roles or the transitional tools lives
# in the site layer, which this file includes when it exists. The site layer
# sets the hook variables below and adds its own targets; with `SITE_MK=` (empty)
# this file is complete on its own, which is how an exported tree runs.
# The path is captured before the include so that `$(MAKEFILE_LIST)` readings
# further down keep naming this file, not the last file included.
MAKEFILE_PATH := $(lastword $(MAKEFILE_LIST))
SITE_MK ?= $(dir $(MAKEFILE_PATH))site.mk
SITE_PYTHON_PATHS ?=
SITE_TYPECHECK_PATHS ?=
SITE_INTERROGATE_PATHS ?=
SITE_MARKDOWN_PATHS ?=
SITE_MOLECULE_SCENARIO_TARGETS ?=
SITE_TYPECHECK_PREREQUISITES ?=
SITE_TEST_PREREQUISITES ?=
-include $(SITE_MK)
# An included site rule must not become the default goal.
.DEFAULT_GOAL := help

MDLINT ?= markdownlint-cli2
NIXIE ?= nixie
# `make fmt` and `make check-fmt` call mdtablefix directly. `--git` selects the
# Markdown files Git tracks and `--include-untracked` adds the untracked files
# Git does not ignore, so a new document is formatted before it is staged.
# Both modes need mdtablefix 0.6.0 or later; CI pins the version in
# MDTABLEFIX_VERSION in .github/workflows/lint-test.yml.
MDTABLEFIX ?= mdtablefix
MDTABLEFIX_SELECT = --git --include-untracked
MDTABLEFIX_RULES = --wrap --renumber --breaks --ellipsis --fences
# Both default to the committed lock rather than to whatever `molecule` and
# `ansible-galaxy` the caller's PATH happens to supply. The lane's setup step
# runs `molecule-dependencies` on its own, and it no longer installs a Galaxy
# client beside it, so a bare default would fail on a clean checkout with a
# command-not-found rather than running the pinned tool. They stay `?=` so a
# caller may still substitute its own command, which the wiring contracts do;
# the references are recursive, so naming a variable defined further down is
# resolved when a recipe expands it rather than here.
MOLECULE ?= $(MOLECULE_PODMAN_RUN)
ANSIBLE_GALAXY ?= $(ANSIBLE_GALAXY_PODMAN_RUN)
MOLECULE_JOBS ?= $(shell cpus=$$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || printf '1'); jobs=$$((cpus / 3)); if [ "$$jobs" -lt 2 ]; then jobs=2; fi; if [ "$$jobs" -gt 10 ]; then jobs=10; fi; printf '%s' "$$jobs")
MOLECULE_LOG_DIRECTORY ?= /tmp/df12-ansible-molecule-logs/$(MOLECULE_INSTANCE_SUFFIX)
MOLECULE_SCENARIO_RUNNER ?= scripts/molecule_scenario_runner.py
MOLECULE_FINGERPRINT ?= scripts/ci_environment_fingerprint.py
MOLECULE_PROFILE_REPORT ?= scripts/ci_molecule_profile.py
# These scripts use Python 3.12 syntax. Resolve the selected interpreter with
# uv instead of trusting whichever version a runner calls `python3`.
MOLECULE_SCHEDULER_PYTHON ?= $(UV) run --no-project --python $(PYTHON_VERSION)
MOLECULE_MAKE ?= $(MAKE)
MOLECULE_SCENARIO_TARGETS = \
	molecule-scenario-packages-rocky10 \
	molecule-scenario-packages-rocky10-gh-clean \
	molecule-scenario-packages-rocky10-gh-epel-current \
	molecule-scenario-packages-rocky10-gh-migration \
	molecule-scenario-packages-rocky10-gh-local-origin \
	molecule-scenario-packages-rocky10-gh-opt-out \
	molecule-scenario-packages-rocky10-gh-partial-keyring \
	molecule-scenario-system-rocky10 \
	molecule-scenario-system-rocky10-forwarding \
	molecule-scenario-shellcheck-rocky10 \
	molecule-scenario-shellcheck-rocky10-link \
	molecule-scenario-infra-tools-rocky10 \
	molecule-scenario-infra-tools-rocky10-update \
	molecule-scenario-user-rocky10 \
	molecule-scenario-bash-completion-rocky10 \
	molecule-scenario-sccache-user-rocky10 \
	molecule-scenario-agent-tools-rocky10 \
	molecule-scenario-agent-tools-rocky10-codegraph-daemon \
	$(SITE_MOLECULE_SCENARIO_TARGETS) \
	molecule-scenario-uv-tools-rocky10 \
	molecule-scenario-node-packages-rocky10 \
	molecule-scenario-mcp-cli-rocky10 \
	molecule-scenario-paths-rocky10 \
	molecule-scenario-rustup-rocky10 \
	molecule-scenario-rust-crates-rocky10 \
	molecule-scenario-rust-cleanup-rocky10 \
	molecule-scenario-rust-glancer-rocky10 \
	molecule-scenario-lody-diagnostics-rocky10 \
	molecule-scenario-vk-watch-rocky10 \
	molecule-scenario-dafny-rocky10 \
	molecule-scenario-dafny-rocky10-update \
	molecule-scenario-coderabbit-cli-rocky10 \
	molecule-scenario-cursor-cli-rocky10 \
	molecule-scenario-deepseek-tui-rocky10 \
	molecule-scenario-goose-rocky10 \
	molecule-scenario-guildmaster-rocky10 \
	molecule-scenario-admission-rocky10 \
	molecule-scenario-admission-rocky10-manager-refresh
MOLECULE_CLEANUP_TARGETS = $(patsubst molecule-scenario-%,molecule-cleanup-%,$(MOLECULE_SCENARIO_TARGETS))
UV ?= $(shell command -v uv 2>/dev/null || printf '%s/.local/bin/uv' "$$HOME")
# The collection that provisions compile admission, whose package lives in
# leynos/buildlimits: its modules, tests and live-upgrade fixture meet the
# same Python gates as local code.
BUILD_LIMITS_COLLECTION_PY = ansible/ansible_collections/df12/buildlimits/plugins \
	ansible/ansible_collections/df12/buildlimits/tests \
	ansible/ansible_collections/df12/buildlimits/roles/admission/molecule/rocky10/files/graceful_upgrade.py \
	ansible/ansible_collections/df12/buildlimits/roles/admission/molecule/rocky10/files/outcome_retention_fixtures.py \
	ansible/ansible_collections/df12/buildlimits/roles/admission/molecule/rocky10/files/adapter_checks.py
# ``$(sort ...)`` pins byte order so the lint argument list is identical on
# every host: a bare ``$(wildcard ...)`` follows the locale's collation and puts
# ``coderabbit_install_archive.py`` before ``coderabbit_install.py`` under
# en_US.UTF-8.
CODERABBIT_INSTALLER_PY = $(sort $(wildcard ansible/ansible_collections/df12/agent_configs/plugins/modules/coderabbit_cli.py ansible/ansible_collections/df12/agent_configs/plugins/module_utils/coderabbit_install*.py))
# The CI resource sampler and its readings, together with the step-summary
# publication the CI helper scripts share. They are lint, typecheck and test
# subjects like the scheduler, but they belong to the continuous-integration
# measurement rather than to Molecule scheduling, so they carry their own list.
CI_SAMPLER_PY = scripts/ci_resource_sampler.py \
	scripts/ci_resource_samples.py \
	scripts/ci_environment.py \
	scripts/ci_subcommand.py \
	scripts/ci_step_summary.py \
	scripts/tests/test_ci_resource_sampler.py \
	scripts/tests/test_ci_environment.py \
	scripts/tests/test_ci_subcommand.py \
	scripts/tests/test_ci_step_summary.py
# The Molecule task-profile family: the reader for a scenario's retained log,
# and the tests that pin its reading. It is a lint, typecheck and test subject
# like the scheduler, but it exists to measure a run rather than to schedule
# one, so it carries its own list.
MOLECULE_PROFILING_PY = scripts/molecule_profile_parser.py \
	scripts/molecule_profile_limitations.py \
	scripts/molecule_profile_log_lines.py \
	scripts/molecule_profile_records.py \
	scripts/molecule_profile_serialization.py \
	scripts/molecule_profile_summary.py \
	scripts/tests/molecule_profile_cases.py \
	scripts/tests/molecule_profile_parser_strategies.py \
	scripts/tests/molecule_profile_scenario_strategies.py \
	scripts/tests/test_molecule_profile_scenario_properties.py \
	scripts/tests/test_molecule_profile_parser_presentation.py \
	scripts/tests/test_molecule_profile_parser_properties.py \
	scripts/tests/test_molecule_profile_parser_reading.py \
	scripts/tests/test_molecule_profile_parser_recorded.py \
	scripts/tests/test_molecule_profile_summary.py \
	scripts/tests/test_molecule_profile_summary_missing.py \
	scripts/tests/molecule_profile_summary_fixtures.py
# The instrumentation a run publishes: the fingerprint that says whether two
# runs compare, the report that says where their time went, and the command
# that joins the two to the retained logs. It is a lint, typecheck and test
# subject like the sampler, and it carries its own list for the same reason.
CI_MOLECULE_PROFILE_PY = scripts/ci_environment_fingerprint.py \
	scripts/ci_fingerprint_render.py \
	scripts/ci_run_inventory.py \
	scripts/ci_run_records.py \
	scripts/ci_molecule_profile.py \
	scripts/ci_molecule_telemetry.py \
	scripts/molecule_telemetry_records.py \
	scripts/ci_evidence_reads.py \
	scripts/tests/ci_environment_fingerprint_fixtures.py \
	scripts/tests/test_ci_environment_fingerprint.py \
	scripts/tests/test_ci_image_identity_fingerprint.py \
	scripts/tests/test_ci_fingerprint_versions.py \
	scripts/tests/test_ci_collection_versions.py \
	scripts/tests/test_ci_profile_membership.py \
	scripts/tests/test_ci_run_inventory.py \
	scripts/tests/test_ci_run_inventory_properties.py \
	scripts/tests/test_ci_run_records.py \
	scripts/tests/test_ci_molecule_profile.py \
	scripts/tests/test_ci_molecule_telemetry.py \
	scripts/tests/test_ci_evidence_reads.py \
	scripts/tests/test_ci_molecule_profile_reporting.py \
	scripts/tests/ci_molecule_profile_fixtures.py \
	scripts/tests/test_molecule_scenario_telemetry_retention.py
# The Molecule image-pull measurement: the command that drives Podman and the
# scenario discovery behind it. It belongs to the same continuous-integration
# measurement family as the sampler and carries its own list for the same
# reason.
CI_IMAGE_STORE_PY = scripts/ci_image_store.py \
	scripts/ci_image_identity.py \
	scripts/ci_podman_store.py \
	scripts/ci_pull_report.py \
	scripts/ci_scenario_images.py \
	scripts/tests/ci_image_store_fixtures.py \
	scripts/tests/test_ci_image_store.py \
	scripts/tests/test_ci_scenario_images.py
# The Podman mount measurement: the policy that decides whether the connection
# plugin's mount fast path can work on this runner, the runtime record it is
# taken from, the reduction of the operation trace taken beside it, and the
# record of the toolchain the run executed. They belong to the same
# continuous-integration measurement family as the sampler and carry their own
# list for the same reason.
CI_PODMAN_TRACE_PY = scripts/molecule_collection_record.py \
	scripts/molecule_plugin_provenance.py \
	scripts/molecule_toolchain_record.py \
	scripts/podman_mount_detection.py \
	scripts/podman_namespace_state.py \
	scripts/podman_operation_counts.py \
	scripts/podman_operation_report.py \
	scripts/podman_operation_timings.py \
	scripts/podman_operation_trace_summary.py \
	scripts/podman_runtime_context.py \
	scripts/podman_trace_records.py \
	scripts/tests/molecule_collection_fixtures.py \
	scripts/tests/test_molecule_collection_path.py \
	scripts/tests/test_molecule_collection_record.py \
	scripts/tests/test_molecule_plugin_provenance.py \
	scripts/tests/test_molecule_toolchain_record.py \
	scripts/tests/test_podman_mount_detection.py \
	scripts/tests/test_podman_namespace_state.py \
	scripts/tests/test_podman_operation_report.py \
	scripts/tests/test_podman_operation_timings.py \
	scripts/tests/test_podman_operation_trace_lifecycle.py \
	scripts/tests/test_podman_operation_trace_summary.py \
	scripts/tests/test_podman_operation_trace_summary_properties.py \
	scripts/tests/test_podman_runtime_context.py \
	scripts/tests/test_podman_trace_records.py \
	scripts/tests/test_podman_trace_wrapper.py
CODEGRAPH_LAUNCHER = ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-mcp
CODEGRAPH_LAUNCHER_PACKAGE = ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph_mcp
# Both helpers are installed on the host by the storage role and run there as
# `python3 -I` scripts, so nothing imports them statically; they are listed so
# the lint, format and type gates still see them. The guard decides one status
# document; the refresh command runs the probe, asks the guard, and issues the
# user-manager restart, so a query never shares a process with the mutation.
CODEGRAPH_ADMISSION_GUARD_PY = ansible/ansible_collections/df12/workstation/roles/agent_tools/files/admission_guard.py
CODEGRAPH_LODY_MANAGER_REFRESH_PY = \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/files/lody_manager_refresh.py
# The engine liveness check is installed under /usr/local/libexec and run by a
# root systemd timer, so nothing imports it statically either.
CODEGRAPH_LIVENESS = ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-engine-liveness
CODEGRAPH_LIVENESS_PACKAGE = ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph_liveness
# Scenario-owned Python that no installed role ships: the fixture engine and
# its probes under `files/`, and the container-only module under `library/`
# that `verify.yml` resolves through the scenario's own module path.
CODEGRAPH_DAEMON_FIXTURES_PY = \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/library/codegraph_quota_parser_info.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_engine.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_catalogue.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_clients.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_diagnostics.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_down_state.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_history.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_inotify.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_journal.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_liveness.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_liveness_query.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_observation.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_owner.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_ownership.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_processes.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_procfs.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_queries.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_repositories.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_requests.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_scopes.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_support.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_systemd.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_timing.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_watches.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/verify_failure_sequence.py
# The toolchain reporter and the modules behind its two verbs: reading and
# judging a locked project, and describing the environment a command ran in.
# They are lint, typecheck and test subjects like the other scripts, and they
# are deliberately listed here as well as being named by the `molecule-toolchain`
# target so a check cannot silently stop covering them.
MOLECULE_TOOLCHAIN_PY = scripts/molecule_toolchain_report.py \
	scripts/molecule_toolchain_summary.py \
	scripts/molecule_toolchain_project.py \
	scripts/molecule_toolchain_probe.py \
	scripts/molecule_toolchain_observation.py \
	scripts/molecule_toolchain_versions.py \
	scripts/tests/molecule_toolchain_fixtures.py \
	scripts/tests/test_molecule_toolchain_report.py \
	scripts/tests/test_molecule_toolchain_summary.py \
	scripts/tests/test_molecule_toolchain_project.py \
	scripts/tests/test_molecule_toolchain_probe.py \
	scripts/tests/test_molecule_toolchain_observation.py \
	scripts/tests/test_molecule_toolchain_properties.py \
	scripts/tests/test_molecule_toolchain_versions.py
MOLECULE_SCHEDULER_PY = scripts/molecule_scenario_adapters.py \
	scripts/molecule_scenario_logs.py \
	scripts/molecule_scenario_events.py \
	scripts/molecule_scenario_outcomes.py \
	scripts/molecule_scenario_policy.py \
	scripts/molecule_scenario_processes.py \
	scripts/molecule_scenario_protocols.py \
	scripts/molecule_scenario_reporting.py \
	scripts/molecule_scenario_runner.py \
	scripts/molecule_scenario_scheduler.py \
	scripts/molecule_scenario_selector.py \
	scripts/molecule_selection_graph.py \
	scripts/molecule_selection_index.py \
	scripts/molecule_selection_policy.py \
	scripts/molecule_selection_python.py \
	scripts/molecule_selection_walk.py \
	scripts/molecule_scenario_signals.py \
	scripts/molecule_scenario_telemetry.py \
	scripts/molecule_scenario_telemetry_retention.py \
	scripts/tests/conftest.py \
	scripts/tests/molecule_scheduler_child.py \
	scripts/tests/molecule_scheduler_contract.py \
	scripts/tests/molecule_scheduler_contract_admission.py \
	scripts/tests/molecule_scheduler_contract_cleanup.py \
	scripts/tests/molecule_scheduler_contract_context.py \
	scripts/tests/molecule_scheduler_contract_logs.py \
	scripts/tests/molecule_scheduler_contract_scripts.py \
	scripts/tests/molecule_scheduler_contract_statuses.py \
	scripts/tests/molecule_scheduler_contract_telemetry.py \
	scripts/tests/molecule_scheduler_fake_logs.py \
	scripts/tests/molecule_scheduler_fakes.py \
	scripts/tests/molecule_scheduler_output.py \
	scripts/tests/molecule_scheduler_signal_script.py \
	scripts/tests/molecule_scheduler_simulation.py \
	scripts/tests/test_molecule_scenario_policy_properties.py \
	scripts/tests/test_molecule_scenario_processes.py \
	scripts/tests/test_molecule_scenario_reporting.py \
	scripts/tests/test_molecule_scenario_runner.py \
	scripts/tests/test_molecule_scenario_scheduler.py \
	scripts/tests/molecule_selection_repo.py \
	scripts/tests/test_molecule_scenario_selector.py \
	scripts/tests/test_molecule_selection_failures.py \
	scripts/tests/test_molecule_selection_graph.py \
	scripts/tests/test_molecule_selection_index.py \
	scripts/tests/test_molecule_selection_policy.py \
	scripts/tests/test_molecule_selection_properties.py \
	scripts/tests/test_molecule_scenario_scheduler_properties.py \
	scripts/tests/test_molecule_scenario_scheduler_signals.py \
	scripts/tests/test_molecule_scenario_subjects.py \
	scripts/tests/test_molecule_scenario_telemetry.py \
	scripts/tests/test_molecule_scenario_validation.py
# Collection production code and selected property tests share default
# typechecking; collection test roots and Python Molecule fixtures also join
# formatting and lint.
AGENT_CONFIGS_PY = ansible/ansible_collections/df12/agent_configs/plugins/modules \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
	ansible/ansible_collections/df12/agent_configs/plugins/doc_fragments \
	ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_custom_model_properties.py \
	ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_named_json_entry_properties.py
AGENT_CONFIGS_TESTS_PY = ansible/ansible_collections/df12/agent_configs/tests
AGENT_CONFIGS_ROLE_FIXTURES_PY = \
	ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/molecule/rocky10/files/fake-bun.py \
	ansible/ansible_collections/df12/agent_configs/roles/goose/molecule/rocky10/files/fake-goose.py \
	ansible/ansible_collections/df12/agent_configs/roles/molecule_support/files/relaxed_systemd_user_pam.py
# Keep the repository-skill API inventory explicit alongside directory-wide coverage.
AGENT_SKILL_REPOSITORIES_PY = \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/codex_cli_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/claude_code_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/cursor_cli_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/goose_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/factory_droid_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/modules/deepseek_tui_skill_repos.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/file_lock.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_repo_errors.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_repo_sources.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_repo_transport.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_cache_directory.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_repo_cache.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_pack_discovery.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_pack_inventory.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_pack_manifest.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_pack_materialize.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_pack_publish.py \
	ansible/ansible_collections/df12/agent_configs/plugins/module_utils/skill_repository_module.py \
	ansible/ansible_collections/df12/agent_configs/plugins/doc_fragments/skill_repos.py
# These role fixture helpers sit outside the collection directories above.
AGENT_SKILL_GIT_FIXTURES_PY = \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/fixture_git_repositories.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/fixture_git_runner.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/fixture_git_support.py \
	ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/verify_skill_git_fixtures.py
PACKAGING_TOOLS_PY = ansible/ansible_collections/df12/packaging/plugins/modules \
	ansible/ansible_collections/df12/packaging/plugins/module_utils
PACKAGING_TOOLS_TESTS_PY = ansible/ansible_collections/df12/packaging/tests
# The journald flush recovery script, which the system role installs, and the
# fixture its Molecule scenario uses to put a real journald in the memory-only
# state. Role files rather than an installed package, so enrolled here.
SYSTEM_JOURNALD_FLUSH_PY = ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_recovery.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_actions.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_apply.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_host.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_messages.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_policy.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_runtime.py \
	ansible/ansible_collections/df12/workstation/roles/system/files/journald_flush_store.py \
	ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/files/journald_fixture.py
# The Lody diagnostic commands and every private module they ship with. The
# commands are role files rather than an installed package, so they are
# enrolled here to reach formatting, lint, typecheck and Skylos; each module
# is imported by bare name from the installed directory beside its launcher.
LODY_DIAGNOSTICS_PY = ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody-session-report \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody-session-tree \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_classify.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_cli.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_evidence.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_history.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_index.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_inventory.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_lody.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_logs.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_merge.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_render.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_transcript.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_report_turns.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_cli.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_labels.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_lody.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_procs.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_session.py \
	ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody_session_tree_transcript.py
# The public-boundary guard, its helpers and its tests. The repository-level
# tests in tests/ are covered by the `tests` root. Each file is named so that a
# module added to the guard cannot silently miss formatting, lint or typecheck.
PUBLIC_BOUNDARY_PY = scripts/public_boundary.py \
	scripts/public_boundary_globs.py \
	scripts/public_boundary_lists.py \
	scripts/public_boundary_report.py \
	scripts/public_boundary_rules.py \
	scripts/tests/public_boundary_fixtures.py \
	scripts/tests/public_boundary_trees.py \
	scripts/tests/test_public_boundary_cli.py \
	scripts/tests/test_public_boundary_properties.py \
	scripts/tests/test_public_boundary_rules.py
RUST_GLANCER_PY = ansible/ansible_collections/df12/workstation/roles/rust_glancer/files/rust_lsp_plugins.py \
	ansible/ansible_collections/df12/workstation/roles/rust_glancer/files/rust_lsp_declarations.py
PYTHON_PATHS = $(BUILD_LIMITS_COLLECTION_PY) tests $(AGENT_CONFIGS_PY) $(AGENT_CONFIGS_TESTS_PY) $(AGENT_CONFIGS_ROLE_FIXTURES_PY) $(PACKAGING_TOOLS_PY) $(PACKAGING_TOOLS_TESTS_PY) $(CODERABBIT_INSTALLER_PY) $(MOLECULE_SCHEDULER_PY) $(MOLECULE_PROFILING_PY) $(CI_SAMPLER_PY) $(CI_IMAGE_STORE_PY) $(CI_MOLECULE_PROFILE_PY) $(CI_PODMAN_TRACE_PY) $(AGENT_SKILL_GIT_FIXTURES_PY) $(CODEGRAPH_LAUNCHER) $(CODEGRAPH_LAUNCHER_PACKAGE) $(CODEGRAPH_ADMISSION_GUARD_PY) $(CODEGRAPH_LODY_MANAGER_REFRESH_PY) $(CODEGRAPH_LIVENESS) $(CODEGRAPH_LIVENESS_PACKAGE) $(CODEGRAPH_DAEMON_FIXTURES_PY) $(MOLECULE_TOOLCHAIN_PY) $(LODY_DIAGNOSTICS_PY) $(SYSTEM_JOURNALD_FLUSH_PY) $(PUBLIC_BOUNDARY_PY) $(RUST_GLANCER_PY) $(SITE_PYTHON_PATHS)
PYLINT_TARGETS ?= $(PYTHON_PATHS)
# ``docs/*.md`` stops at the directory boundary, so pair it with a one-level
# wildcard to reach ``docs/execplans/*.md`` and other nested records.
WORKSTATION_ROLES_DIR = ansible/ansible_collections/df12/workstation/roles
MARKDOWN_PATHS = AGENTS.md .rules/*.md $(sort $(wildcard docs/*.md) $(wildcard docs/*/*.md)) $(SITE_MARKDOWN_PATHS) $(sort $(wildcard $(WORKSTATION_ROLES_DIR)/*/README.md))
ANSIBLE_COLLECTIONS_ROOT = $(CURDIR)/ansible/ansible_collections
MOLECULE_COLLECTIONS_INSTALL_ROOT = $(CURDIR)/.molecule-collections
TOOLS = makeutil ty $(MDLINT) uv
# The uv store and tool directory are repository-root paths, even though
# several recipes reach them from another directory. `MOLECULE_PODMAN_RUN`
# folds $(UV_ENV) into a runner each scenario recipe pairs with
# `cd` into a role directory, so a relative `.uv-cache` would place a store
# beside every role, one per scenario `test-podman` runs. Each of those is a
# distinct absolute path to uv, so it re-downloads into each and the CI cache
# owner, which collects the repository-root `.uv-cache`, sees nothing.
# `typecheck` reaches the packages the same way, through `uv run --directory`,
# which resolves a relative store against the target directory too.
UV_ENV = PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 UV_CACHE_DIR=$(CURDIR)/.uv-cache UV_TOOL_DIR=$(CURDIR)/.uv-tools
# The repository root holds tool configuration, not a Python project. Keep
# root-level tool runs from asking uv to discover a project there.
UV_RUN_NO_PROJECT = $(UV) run --no-project
# Auto-detect OCI container runtime; prefer Podman, fall back to Docker.
# Override at the command line: MOLECULE_DRIVER=docker make test-podman
_PODMAN_BIN := $(shell command -v podman 2>/dev/null)
_DOCKER_BIN := $(shell command -v docker 2>/dev/null)
MOLECULE_DRIVER ?= $(if $(_PODMAN_BIN),podman,$(if $(_DOCKER_BIN),docker,podman))
# The locked toolchain projects. Two, not one, because two mutually exclusive
# ansible-core versions are in play: the scenarios run the version CI declares
# and the behavioural suites observe a container through the 2.18.6 controller
# their harness contract pins. One Python environment cannot hold both.
MOLECULE_TOOLCHAIN_PROJECT ?= tools/molecule
MOLECULE_BDD_PROJECT ?= tools/molecule-bdd
# Driver selection reaches the toolchain as the project's driver extra. The
# extras are declared mutually exclusive in the manifest, so a scenario cannot
# be launched with a plugin the resolution did not install. Only these two
# drivers have an extra; anything else is refused below rather than resolved
# into a run that would fail somewhere less legible.
MOLECULE_DRIVER_CHOICES = podman docker
MOLECULE_TOOLCHAIN_EXTRA ?= $(MOLECULE_DRIVER)
# The two guards below are `$(if ...$(error ...))` inside an immediate
# assignment rather than a bare top-level `$(error ...)`, and that is not
# cosmetic: `makeutil parse` fails to parse a top-level `$(error)`, and the
# Makefile contract tests read their model from it. An immediate assignment
# still runs during parsing, so a bad value stops `make` before any recipe —
# including under `--dry-run`, which is how a guard that only fires inside a
# recipe would slip past a `make -n` check.
MOLECULE_TOOLCHAIN_GUARD := $(if \
  $(filter $(MOLECULE_TOOLCHAIN_EXTRA),$(MOLECULE_DRIVER_CHOICES)),,$(error \
  MOLECULE_TOOLCHAIN_EXTRA='$(MOLECULE_TOOLCHAIN_EXTRA)' is not a driver extra; \
  expected one of $(MOLECULE_DRIVER_CHOICES). Leave it unset to follow MOLECULE_DRIVER))$(if \
  $(filter $(MOLECULE_TOOLCHAIN_EXTRA),$(MOLECULE_DRIVER)),,$(error \
  MOLECULE_TOOLCHAIN_EXTRA='$(MOLECULE_TOOLCHAIN_EXTRA)' disagrees with \
  MOLECULE_DRIVER='$(MOLECULE_DRIVER)': the extra selects the plugin the locked \
  environment installs and the driver selects what the scenario invokes, so a \
  mismatch would install one driver and run another))
# `MOLECULE_PLUGINS_EXTRA` named an unpinned requirement string rather than a
# resolution. Refuse a stale override instead of letting it pass unread. An
# absent variable expands to nothing and an empty one is the same statement
# made twice, so a single reading covers both without `$(origin)`.
MOLECULE_RETIRED_GUARD := $(if $(MOLECULE_PLUGINS_EXTRA),$(error \
  MOLECULE_PLUGINS_EXTRA='$(MOLECULE_PLUGINS_EXTRA)' is retired: the locked \
  toolchain declares each driver as a mutually exclusive extra selected by \
  MOLECULE_DRIVER. Remove this override))
# Where the toolchain reporter appends its JSON lines and where it renders
# them as Markdown for a run's job summary. CI points both at the run's log
# directory, which is the directory its artifact upload keeps.
#
# The defaults are scratch paths under the same run-scoped log directory the
# Molecule runner uses, so the explicit `make molecule-toolchain` publishes the
# fingerprint it computes instead of discarding it. A fingerprint that no
# invocation prints is not evidence, and the target is what a contributor
# reaches for when asking which versions they have. The directory is
# `/tmp` scratch rather than the tree, so a local run leaves nothing behind and
# nothing new needs ignoring.
#
# A dependant does inherit these, and that is the intended reading rather than
# an oversight: `test-podman` reaches this target through `molecule-dependencies`
# and rewrites the same run-scoped journal, which is what makes one run's
# evidence a single file. `make test` does not reach the target at all, so the
# suites stay quiet. CI's own override is read at the caller's precedence and
# replaces both paths, so nothing a gate writes can land outside the directory
# the artifact upload keeps.
MOLECULE_TOOLCHAIN_REPORT ?= $(MOLECULE_LOG_DIRECTORY)/toolchain.jsonl
MOLECULE_TOOLCHAIN_SUMMARY ?= $(MOLECULE_LOG_DIRECTORY)/toolchain-summary.md
MOLECULE_COLLECTION_REQUIREMENTS ?= ansible/requirements.yml
# Rocky 10 managed hosts use Python 3.12, so gates default to that interpreter.
# Override with e.g. PYTHON_VERSION=3.11 make test when testing against an older interpreter.
PYTHON_VERSION ?= 3.12
# Keep the fingerprint's scenario parser on the same pin as the image-pull
# measurement in the Molecule lane.
PYYAML_VERSION ?= 6.0.3
PYTEST_XDIST_WORKERS ?= 1
PYLINT_PYTHON ?= pypy@3.12
PYLINT_VERSION ?= 4.0.9
PYLINT = $(UV_ENV) $(UV) tool run --managed-python --python $(PYLINT_PYTHON) --from 'pylint==$(PYLINT_VERSION)' pylint
DF12_PYTHON ?= 3.14
# The commit that stops `--jobs` repeating each message once per worker (no
# release tag carries it yet), pinned immutably.
DF12_PYTHON_LINTS_REF ?= 390ab091270cc3f70ac013deee8ed16f5180d802
DF12_PYTHON_LINTS = git+https://github.com/leynos/df12-python-lints.git@$(DF12_PYTHON_LINTS_REF)
DF12_PYLINT = $(UV_ENV) UV_PYTHON_PREFERENCE=only-managed $(UV_RUN_NO_PROJECT) --isolated --python $(DF12_PYTHON) --with '$(DF12_PYTHON_LINTS)' pylint
AMBRLEAKS = $(UV_ENV) UV_PYTHON_PREFERENCE=only-managed $(UV_RUN_NO_PROJECT) --isolated --python $(DF12_PYTHON) --with '$(DF12_PYTHON_LINTS)' ambrleaks
INTERROGATE_VERSION ?= 1.7.0
INTERROGATE = $(UV_ENV) $(UV) tool run --from 'interrogate==$(INTERROGATE_VERSION)' interrogate
# Interrogate reads its threshold and scope policy from [tool.interrogate].
# Resolve the file from the Makefile's own directory, as DF12_REPOSITORY
# does, so the policy holds when make is invoked from another directory.
INTERROGATE_CONFIG_FILE = $(abspath $(dir $(MAKEFILE_PATH))pyproject.toml)
# Docstring coverage spans every tracked Python tree, not only the files
# PYTHON_PATHS lints one by one: the deployable packages and Ansible modules,
# their tests, the repository scripts that CI runs, and the Molecule fixtures
# under the role directories. Name directory roots rather than files so a new module
# is covered on arrival; tests/test_interrogate_config_contract.py fails if a
# tracked Python file falls outside them. Interrogate counts a file once per
# path that reaches it, so keep the roots disjoint.
INTERROGATE_PATHS = tests scripts ansible $(SITE_INTERROGATE_PATHS)
# The dead-code gate is the installed df12-skylos command; its `skylos` extra
# carries the one Skylos pin, and the command runs the native scan under a fixed
# hash seed (Skylos names modules by iterating a set of source-root names, so
# the verdict would otherwise follow the seed). It scans the Makefile's own
# directory, so the scan, the allow helper and their lock agree when make is
# invoked from another working directory. Skylos parses source with its own
# runtime AST, so the tool environment runs Python 3.14.
DF12_GATES_SHA ?= 53468d808fb322146f084bc282a83d934c62ebc5
DF12_GATES = git+https://github.com/leynos/df12-python-lints.git@$(DF12_GATES_SHA)
DF12_REPOSITORY = $(patsubst %/,%,$(dir $(abspath $(MAKEFILE_PATH))))
SKYLOS = $(UV_ENV) $(UV) tool run --python 3.14 --from \
	'df12-python-lints[skylos] @ $(DF12_GATES)' df12-skylos
# Pin Ruff so the formatting and lint gates are reproducible regardless of any
# system-wide Ruff. Override RUFF_VERSION (e.g. from the lint-test workflow) to
# bump it; it is run through uv rather than a PATH binary.
RUFF_VERSION ?= 0.16.4
RUFF = $(UV_ENV) $(UV) tool run --from ruff==$(RUFF_VERSION) ruff
# Pin ty for the same reproducibility reasons; the lint-test workflow exports
# TY_VERSION so CI and local runs share a single pin per tool.
TY_VERSION ?= 0.0.74
# The duplication gate is the installed df12-duplication command. It downloads
# the nose release named by [tool.nose] version and verifies it against the
# digest table shipped in the package, so no nose pin lives here. The detector
# binary lives in .tools/nose next to the Makefile; set NOSE_BIN to run another.
NOSE_BIN ?= $(DF12_REPOSITORY)/.tools/nose/nose
DUPLICATION = $(UV_ENV) NOSE_BIN='$(NOSE_BIN)' $(UV) tool run \
	--from 'df12-python-lints[duplication] @ $(DF12_GATES)' df12-duplication
TYPOS_CONFIG_BUILDER_VERSION ?= v0.1.3
TYPOS_CONFIG_BUILDER = $(UV) tool run --python 3.14 --from \
	"git+https://github.com/leynos/typos-config-builder.git@$(TYPOS_CONFIG_BUILDER_VERSION)" \
	typos-config-builder

.PHONY: help lint ansible-lint fmt fmt-python fmt-markdown yamllint actionlint \
        check-fmt lint-uv markdownlint spelling interrogate molecule \
        molecule-toolchain molecule-dependencies nixie test \
        test-podman test-molecule-profiling test-admission-transitions test-rust-glancer-qualification \
        molecule-fingerprint \
        molecule-profile typecheck skylos skylos-allow duplication public-boundary \
        duplication-allow docs-snapshots \
        $(MOLECULE_SCENARIO_TARGETS) $(MOLECULE_CLEANUP_TARGETS) $(TOOLS)
# Declared globally, without prerequisites, so the directive covers every goal
# in the invocation. A caller's `make -j` must not run independent top-level
# gates such as `test-podman` and `test` alongside one another: the scheduler's
# worker bound describes this repository's scenario inventory and cannot account
# for work the caller adds beside it. Child processes the scheduler launches are
# unaffected.
.NOTPARALLEL:

# The toolchain prefix every Molecule and Galaxy invocation is launched
# through. `--locked` is the substance: it makes uv refuse a manifest that has
# drifted from the committed lock rather than resolving a new environment
# behind the run. `--project` is absolute because scenario recipes change
# directory into the role under test before launching Molecule, and a relative
# project would then name a different tree or none at all.
#
# `--extra` selects the driver plugin the resolution was built with; the
# manifest declares the driver extras mutually exclusive, so this is a choice
# rather than an addition. `UV_ENV` keeps the download store and the tool
# directory at the repository root, which is what the CI cache owner keys on
# and what issue #280 repaired.
#
# The managed-python preference is *not* set here as a shell prefix. A
# `VAR=value` prefix is inherited by everything the command launches, and these
# runners launch the test suites, whose children shell out to uv themselves: a
# leaked `UV_PYTHON_PREFERENCE` makes uv refuse `--managed-python`, which the
# Pylint tier passes. Both projects declare the preference in their manifest
# instead, where it applies to resolving that project and to nothing else.
MOLECULE_TOOLCHAIN_RUN = $(UV_ENV) $(UV) run --locked \
        --project $(abspath $(MOLECULE_TOOLCHAIN_PROJECT)) \
        --python $(PYTHON_VERSION) --extra $(MOLECULE_TOOLCHAIN_EXTRA)

# The scenario runner and the Galaxy client draw from that one resolution.
# `make test-podman` overrides MOLECULE and ANSIBLE_GALAXY with these so a
# contributor needs no system-wide Molecule install before exercising the
# container-backed scenarios, and so the versions that run are the versions
# the lock names.
MOLECULE_PODMAN_RUN = $(MOLECULE_TOOLCHAIN_RUN) molecule
ANSIBLE_GALAXY_PODMAN_RUN = $(MOLECULE_TOOLCHAIN_RUN) ansible-galaxy

# Runner for the behavioural suites that observe a live Molecule instance, and
# for `make test` and `make typecheck`, which must see the same controller as
# the scenarios they exercise. `PYTHONPATH=ansible` lets tests/conftest.py
# import the repository's own collections, which no lock can supply.
MOLECULE_BDD_RUN = PYTHONPATH=ansible $(UV_ENV) $(UV) run --locked \
        --project $(abspath $(MOLECULE_BDD_PROJECT)) --python $(PYTHON_VERSION)
MOLECULE_BDD_PYTEST = $(MOLECULE_BDD_RUN) pytest

# The admission transition suite runs real Ansible roles and is deliberately
# outside `make test`; tests/conftest.py excludes it from directory collection.
# pytest imports a `-p` plugin before collection puts tests/ on sys.path, so
# this runner names both paths explicitly.
ADMISSION_TRANSITION_PYTEST = PYTHONPATH=tests:ansible $(UV_ENV) $(UV) run \
	--locked --project $(abspath $(MOLECULE_BDD_PROJECT)) \
	--python $(PYTHON_VERSION) pytest

# Materializing the two resolutions, as one overridable recipe body. Two
# `uv sync --locked` runs rather than one because they are separate
# resolutions; `--locked` is what stops a routine invocation from quietly
# rewriting a lock, so it is never omitted here. A caller that drives
# `make molecule` without a resolved environment — a test substituting its own
# Molecule command — overrides this to `true`, the way it already overrides
# ANSIBLE_GALAXY.
define MOLECULE_TOOLCHAIN_SETUP
$(UV_ENV) $(UV) sync --locked \
  --project $(abspath $(MOLECULE_TOOLCHAIN_PROJECT)) --python $(PYTHON_VERSION) \
  --extra $(MOLECULE_TOOLCHAIN_EXTRA)
$(UV_ENV) $(UV) sync --locked \
  --project $(abspath $(MOLECULE_BDD_PROJECT)) --python $(PYTHON_VERSION)
endef

ANSIBLE_COLLECTIONS_PATH ?= ./ansible/ansible_collections
ANSIBLE_CONFIG ?= ./ansible/ansible.cfg
ANSIBLE_LIBRARY ?= ./ansible/ansible_collections/df12/packaging/plugins/modules:./ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_MODULE_UTILS ?= ./ansible/ansible_collections/df12/agent_configs/plugins/module_utils
ANSIBLE_LINT_CONFIG ?= .ansible-lint-public.yml
ANSIBLE_LINT_PLAYBOOK ?= examples/site.yml
ANSIBLE_LINT_INVENTORY ?= examples/inventory.ini.example

define ensure_tool
	@command -v $(1) >/dev/null 2>&1 || { \
	  printf "Error: '%s' is required, but not installed\n" "$(1)" >&2; \
	  exit 1; \
	}
endef

define ensure_uv
	@{ resolved="$$(command -v "$(UV)" 2>/dev/null)"; \
	  if [ -n "$$resolved" ] && [ -x "$$resolved" ]; then exit 0; fi; \
	  printf "Error: resolved uv executable '%s' was not found or is not executable\n" "$(UV)" >&2; \
	  exit 1; \
	}
endef

ifneq ($(strip $(TOOLS)),)
$(TOOLS): ## Verify required CLI tools
	$(call ensure_tool,$@)
endif

fmt: fmt-python fmt-markdown ## Format Python and Markdown sources

fmt-python: uv ## Format Python sources with the pinned Ruff
	$(RUFF) format $(PYTHON_PATHS)
	$(RUFF) check --select I --fix $(PYTHON_PATHS)

fmt-markdown: ## Format Markdown sources
	$(MDTABLEFIX) --in-place $(MDTABLEFIX_SELECT) $(MDTABLEFIX_RULES)
	@unset FORCE_COLOR; $(MDLINT) --fix "**/*.md"

check-fmt: uv ## Verify Python and Markdown formatting and import order
	$(RUFF) format --check $(PYTHON_PATHS)
	$(RUFF) check --select I --diff $(PYTHON_PATHS)
	$(MDTABLEFIX) --check $(MDTABLEFIX_SELECT) $(MDTABLEFIX_RULES)

lint-uv: ## Verify resolved uv executable for lint
	$(call ensure_uv)

lint: uv yamllint actionlint lint-uv skylos duplication ## Run Python linters
	$(RUFF) check $(PYTHON_PATHS)
	$(PYLINT) -j 0 --rcfile=pylintrc.toml $(PYLINT_TARGETS)
	$(DF12_PYLINT) -j 0 --rcfile=pylintrc-df12.toml $(PYLINT_TARGETS)
	$(AMBRLEAKS) .
	+$(MAKE) public-boundary
	+$(MAKE) interrogate
	+$(MAKE) spelling

# Block mode fails `make lint` on any finding in a public-bound path. The totality
# check (every tracked path on exactly one list) fails in every mode. Override on the
# command line to inspect without failing: `make public-boundary PUBLIC_BOUNDARY_MODE=report`.
PUBLIC_BOUNDARY_MODE ?= block
PUBLIC_BOUNDARY ?= python3 scripts/public_boundary.py
public-boundary: ## Scan public-bound paths for private identifiers
	$(PUBLIC_BOUNDARY) --mode $(PUBLIC_BOUNDARY_MODE)

skylos: ## Detect dead production code
	$(SKYLOS) check --repository $(DF12_REPOSITORY)

duplication: ## Run the blocking code-duplication gate
	$(DUPLICATION) install --repository $(DF12_REPOSITORY)
	$(DUPLICATION) check --repository $(DF12_REPOSITORY)

# Accept FIRST/SECOND/REASON only from the make command line. An ambient
# variable of the same name must not satisfy the target: the exception's
# contents are review evidence, so it has to come from the invocation a
# reviewer can see, not from whatever the shell happens to export.
cli_value = $(if $(filter command line,$(origin $(1))),$(value $(1)))

duplication-allow: export DUPLICATION_FIRST = $(call cli_value,FIRST)
duplication-allow: export DUPLICATION_SECOND = $(call cli_value,SECOND)
duplication-allow: export DUPLICATION_REASON = $(call cli_value,REASON)
duplication-allow: ## Record one reasoned duplication exception
	@case "$${DUPLICATION_FIRST}" in *[![:space:]]*) ;; *) printf 'Error: FIRST is required (path[::name])\n' >&2; exit 2;; esac
	@case "$${DUPLICATION_REASON}" in *[![:space:]]*) ;; *) printf 'Error: REASON is required for a duplication exception\n' >&2; exit 2;; esac
	@case "$${DUPLICATION_SECOND}" in *[![:print:][:space:]]*) printf 'Error: SECOND members must be printable text\n' >&2; exit 2;; esac
	@$(DUPLICATION) install --repository $(DF12_REPOSITORY)
	@set -f; set --; for key in $${DUPLICATION_SECOND}; do set -- "$$@" --second "$$key"; done; \
		$(DUPLICATION) allow --repository $(DF12_REPOSITORY) --first "$${DUPLICATION_FIRST}" "$$@" \
			--reason "$${DUPLICATION_REASON}"

skylos-allow: export SKYLOS_SYMBOL = $(value SYMBOL)
skylos-allow: export SKYLOS_REASON = $(value REASON)
skylos-allow: ## Document one verified Skylos exception (SYMBOL=name REASON=text)
	$(SKYLOS) allow --repository $(DF12_REPOSITORY) --symbol="$${SKYLOS_SYMBOL}" --reason="$${SKYLOS_REASON}"

# Lint the Molecule scenario playbooks under the role roots in $(2), with the
# profile in $(1). Each scenario is linted with MOLECULE_PROJECT_DIRECTORY at its
# role so the converge play's `role: "{{ lookup('env', 'MOLECULE_PROJECT_DIRECTORY') }}"`
# resolves. The public target and the site target share this loop, so neither
# can drift from the other's definition of "a scenario playbook".
define ansible_lint_scenarios
for role_dir in $$(find $(2) -type d -name molecule | sed 's#/molecule##' | sort); do \
	    mole_files=$$(find "$$role_dir/molecule" -type f \( -name converge.yml -o -name prepare.yml -o -name verify.yml \) | sort); \
	    [ -n "$$mole_files" ] || continue; \
	    MOLECULE_PROJECT_DIRECTORY="$$PWD/$$role_dir" \
	      ansible-lint --config $(1) $$mole_files; \
	  done
endef

ansible-lint: ## Lint the example playbook and the Molecule scenarios
	@set -eu; \
	  export ANSIBLE_CONFIG="$(ANSIBLE_CONFIG)"; \
	  export ANSIBLE_INVENTORY=$(ANSIBLE_LINT_INVENTORY); \
	  export ANSIBLE_COLLECTIONS_PATH=$(ANSIBLE_COLLECTIONS_PATH):~/.ansible/collections:/usr/share/ansible/collections; \
	  export ANSIBLE_LIBRARY=$(ANSIBLE_LIBRARY); \
	  export ANSIBLE_MODULE_UTILS=$(ANSIBLE_MODULE_UTILS); \
	  ansible-lint --config $(ANSIBLE_LINT_CONFIG) $(ANSIBLE_LINT_PLAYBOOK); \
	  $(call ansible_lint_scenarios,$(ANSIBLE_LINT_CONFIG),$(WORKSTATION_ROLES_DIR))

typecheck: uv $(SITE_TYPECHECK_PREREQUISITES) ## Run Python typechecking
	$(MOLECULE_BDD_RUN) --with ty==$(TY_VERSION) ty check --extra-search-path scripts tests $(AGENT_CONFIGS_PY) $(PACKAGING_TOOLS_PY) $(BUILD_LIMITS_COLLECTION_PY) $(CODERABBIT_INSTALLER_PY) $(MOLECULE_SCHEDULER_PY) $(MOLECULE_PROFILING_PY) $(CI_SAMPLER_PY) $(CI_IMAGE_STORE_PY) $(CI_MOLECULE_PROFILE_PY) $(CI_PODMAN_TRACE_PY) $(AGENT_SKILL_REPOSITORIES_PY) $(AGENT_SKILL_GIT_FIXTURES_PY) $(MOLECULE_TOOLCHAIN_PY) $(CODEGRAPH_LAUNCHER) $(CODEGRAPH_LAUNCHER_PACKAGE) $(CODEGRAPH_ADMISSION_GUARD_PY) $(CODEGRAPH_LODY_MANAGER_REFRESH_PY) $(LODY_DIAGNOSTICS_PY) $(SYSTEM_JOURNALD_FLUSH_PY) $(PUBLIC_BOUNDARY_PY) $(RUST_GLANCER_PY) $(CODEGRAPH_DAEMON_FIXTURES_PY) $(SITE_TYPECHECK_PATHS)

markdownlint: $(MDLINT) ## Lint Markdown files
	$(MDLINT) $(MARKDOWN_PATHS)
	+$(MAKE) spelling

# Interrogate rounds coverage to as many decimal places as `fail-under` carries
# before comparing, so at 100 one undocumented definition among thousands still
# reads 100% and passes. [tool.interrogate] sets `verbose = 2` so the report
# lists every uncovered definition as a MISSED row; fail on any such row as
# well as on Interrogate's own threshold result.
interrogate: ## Enforce complete docstring coverage
	@report="$$($(INTERROGATE) --config $(INTERROGATE_CONFIG_FILE) $(INTERROGATE_PATHS))"; \
	  status=$$?; \
	  printf '%s\n' "$$report"; \
	  test "$$status" -eq 0 || exit "$$status"; \
	  if printf '%s\n' "$$report" | grep -q '| *MISSED |'; then \
	    printf '%s\n' 'interrogate: undocumented definitions remain; see the MISSED rows above' >&2; \
	    exit 1; \
	  fi

spelling: ## Enforce en-GB-oxendict spelling
	$(UV_ENV) $(TYPOS_CONFIG_BUILDER) gate --repository .

# The cheapest target that can say "the runs about to happen are the runs this
# lock describes". It is deliberately first in the chain: its two commands
# refuse a drifted lock before uv resolves anything new, which is what makes
# the freshness failure legible instead of a resolution error from inside a
# scenario. The reporter then records the versions a reader would otherwise
# have to infer, including the fingerprint that identifies the resolution
# independently of the lock file's bytes.
#
# Both resolutions are probed, not just the scenario one. `make test` and the
# BDD executor run through the second, and a version report that described only
# the first would leave the suites that observe a live scenario unexplained —
# which is exactly the confusion between "the gate's toolchain" and "the test
# toolchain" this target exists to remove.
molecule-toolchain: uv lint-uv ## Materialize and fingerprint the locked toolchain
	@MOLECULE_TOOLCHAIN_REPORT="$(MOLECULE_TOOLCHAIN_REPORT)" \
	  python3 scripts/molecule_toolchain_report.py verify \
	    --project $(MOLECULE_TOOLCHAIN_PROJECT) \
	    --project $(MOLECULE_BDD_PROJECT)
	$(MOLECULE_TOOLCHAIN_SETUP)
	@MOLECULE_TOOLCHAIN_REPORT="$(MOLECULE_TOOLCHAIN_REPORT)" \
	  $(MOLECULE_TOOLCHAIN_RUN) python3 scripts/molecule_toolchain_report.py \
	    probe --label molecule --project $(abspath $(MOLECULE_TOOLCHAIN_PROJECT)) \
	    --extra $(MOLECULE_TOOLCHAIN_EXTRA) \
	    --execute molecule --execute ansible-galaxy --execute ansible-playbook \
	    --execute $(MOLECULE_DRIVER) -- molecule --version
	@MOLECULE_TOOLCHAIN_REPORT="$(MOLECULE_TOOLCHAIN_REPORT)" \
	  $(MOLECULE_BDD_RUN) python3 scripts/molecule_toolchain_report.py \
	    probe --label bdd --project $(abspath $(MOLECULE_BDD_PROJECT)) \
	    --extra none \
	    --execute pytest --execute ansible-playbook --execute ansible-galaxy \
	    -- ansible-playbook --version
	@MOLECULE_TOOLCHAIN_REPORT="$(MOLECULE_TOOLCHAIN_REPORT)" \
	  MOLECULE_TOOLCHAIN_SUMMARY="$(MOLECULE_TOOLCHAIN_SUMMARY)" \
	  python3 scripts/molecule_toolchain_report.py summary

molecule-dependencies: molecule-toolchain
	$(ANSIBLE_GALAXY) collection install -r $(MOLECULE_COLLECTION_REQUIREMENTS) -p "$$HOME/.ansible/collections"

.PHONY: test-bdd-compatibility
test-bdd-compatibility: lint-uv ## Check the shared pytest-bdd runner without containers
	$(MOLECULE_BDD_PYTEST) -v tests/fixtures/bdd_compatibility/steps.py

molecule: test-bdd-compatibility molecule-dependencies ## Run Ansible role Molecule tests
	$(info [molecule] MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX))
	$(info [molecule] MOLECULE_DRIVER=$(MOLECULE_DRIVER))
	$(info [molecule] MOLECULE_JOBS=$(MOLECULE_JOBS))
	$(info [molecule] MOLECULE_LOG_DIRECTORY=$(MOLECULE_LOG_DIRECTORY))
	$(MOLECULE_SCHEDULER_PYTHON) $(MOLECULE_SCENARIO_RUNNER) \
	  --jobs $(MOLECULE_JOBS) \
	  --run-suffix "$(MOLECULE_INSTANCE_SUFFIX)" \
	  --log-directory "$(MOLECULE_LOG_DIRECTORY)" \
	  --make "$(MOLECULE_MAKE)" \
	  $(MOLECULE_SCENARIO_TARGETS)

molecule-scenario-packages-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-clean:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-clean -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-epel-current:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-epel-current -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-migration:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-migration -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-local-origin:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-local-origin -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-opt-out:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-opt-out -d $(MOLECULE_DRIVER)

molecule-scenario-packages-rocky10-gh-partial-keyring:
	cd ansible/ansible_collections/df12/workstation/roles/packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-gh-partial-keyring -d $(MOLECULE_DRIVER)

molecule-scenario-system-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/system && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-system-rocky10-forwarding:
	cd ansible/ansible_collections/df12/workstation/roles/system && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-forwarding -d $(MOLECULE_DRIVER)

molecule-scenario-shellcheck-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/shellcheck && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-shellcheck-rocky10-link:
	cd ansible/ansible_collections/df12/workstation/roles/shellcheck && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-link -d $(MOLECULE_DRIVER)

molecule-scenario-infra-tools-rocky10:
	@# Molecule is the deployment fixture only: it provisions the Rocky 10
	@# instance and is kept alive with --destroy=never so the retained
	@# preparation experiment can force preparation on the converged one. The
	@# trap owns cleanup for direct and successful runs; the scheduler owns
	@# abnormal cleanup so cancellation cannot race two destroy commands. A
	@# failed destroy must neither mask a failed test nor pass a successful
	@# one, so the primary status is preserved and a success-path destroy
	@# failure is returned.
	@set -eu; \
	  role_dir="$(CURDIR)/ansible/ansible_collections/df12/workstation/roles/infra_tools"; \
	  instance_prefix=infra-tools-rocky10; \
	  molecule_env="MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) CONTAINER_DRIVER=$(MOLECULE_DRIVER)"; \
	  cleanup_done=0; \
	  destroy_instance() { \
	    cd "$$role_dir" && env $$molecule_env \
	      $(MOLECULE) destroy -s rocky10 -d $(MOLECULE_DRIVER); \
	  }; \
	  cleanup() { \
	    cleanup_status=$$?; \
	    trap - EXIT INT TERM; \
	    if [ "$$cleanup_done" -eq 0 ] && \
	       { [ "$$cleanup_status" -eq 0 ] || [ "$${MOLECULE_SCHEDULER_OWNS_CLEANUP:-0}" != 1 ]; }; then \
	      cleanup_done=1; \
	      destroy_status=0; \
	      destroy_instance || destroy_status=$$?; \
	      if [ "$$cleanup_status" -eq 0 ] && [ "$$destroy_status" -ne 0 ]; then \
	        printf 'error: failed to destroy the rocky10 instance (status %s)\n' \
	          "$$destroy_status" >&2; \
	        cleanup_status=$$destroy_status; \
	      fi; \
	    fi; \
	    exit "$$cleanup_status"; \
	  }; \
	  cancel() { \
	    cancellation_status=$$1; \
	    trap - INT TERM; \
	    exit "$$cancellation_status"; \
	  }; \
	  trap cleanup EXIT; \
	  trap 'cancel 130' INT; \
	  trap 'cancel 143' TERM; \
	  destroy_instance; \
	  cd "$$role_dir" && env $$molecule_env \
	    $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER) --destroy=never; \
	  cd "$(CURDIR)" && \
	    INFRA_TOOLS_MOLECULE_SCENARIO=rocky10 \
	    INFRA_TOOLS_MOLECULE_INSTANCE="$$instance_prefix-$(MOLECULE_INSTANCE_SUFFIX)" \
	    INFRA_TOOLS_MOLECULE_COMMAND='$(MOLECULE)' \
	    INFRA_TOOLS_ROLE_DIRECTORY="$$role_dir" \
	    MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	    CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	    $(MOLECULE_BDD_PYTEST) -v tests/test_infra_tools_retained_prepare_behaviour.py

molecule-scenario-infra-tools-rocky10-update:
	@# Same retained-instance contract as the rocky10 target, against the
	@# update scenario's own instance name and deliberate outdated seed.
	@set -eu; \
	  role_dir="$(CURDIR)/ansible/ansible_collections/df12/workstation/roles/infra_tools"; \
	  instance_prefix=infra-update; \
	  molecule_env="MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) CONTAINER_DRIVER=$(MOLECULE_DRIVER)"; \
	  cleanup_done=0; \
	  destroy_instance() { \
	    cd "$$role_dir" && env $$molecule_env \
	      $(MOLECULE) destroy -s rocky10-update -d $(MOLECULE_DRIVER); \
	  }; \
	  cleanup() { \
	    cleanup_status=$$?; \
	    trap - EXIT INT TERM; \
	    if [ "$$cleanup_done" -eq 0 ] && \
	       { [ "$$cleanup_status" -eq 0 ] || [ "$${MOLECULE_SCHEDULER_OWNS_CLEANUP:-0}" != 1 ]; }; then \
	      cleanup_done=1; \
	      destroy_status=0; \
	      destroy_instance || destroy_status=$$?; \
	      if [ "$$cleanup_status" -eq 0 ] && [ "$$destroy_status" -ne 0 ]; then \
	        printf 'error: failed to destroy the rocky10-update instance (status %s)\n' \
	          "$$destroy_status" >&2; \
	        cleanup_status=$$destroy_status; \
	      fi; \
	    fi; \
	    exit "$$cleanup_status"; \
	  }; \
	  cancel() { \
	    cancellation_status=$$1; \
	    trap - INT TERM; \
	    exit "$$cancellation_status"; \
	  }; \
	  trap cleanup EXIT; \
	  trap 'cancel 130' INT; \
	  trap 'cancel 143' TERM; \
	  destroy_instance; \
	  cd "$$role_dir" && env $$molecule_env \
	    $(MOLECULE) test -s rocky10-update -d $(MOLECULE_DRIVER) --destroy=never; \
	  cd "$(CURDIR)" && \
	    INFRA_TOOLS_MOLECULE_SCENARIO=rocky10-update \
	    INFRA_TOOLS_MOLECULE_INSTANCE="$$instance_prefix-$(MOLECULE_INSTANCE_SUFFIX)" \
	    INFRA_TOOLS_MOLECULE_COMMAND='$(MOLECULE)' \
	    INFRA_TOOLS_ROLE_DIRECTORY="$$role_dir" \
	    MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	    CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	    $(MOLECULE_BDD_PYTEST) -v tests/test_infra_tools_retained_prepare_behaviour.py

molecule-scenario-user-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/user && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-bash-completion-rocky10:
	@# Molecule is the deployment fixture only: it provisions the Rocky 10
	@# instance and is kept alive with --destroy=never so the pytest-bdd
	@# scenarios can observe what an operator actually gets. The trap owns
	@# cleanup for direct and successful runs; the scheduler owns abnormal
	@# cleanup so cancellation cannot race two destroy commands.
	@set -eu; \
	  role_dir="$(CURDIR)/ansible/ansible_collections/df12/workstation/roles/bash_completion"; \
	  molecule_env="MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) CONTAINER_DRIVER=$(MOLECULE_DRIVER)"; \
	  cleanup_done=0; \
	  destroy_instance() { \
	    cd "$$role_dir" && env $$molecule_env \
	      $(MOLECULE) destroy -s rocky10 -d $(MOLECULE_DRIVER); \
	  }; \
	  cleanup() { \
	    cleanup_status=$$?; \
	    trap - EXIT INT TERM; \
	    if [ "$$cleanup_done" -eq 0 ] && \
	       { [ "$$cleanup_status" -eq 0 ] || [ "$${MOLECULE_SCHEDULER_OWNS_CLEANUP:-0}" != 1 ]; }; then \
	      cleanup_done=1; \
	      destroy_instance; \
	    fi; \
	    exit "$$cleanup_status"; \
	  }; \
	  cancel() { \
	    cancellation_status=$$1; \
	    trap - INT TERM; \
	    exit "$$cancellation_status"; \
	  }; \
	  trap cleanup EXIT; \
	  trap 'cancel 130' INT; \
	  trap 'cancel 143' TERM; \
	  destroy_instance; \
	  cd "$$role_dir" && env $$molecule_env \
	    $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER) --destroy=never; \
	  cd "$(CURDIR)" && \
	    BASH_COMPLETION_MOLECULE_INSTANCE="bashcomp-rocky10-$(MOLECULE_INSTANCE_SUFFIX)" \
	    CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	    $(MOLECULE_BDD_PYTEST) -v tests/test_bash_completion_provisioning_behaviour.py

molecule-scenario-sccache-user-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/sccache_user && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-agent-tools-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/agent_tools && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-agent-tools-rocky10-codegraph-daemon:
	cd ansible/ansible_collections/df12/workstation/roles/agent_tools && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-codegraph-daemon -d $(MOLECULE_DRIVER)

molecule-scenario-uv-tools-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/uv_tools && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-node-packages-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/node_packages && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-mcp-cli-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/mcp_cli && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-paths-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/paths && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-rustup-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/rustup && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-rust-crates-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/rust_crates && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-rust-cleanup-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/rust_cleanup && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-rust-glancer-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/rust_glancer && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-lody-diagnostics-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/lody_diagnostics && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-vk-watch-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/vk_watch && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-dafny-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/dafny && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-dafny-rocky10-update:
	cd ansible/ansible_collections/df12/workstation/roles/dafny && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-update -d $(MOLECULE_DRIVER)

molecule-scenario-coderabbit-cli-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/coderabbit_cli && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-cursor-cli-rocky10:
	cd ansible/ansible_collections/df12/workstation/roles/cursor_cli && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-deepseek-tui-rocky10:
	cd ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-goose-rocky10:
	cd ansible/ansible_collections/df12/agent_configs/roles/goose && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  ANSIBLE_LIBRARY=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/modules:$(ANSIBLE_COLLECTIONS_ROOT)/df12/packaging/plugins/modules \
	  ANSIBLE_MODULE_UTILS=$(ANSIBLE_COLLECTIONS_ROOT)/df12/agent_configs/plugins/module_utils \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-guildmaster-rocky10:
	cd ansible/ansible_collections/df12/buildlimits/roles/guildmaster && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-admission-rocky10:
	cd ansible/ansible_collections/df12/buildlimits/roles/admission && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10 -d $(MOLECULE_DRIVER)

molecule-scenario-admission-rocky10-manager-refresh:
	cd ansible/ansible_collections/df12/buildlimits/roles/admission && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  ANSIBLE_COLLECTIONS_PATH=$(MOLECULE_COLLECTIONS_INSTALL_ROOT):$(ANSIBLE_COLLECTIONS_ROOT):~/.ansible/collections:/usr/share/ansible/collections \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) test -s rocky10-manager-refresh -d $(MOLECULE_DRIVER)

molecule-cleanup-packages-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-clean: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-epel-current: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-migration: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-local-origin: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-opt-out: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-packages-rocky10-gh-partial-keyring: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/packages
molecule-cleanup-system-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/system
molecule-cleanup-system-rocky10-forwarding: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/system
molecule-cleanup-shellcheck-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/shellcheck
molecule-cleanup-shellcheck-rocky10-link: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/shellcheck
molecule-cleanup-infra-tools-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/infra_tools
molecule-cleanup-infra-tools-rocky10-update: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/infra_tools
molecule-cleanup-user-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/user
molecule-cleanup-bash-completion-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/bash_completion
molecule-cleanup-sccache-user-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/sccache_user
molecule-cleanup-agent-tools-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/agent_tools
molecule-cleanup-agent-tools-rocky10-codegraph-daemon: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/agent_tools
molecule-cleanup-uv-tools-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/uv_tools
molecule-cleanup-node-packages-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/node_packages
molecule-cleanup-mcp-cli-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/mcp_cli
molecule-cleanup-paths-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/paths
molecule-cleanup-rustup-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/rustup
molecule-cleanup-rust-crates-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/rust_crates
molecule-cleanup-rust-cleanup-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/rust_cleanup
molecule-cleanup-rust-glancer-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/rust_glancer
molecule-cleanup-lody-diagnostics-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/lody_diagnostics
molecule-cleanup-vk-watch-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/vk_watch
molecule-cleanup-dafny-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/dafny
molecule-cleanup-dafny-rocky10-update: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/dafny
molecule-cleanup-coderabbit-cli-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/coderabbit_cli
molecule-cleanup-cursor-cli-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/workstation/roles/cursor_cli
molecule-cleanup-deepseek-tui-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui
molecule-cleanup-goose-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/agent_configs/roles/goose
molecule-cleanup-guildmaster-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/buildlimits/roles/guildmaster
molecule-cleanup-admission-rocky10: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/buildlimits/roles/admission
molecule-cleanup-admission-rocky10-manager-refresh: MOLECULE_CLEANUP_DIRECTORY = ansible/ansible_collections/df12/buildlimits/roles/admission
molecule-cleanup-admission-rocky10-manager-refresh: MOLECULE_CLEANUP_SCENARIO = rocky10-manager-refresh
molecule-cleanup-dafny-rocky10-update: MOLECULE_CLEANUP_SCENARIO = rocky10-update
molecule-cleanup-packages-rocky10-gh-clean: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-clean
molecule-cleanup-packages-rocky10-gh-epel-current: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-epel-current
molecule-cleanup-packages-rocky10-gh-migration: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-migration
molecule-cleanup-packages-rocky10-gh-local-origin: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-local-origin
molecule-cleanup-packages-rocky10-gh-opt-out: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-opt-out
molecule-cleanup-packages-rocky10-gh-partial-keyring: MOLECULE_CLEANUP_SCENARIO = rocky10-gh-partial-keyring
molecule-cleanup-system-rocky10-forwarding: MOLECULE_CLEANUP_SCENARIO = rocky10-forwarding
molecule-cleanup-shellcheck-rocky10-link: MOLECULE_CLEANUP_SCENARIO = rocky10-link
molecule-cleanup-infra-tools-rocky10-update: MOLECULE_CLEANUP_SCENARIO = rocky10-update
molecule-cleanup-agent-tools-rocky10-codegraph-daemon: MOLECULE_CLEANUP_SCENARIO = rocky10-codegraph-daemon

$(MOLECULE_CLEANUP_TARGETS): MOLECULE_CLEANUP_SCENARIO ?= rocky10
$(MOLECULE_CLEANUP_TARGETS):
	cd $(MOLECULE_CLEANUP_DIRECTORY) && \
	  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \
	  CONTAINER_DRIVER=$(MOLECULE_DRIVER) \
	  $(MOLECULE) destroy -s $(MOLECULE_CLEANUP_SCENARIO) -d $(MOLECULE_DRIVER)

# Documentation-contract snapshots are generated projections of the Markdown
# sources. `make test` only ever compares them, so CI can never rewrite a
# snapshot to match drifted documentation. Run this target by hand after an
# intentional documentation change, then review and commit the result.
docs-snapshots: uv ## Regenerate documentation-contract snapshots (manual, never in CI)
	PYTHONPATH=tests $(UV_ENV) $(UV_RUN_NO_PROJECT) --python $(PYTHON_VERSION) \
		python tests/documentation_snapshots.py --write

nixie: ## Validate Mermaid diagrams
	$(call ensure_tool,$(NIXIE))
	$(NIXIE) --no-sandbox

# Extra pytest arguments for every `make test` session. Most of the suite is
# one ansible-playbook process per test, so it is CPU bound: on the two-vCPU
# CI runner serial (1835 s) beat `-n 2` (1910 s), so the default is serial. A
# dedicated runner with more cores sets it, for example
# `PYTEST_XDIST="-n auto"`; the `lint-test` workflow does. On a shared machine,
# give an explicit count instead, such as `-n 4`.
PYTEST_XDIST ?=

test: uv makeutil $(SITE_TEST_PREREQUISITES) ## Run Python unit and role-contract tests (no Podman required)
	# The roles' `files/` trees hold the launcher package, the installed
	# admission guard (whose docstrings carry the examples this lane runs) and
	# the Lody diagnostic commands.
	$(MOLECULE_BDD_RUN) pytest -v $(PYTEST_XDIST) tests ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10 ansible/ansible_collections/df12/workstation/roles/agent_tools/files ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files --doctest-modules
	$(MOLECULE_BDD_RUN) pytest -v $(PYTEST_XDIST) ansible/ansible_collections/df12/agent_configs/tests/unit ansible/ansible_collections/df12/agent_configs/plugins/module_utils ansible/ansible_collections/df12/agent_configs/roles/molecule_support/files --doctest-modules -o consider_namespace_packages=true
	$(MOLECULE_BDD_RUN) pytest -v $(PYTEST_XDIST) ansible/ansible_collections/df12/packaging/tests/unit ansible/ansible_collections/df12/packaging/plugins/module_utils --doctest-modules -o consider_namespace_packages=true
	$(MOLECULE_BDD_RUN) pytest -v $(PYTEST_XDIST) ansible/ansible_collections/df12/buildlimits/tests/unit ansible/ansible_collections/df12/buildlimits/plugins --doctest-modules
	# The repository scripts and their tests run on the DF12 interpreter, as the
	# DF12 Pylint pass over them already does.
	PYTHONPATH=scripts $(UV_ENV) UV_PYTHON_PREFERENCE=only-managed \
		$(UV_RUN_NO_PROJECT) --python $(DF12_PYTHON) \
		--with pytest==9.0.2 --with pytest-xdist \
		--with hypothesis --with syrupy --with pyyaml \
		python -m pytest -v $(PYTEST_XDIST) scripts --doctest-modules

test-podman: lint-uv ## Run Podman-backed Molecule scenarios via uv-managed Molecule
	$(MAKE) molecule \
	  MOLECULE="$(MOLECULE_PODMAN_RUN)" \
	  ANSIBLE_GALAXY="$(ANSIBLE_GALAXY_PODMAN_RUN)"

# The two targets below are the reporting half of the task profiling. They are
# deliberately not wired into `make test-podman`: the gate must report its own
# exit status, and a summary step that ran inside it could replace a scenario
# failure with a reporting failure. The workflow calls them after the gate, on
# `if: always()`, so a failed gate still publishes what it measured.
molecule-fingerprint: ## Record the bounded facts that decide whether two runs compare
	# The script reads these from its environment, and Make does not export its
	# own defaults, so a local run would otherwise see none of them -- and the
	# fingerprint would describe a directory and a bound no gate used.
	MOLECULE_LOG_DIRECTORY="$(MOLECULE_LOG_DIRECTORY)" \
	  MOLECULE_INSTANCE_SUFFIX="$(MOLECULE_INSTANCE_SUFFIX)" \
	  MOLECULE_JOBS="$(MOLECULE_JOBS)" MOLECULE_DRIVER="$(MOLECULE_DRIVER)" \
	  $(MOLECULE_SCHEDULER_PYTHON) --with "pyyaml==$(PYYAML_VERSION)" \
	  $(MOLECULE_FINGERPRINT) \
	  --output "$(MOLECULE_LOG_DIRECTORY)/environment-fingerprint.json"

molecule-profile: ## Summarize the retained scenario timings from the last gate run
	# The suffix is passed explicitly rather than inferred from the log
	# directory's name: it is the identity the gate stamped on its records, and
	# a directory the workflow chose must not be able to redefine the run.
	$(MOLECULE_SCHEDULER_PYTHON) $(MOLECULE_PROFILE_REPORT) \
	  --log-directory "$(MOLECULE_LOG_DIRECTORY)" \
	  --run-suffix "$(MOLECULE_INSTANCE_SUFFIX)"

# Twelve real-role tests: on two cores `-n 2` took 198 s against 372 s serial,
# unlike the main session, because these tests spend part of their time waiting.
PYTEST_ADMISSION_XDIST ?= -n 2

test-admission-transitions: lint-uv ## Exercise admission restart-intent and retirement transitions
	ADMISSION_TRANSITION_TRACE="$(CURDIR)/.uv-cache/admission-transitions-trace-$$$$.json" \
	  $(ADMISSION_TRANSITION_PYTEST) -v $(PYTEST_ADMISSION_XDIST) -p admission_transition_evidence \
	  tests/admission_transition_suite.py

# The qualification suite needs the network (it downloads the pinned release),
# the `claude` command and a Rust toolchain on PATH, so it is deliberately not
# part of `make test` or the Molecule gate. It runs the role against a throwaway
# home and a real, fresh Claude Code process whose model API is a local stub:
# no credential is read and no inference quota is spent.
test-rust-glancer-qualification: lint-uv ## Qualify the rust_glancer role with a real Claude Code process
	RUST_GLANCER_QUALIFICATION_SUITE=1 \
	  $(MOLECULE_BDD_PYTEST) -v -p no:cacheprovider tests/rust_glancer_qualification_suite.py \
	  tests/rust_glancer_displacement_suite.py

test-molecule-profiling: ANSIBLE_GALAXY = $(ANSIBLE_GALAXY_PODMAN_RUN)
test-molecule-profiling: molecule-dependencies ## Prove the scenario logs carry per-task timings
	# The suite drives a real Molecule run of the disposable scenario in
	# tests/fixtures/molecule_profiling with the same uv-managed Molecule the
	# container gate uses, so a pass proves the callback seam rather than the
	# presence of a configuration key. The scenario runs against the
	# localhost, so this target needs no container runtime, but it does need
	# the ansible.posix collection, which is why it depends on
	# molecule-dependencies and is deliberately not wired into `make test`.
	$(UV_ENV) MOLECULE_PROFILING_RUN='$(MOLECULE_PODMAN_RUN)' \
	  $(MOLECULE_BDD_PYTEST) -v tests/test_molecule_profiling_contract.py \
	    tests/test_molecule_profiling_behaviour.py \
	    tests/test_molecule_profiling_transcripts.py

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?##' $(MAKEFILE_LIST) | \
	awk 'BEGIN {FS=":"; printf "Available targets:\n"} {printf "  %-20s %s\n", $$1, $$2}'

# Keep this generated value after the rules: current Makeutil releases parse
# the nested shell expression losslessly only when it cannot consume a rule.
# Cap the suffix at 40 characters so that even the longest Molecule platform
# prefix (`coderabbit-cli-rocky10-`, 23 chars) keeps each container name under
# the 64-char Linux hostname limit. Going beyond that trips
# `crun: sethostname: Invalid argument` and aborts the `create` step.
MOLECULE_INSTANCE_SUFFIX_GENERATED := $(shell user=$$(id -un); branch=$$(git branch --show-current 2>/dev/null); branch=$${branch:-$$(basename "$$PWD")}; process_id=$$$$; suffix_tail=$$(printf -- '-%s' "$$process_id"); prefix_limit=$$((40 - $${#suffix_tail})); prefix=$$(printf '%s-%s' "$$user" "$$branch" | tr -c '[:alnum:]_.-' '-' | cut -c 1-$$prefix_limit); printf '%s%s' "$$prefix" "$$suffix_tail")
MOLECULE_INSTANCE_SUFFIX ?= $(MOLECULE_INSTANCE_SUFFIX_GENERATED)

# Recipes interpolate the run identity into shell text and into the log
# directory's path component, so a value containing a quote, a semicolon,
# whitespace or make syntax could end the surrounding shell word or be expanded
# by a later function. Accept only characters the scheduler itself emits, and
# reserve '.' and '..' so the identity cannot climb out of the log root.
# The check is written with make functions rather than a shell probe: GNU Make
# 4.3 does not pass an `override` variable to `$(shell ...)` even when it is
# exported, so a probe there reads an empty value and accepts anything.
# `$(value ...)` and the substitution below treat the text as data, so nothing
# in it is expanded. The generated default is safe by construction and is
# skipped; a value from the environment or the command line is validated. An
# empty value stays supported.
MOLECULE_INSTANCE_SUFFIX_ALPHABET := \
  a b c d e f g h i j k l m n o p q r s t u v w x y z \
  A B C D E F G H I J K L M N O P Q R S T U V W X Y Z \
  0 1 2 3 4 5 6 7 8 9 . _ -
remove_suffix_alphabet = $(if $1,$(call remove_suffix_alphabet,$(wordlist 2,$(words $1),$1),$(subst $(firstword $1),,$2)),$2)
MOLECULE_INSTANCE_SUFFIX_RESERVED := . ..
MOLECULE_INSTANCE_SUFFIX_TEXT := $(value MOLECULE_INSTANCE_SUFFIX)
MOLECULE_INSTANCE_SUFFIX_LEFTOVER := $(call remove_suffix_alphabet,$(MOLECULE_INSTANCE_SUFFIX_ALPHABET),$(MOLECULE_INSTANCE_SUFFIX_TEXT))
MOLECULE_INSTANCE_SUFFIX_GUARD := $(if \
  $(filter command line environment override,$(origin MOLECULE_INSTANCE_SUFFIX)),$(if \
  $(filter-out [],[$(MOLECULE_INSTANCE_SUFFIX_LEFTOVER)]),$(error \
  MOLECULE_INSTANCE_SUFFIX may contain only letters, digits, '.', '_' and '-'. \
  Remove shell or make syntax from the value and run make again))$(if \
  $(filter $(MOLECULE_INSTANCE_SUFFIX_RESERVED),$(MOLECULE_INSTANCE_SUFFIX_TEXT)),$(error \
  MOLECULE_INSTANCE_SUFFIX must name a single path component, so '.' and '..' \
  are not allowed. Use a name such as 'manual-run' instead)))

# Each worker's private Molecule state directory belongs to the scheduler: it
# derives a suffix, sets MOLECULE_EPHEMERAL_DIRECTORY in the child's
# environment, and names the inventory after it. A command-line value, whether
# typed at the prompt or inherited through MAKEFLAGS, outranks that environment
# assignment and makes concurrent workers share one inventory. Refuse it for
# the entry goals that launch the scheduler, and for a private target the
# scheduler itself started (it marks those with MOLECULE_SCHEDULER_OWNS_CLEANUP),
# so a standalone private target and the reporting goals keep their existing
# behaviour. `$(origin)` is inspected without expanding the value, so an unsafe
# value cannot run during parsing.
MOLECULE_EPHEMERAL_DIRECTORY_GUARD := $(if \
  $(if $(filter molecule test-podman,$(MAKECMDGOALS)),1,$(filter 1,$(MOLECULE_SCHEDULER_OWNS_CLEANUP))),$(if \
  $(filter command line,$(origin MOLECULE_EPHEMERAL_DIRECTORY)),$(error \
  MOLECULE_EPHEMERAL_DIRECTORY is owned by the Molecule scheduler and must not \
  be assigned on the command line or inherited through MAKEFLAGS. Remove the \
  assignment; use MOLECULE_INSTANCE_SUFFIX to name the run)))

YAMLLINT ?= yamllint
ACTIONLINT ?= actionlint

# yamllint reads `.yamllint.yml`, which extends `.yamllint-estate.yml`, and
# resolves that path against the working directory, so it runs from the root.
yamllint: ## Lint every tracked YAML file strictly
	git ls-files --cached -- '*.yml' '*.yaml' >/dev/null
	git ls-files -z '*.yml' '*.yaml' | xargs -0 -r $(YAMLLINT) --strict --

actionlint: ## Lint the GitHub Actions workflows, including their shell scripts
	$(ACTIONLINT)
