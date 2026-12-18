"""Contract tests for the ``rust_glancer`` role.

The role installs a language server and edits a user's Claude Code settings, so
the properties that matter are structural: it is off by default, it verifies a
checksum that this collection pins, it changes settings last and only through
the structured JSON module, and it never restarts or runs anything it was not
asked to. Behaviour on a host is proved by the Molecule scenario; these tests
keep the structure that behaviour depends on from drifting.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
import yaml
from rust_glancer_expression_support import render_fact
from test_yaml_task_utils import (
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"

# Audited upstream tarball digests for release 0.5.3, recomputed by downloading
# each asset; the x86_64 value is also the one the tracking issue records.
X86_64_SHA256 = "9b17cbfec5143d36540339d6dfcfaf935ae4b061fa4ecdcc6188f1f0db1633d9"
AARCH64_SHA256 = "f639d14ea04f6f269c6acc72635cc71d9a57e41562e6e7fc08e527d39877e9fd"

SERVICE_MODULES = (
    "ansible.builtin.service",
    "ansible.builtin.systemd",
    "ansible.builtin.systemd_service",
    "ansible.builtin.reboot",
)


def _all_tasks() -> list[dict[str, typ.Any]]:
    """Return every task of every role task file, nested tasks included."""
    tasks: list[dict[str, typ.Any]] = []
    for path in sorted((ROLE / "tasks").glob("*.yml")):
        tasks.extend(iter_yaml_tasks(load_yaml_tasks(path)))
    return tasks


def _imports(task_file: str) -> list[str]:
    """Return the task files a role task file imports, in order."""
    return [
        str(task["ansible.builtin.import_tasks"])
        for task in load_yaml_tasks(ROLE / "tasks" / task_file)
        if "ansible.builtin.import_tasks" in task
    ]


def _defaults() -> dict[str, typ.Any]:
    """Load the role's defaults."""
    return typ.cast("dict[str, typ.Any]", load_yaml_mapping(ROLE / "defaults/main.yml"))


def _spec_options() -> dict[str, dict[str, typ.Any]]:
    """Load the role's argument-spec options."""
    spec = typ.cast(
        "dict[str, typ.Any]", load_yaml_mapping(ROLE / "meta/argument_specs.yml")
    )
    return spec["argument_specs"]["main"]["options"]


def test_the_role_is_off_by_default() -> None:
    """Adding the role to a play changes nothing until a provider is chosen."""
    assert _defaults()["rust_glancer_provider"] == "unmanaged", (
        "the default provider must leave the host alone"
    )
    first = load_yaml_tasks(ROLE / "tasks/main.yml")[0]
    assert "rust_glancer_provider != 'unmanaged'" in str(first["when"]), (
        "even the validation must wait for a provider to be chosen"
    )


def test_the_provider_choices_are_exactly_the_three_documented() -> None:
    """One variable selects the provider, from a closed set."""
    option = _spec_options()["rust_glancer_provider"]

    assert option["choices"] == ["unmanaged", "rust_glancer", "rust_analyzer"], (
        "the provider variable must offer exactly unmanaged, rust_glancer "
        "and rust_analyzer"
    )
    assert option["default"] == _defaults()["rust_glancer_provider"], (
        "the schema and the defaults must agree on the provider default"
    )


def test_every_default_is_declared_in_the_argument_spec() -> None:
    """A variable a consumer can set is documented in the role's schema."""
    defaults = set(_defaults())
    options = set(_spec_options())

    assert defaults == options, (
        f"defaults and argument_specs disagree: {sorted(defaults ^ options)}"
    )


@pytest.mark.parametrize("name", sorted(_defaults()))
def test_literal_defaults_match_the_schema(name: str) -> None:
    """A schema default that is stated equals the role default it describes."""
    option = _spec_options()[name]

    if "default" in option:
        assert option["default"] == _defaults()[name], (
            f"{name}: the schema default differs from the role default"
        )
    else:
        assert "{{" in str(_defaults()[name]), (
            f"{name}: a default with no schema default must be computed"
        )


def test_checksums_are_pinned_for_every_target() -> None:
    """Each supported target has an audited 64-digit pin for the default release."""
    variables = typ.cast(
        "dict[str, typ.Any]", load_yaml_mapping(ROLE / "vars/main.yml")
    )
    pins = variables["rust_glancer_pinned_sha256"][_defaults()["rust_glancer_version"]]

    assert set(pins) == set(variables["rust_glancer_targets"]), (
        "every supported target needs a pinned checksum, and no other does"
    )
    assert pins["Linux-x86_64"] == X86_64_SHA256, "the x86_64 pin is the audited one"
    assert pins["Linux-aarch64"] == AARCH64_SHA256, "the aarch64 pin is the audited one"
    assert all(re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins.values()), (
        "a pin must be 64 lower-case hex digits"
    )


def test_the_download_is_verified_and_not_unpinned() -> None:
    """The tarball is fetched at a versioned URL with a SHA-256 checked on download."""
    download = find_yaml_task(
        load_yaml_tasks(ROLE / "tasks/binary.yml"),
        "Download the release tarball and verify its SHA-256",
    )
    arguments = task_module(download, "ansible.builtin.get_url")

    assert arguments["checksum"] == "sha256:{{ rust_glancer_expected_sha256 }}", (
        "the download must be verified against the checksum the role resolved"
    )
    assert "/v{{ rust_glancer_version }}/" in str(arguments["url"]), (
        "the URL must name the pinned release, never 'latest'"
    )
    assert "latest" not in (ROLE / "tasks/binary.yml").read_text(encoding="utf-8"), (
        "no task may follow an unpinned release"
    )


def _resolved_sha256(explicit: str, version: str, architecture: str) -> str:
    """Resolve the checksum the role would verify, with the role's own task."""
    variables = typ.cast(
        "dict[str, typ.Any]", load_yaml_mapping(ROLE / "vars/main.yml")
    )
    return render_fact(
        "platform.yml",
        "Resolve the release target and its checksum",
        "rust_glancer_expected_sha256",
        {
            "rust_glancer_sha256": explicit,
            "rust_glancer_version": version,
            "rust_glancer_targets": variables["rust_glancer_targets"],
            "rust_glancer_pinned_sha256": variables["rust_glancer_pinned_sha256"],
            "ansible_system": "Linux",
            "ansible_architecture": architecture,
        },
    )


@pytest.mark.parametrize(
    ("architecture", "pin"),
    [("x86_64", X86_64_SHA256), ("aarch64", AARCH64_SHA256)],
)
def test_the_pinned_checksum_is_used_when_none_is_given(
    architecture: str, pin: str
) -> None:
    """With no explicit checksum, the audited pin for the platform is verified.

    Parameters
    ----------
    architecture : str
        The host's CPU architecture.
    pin : str
        The audited digest for that architecture.
    """
    assert _resolved_sha256("", "0.5.3", architecture) == pin, (
        "the pinned digest for the platform must be the one verified"
    )


def test_an_explicit_checksum_wins_and_an_unpinned_release_has_none() -> None:
    """A consumer's checksum is normalised and used; no pin means no checksum."""
    assert _resolved_sha256(f"  {'AB' * 32} ", "0.5.3", "x86_64") == "ab" * 32, (
        "an explicit checksum must win, trimmed and lower-cased"
    )
    assert _resolved_sha256("", "0.9.9", "x86_64") == "", (
        "an unpinned release must resolve to no checksum, which the role refuses"
    )


def test_only_the_executable_is_extracted_then_installed_by_copy() -> None:
    """Extraction names the one wanted member, and installation renames a copy."""
    tasks = load_yaml_tasks(ROLE / "tasks/binary.yml")
    extract = task_module(
        find_yaml_task(tasks, "Extract only the Rust Glancer executable"),
        "ansible.builtin.unarchive",
    )
    install = task_module(
        find_yaml_task(tasks, "Install the executable by renaming a copy into place"),
        "ansible.builtin.copy",
    )

    assert extract["include"] == ["rust-glancer"], (
        "only the executable may be extracted from the tarball"
    )
    assert install["mode"] == "0755", "the executable must be mode 0755"
    assert install["remote_src"] is True, "the copy must read the staged file"


def test_settings_change_last() -> None:
    """The settings are touched after the download, toolchains and executable."""
    assert _imports("glancer.yml") == [
        "platform.yml",
        "settings_read.yml",
        "displaced.yml",
        "rust_src.yml",
        "binary.yml",
        "rust_src_add.yml",
        "marketplace.yml",
    ], "the settings must follow every step that can fail on the network or host"
    names = [str(task["name"]) for task in load_yaml_tasks(ROLE / "tasks/glancer.yml")]

    assert names[-4:] == [
        "Record what the role is about to switch off",
        "Register the local marketplace with Claude Code",
        "Enable the Rust Glancer plugin",
        "Disable every other plugin that serves Rust",
    ], "the record comes first, then the settings edits, and nothing follows them"
    assert names.index("Register the local marketplace with Claude Code") > names.index(
        "Publish the local Claude Code marketplace"
    ), "the settings edits must follow the marketplace files"


def test_settings_are_edited_only_through_the_json_module() -> None:
    """No task rewrites settings as text, and no task runs Claude Code."""
    settings_tasks = sorted(
        str(task["name"])
        for task in _all_tasks()
        if "df12.agent_configs.json_file" in task
    )

    assert settings_tasks == sorted([
        "Register the local marketplace with Claude Code",
        "Enable the Rust Glancer plugin",
        "Disable every other plugin that serves Rust",
        "Restore the plugin entries the user had enabled, as they wrote them",
        "Remove the entries for plugins the user never had",
        "Disable the Rust Glancer plugin",
    ]), "the role must make exactly these structured settings edits"
    forbidden_modules = {
        "ansible.builtin.lineinfile",
        "ansible.builtin.blockinfile",
        *SERVICE_MODULES,
    }
    for task in _all_tasks():
        used = forbidden_modules & set(task)
        assert not used, f"{task['name']}: the role must not use {sorted(used)}"
    text = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROLE / "tasks").glob("*.yml")
    )
    assert not re.search(r"^\s*-\s+claude\b|argv:\s*\[\s*claude", text, re.MULTILINE), (
        "the role must not run the claude command"
    )
    assert "pkill" not in text, "the role must not signal any process by name"


def test_rust_src_is_added_only_after_the_executable_is_installed() -> None:
    """The toolchain checks only read; the component is added after the install."""
    checks = load_yaml_tasks(ROLE / "tasks/rust_src.yml")
    adding = load_yaml_tasks(ROLE / "tasks/rust_src_add.yml")

    commands = [
        task for task in iter_yaml_tasks(checks) if "ansible.builtin.command" in task
    ]
    for task in commands:
        argv = typ.cast(
            "list[str]", task_module(task, "ansible.builtin.command")["argv"]
        )
        assert "add" not in argv, (
            f"{task['name']}: the checks before the download must not change a toolchain"
        )
    assert find_yaml_task(adding, "Add rust-src to the toolchains that lack it"), (
        "the component is added by its own task file, imported after binary.yml"
    )


def test_the_configuration_directory_mode_is_set_only_on_creation() -> None:
    """An existing ~/.claude keeps the mode its owner gave it."""
    tasks = load_yaml_tasks(ROLE / "tasks/glancer.yml")
    create = find_yaml_task(
        tasks, "Create Claude Code's configuration directory when it is missing"
    )

    assert "not rust_glancer_config_dir_stat.stat.exists" in str(create["when"]), (
        "the directory, and its mode, are only the role's when the role creates it"
    )
    assert task_module(create, "ansible.builtin.file")["mode"] == "0700", (
        "a directory the role creates holds credentials, so it is private"
    )


def test_rust_src_acts_only_on_the_named_toolchains() -> None:
    """Every toolchain-facing command loops over named, or named-and-missing, ones."""
    tasks = load_yaml_tasks(ROLE / "tasks/rust_src.yml") + load_yaml_tasks(
        ROLE / "tasks/rust_src_add.yml"
    )
    allowed = {
        "{{ rust_glancer_rust_toolchains }}",
        "{{ rust_glancer_toolchains_missing_rust_src }}",
    }
    commands = [
        task for task in iter_yaml_tasks(tasks) if "ansible.builtin.command" in task
    ]

    assert commands, "the role must run rustup commands"
    for task in commands:
        assert task["loop"] in allowed, (
            f"{task['name']} must loop over named toolchains"
        )
        argv = typ.cast(
            "list[str]", task_module(task, "ansible.builtin.command")["argv"]
        )
        assert "--toolchain" in argv, f"{task['name']} must name its toolchain"
    adding = find_yaml_task(tasks, "Add rust-src to the toolchains that lack it")
    assert adding["loop"] == "{{ rust_glancer_toolchains_missing_rust_src }}", (
        "rust-src is added only where it is missing"
    )


def test_rollback_edits_only_the_entries_it_computed() -> None:
    """What rollback restores is decided by the expressions the displacement tests render."""
    rollback = load_yaml_tasks(ROLE / "tasks/rollback.yml")
    glancer = load_yaml_tasks(ROLE / "tasks/glancer.yml")

    restore = find_yaml_task(
        rollback, "Restore the plugin entries the user had enabled, as they wrote them"
    )
    assert restore["loop"] == (
        "{{ rust_glancer_restore | selectattr('before', 'eq', 'enabled') | list }}"
    ), "only entries that were enabled before are written back"
    assert task_module(restore, "df12.agent_configs.json_file")["value"] == (
        "{{ item.value }}"
    ), "an entry comes back as the user wrote it"
    assert (
        find_yaml_task(rollback, "Remove the entries for plugins the user never had")[
            "loop"
        ]
        == "{{ rust_glancer_restore | selectattr('before', 'eq', 'absent') | list }}"
    ), "a plugin the user never had is removed, never enabled"
    assert (
        find_yaml_task(rollback, "Disable the Rust Glancer plugin")["when"]
        == "rust_glancer_glancer_state == 'enabled'"
    ), "Rust Glancer is disabled only when it is enabled"
    assert (
        find_yaml_task(glancer, "Disable every other plugin that serves Rust")["loop"]
        == "{{ rust_glancer_displaced | selectattr('state', 'ne', 'disabled') | list }}"
    ), "every plugin that could serve Rust is switched off unless it already is"


def test_rollback_says_when_it_leaves_no_rust_server() -> None:
    """The warning follows the servers that end up enabled, not only the restored ones."""
    rollback = load_yaml_tasks(ROLE / "tasks/rollback.yml")
    task = find_yaml_task(rollback, "Say that no Rust language server is enabled")
    message = str(task_module(task, "ansible.builtin.debug")["msg"])
    assert "enabledPlugins" in message, "the message names the setting to change"
    assert "rust_glancer_rust_analyzer_plugins" in message, (
        "the message names the entries that could be enabled"
    )
    assert typ.cast("list[str]", task["when"]) == [
        "rust_glancer_rust_enabled_after | length == 0",
        "rust_glancer_glancer_state == 'enabled' or rust_glancer_restore | length > 0",
    ], "it stays silent when a Rust server is enabled, or nothing was switched"


def test_role_files_name_no_host_user_or_private_resource() -> None:
    """The role is public: no home path, host, user or deployment detail."""
    # The private names are assembled from fragments so that this test file does
    # not itself spell them out in a public repository.
    private_names = ("dev-env-" + "rocky", "roh" + "ga", r"\.df12\." + "net")
    forbidden = re.compile(
        "|".join(("/home/", "/Users/", *private_names)), re.IGNORECASE
    )
    for path in sorted(ROLE.rglob("*")):
        if path.is_file():
            match = forbidden.search(path.read_text(encoding="utf-8"))
            assert match is None, f"{path.relative_to(ROLE)} names {match.group(0)!r}"


def test_templates_render_the_documents_claude_code_reads() -> None:
    """The templates splice nothing: each is one escaped JSON dump of a document."""
    for name, document in (
        ("marketplace.json.j2", "rust_glancer_marketplace_document"),
        ("plugin.json.j2", "rust_glancer_plugin_document"),
        ("lsp.json.j2", "rust_glancer_lsp_document"),
    ):
        text = (ROLE / "templates" / name).read_text(encoding="utf-8")
        assert text == f"{{{{ {document} | to_nice_json(indent=2) }}}}\n", (
            f"{name} must render only its own document"
        )
    variables = typ.cast(
        "dict[str, typ.Any]", yaml.safe_load((ROLE / "vars/main.yml").read_text())
    )
    assert variables["rust_glancer_lsp_document"]["rust-glancer"]["args"] == ["lsp"], (
        "the server is started with the lsp subcommand"
    )
    assert variables["rust_glancer_lsp_document"]["rust-glancer"][
        "extensionToLanguage"
    ] == {".rs": "rust"}, "Rust files map to the rust language"
