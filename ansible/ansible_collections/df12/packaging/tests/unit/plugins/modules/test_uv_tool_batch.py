"""Test the ``tools`` vector of the df12.packaging uv_tool module.

A batch must make the same decisions and run the same commands as one
single-tool call per entry, while reading the uv inventory once. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool_batch.py
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    uv_package_state,
)
from ansible_collections.df12.packaging.plugins.modules import uv_tool
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)

UV_BIN = "/usr/bin/uv"


class _Uv:
    """Scripted uv: an inventory, a command log and optional failures."""

    def __init__(self, installed: dict[str, str]) -> None:
        """Start with the given inventory and no commands run."""
        self.installed = dict(installed)
        self.commands: list[list[str]] = []
        self.inventory_reads = 0
        self.failing: set[str] = set()

    def read(self, _module: object, _uv_bin: str) -> dict[str, str]:
        """Return a copy of the current inventory and count the read."""
        self.inventory_reads += 1
        return dict(self.installed)

    def run(self, _module: object, cmd: list[str]) -> tuple[int, str, str]:
        """Apply an install or uninstall to the inventory and log it."""
        self.commands.append(cmd)
        name = cmd[-1].split("==")[0]
        if name in self.failing:
            return 86, "", f"forced failure for {name}"
        if cmd[2] == "uninstall":
            self.installed.pop(name, None)
        else:
            self.installed[name] = "1.0.0"
        return 0, "", ""


@pytest.fixture
def fake_uv(monkeypatch: pytest.MonkeyPatch) -> _Uv:
    """Replace uv resolution, inventory and execution with a scripted uv."""
    uv = _Uv({"ruff": "0.14.0"})
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda _module, _value: UV_BIN
    )
    monkeypatch.setattr(uv_package_state, "read_installed_tools", uv.read)
    monkeypatch.setattr(uv_package_state, "run", uv.run)
    return uv


def _names(results: object) -> list[str]:
    """Return the tool names of a batch result vector."""
    return [entry["name"] for entry in typ.cast("list[dict[str, str]]", results)]


def test_batch_installs_only_missing_tools_with_one_inventory_read(
    fake_uv: _Uv,
) -> None:
    """Skip the installed tool, install the others, and list the inventory once."""
    result = run_module(
        uv_tool,
        {
            "tools": [
                {"name": "ruff"},
                {"name": "ty"},
                {"name": "ansible", "with_executables_from": ["ansible-core"]},
                {"name": "molecule", "with_packages": ["molecule-plugins[podman]"]},
            ]
        },
    )

    assert_is(result["changed"], True, "a new tool is a change")
    assert_equal(
        _names(result["results"]),
        ["ruff", "ty", "ansible", "molecule"],
        "results follow request order",
    )
    assert_equal(
        [entry["changed"] for entry in result["results"]],
        [False, True, True, True],
        "only absent tools change",
    )
    assert_equal(
        fake_uv.commands,
        [
            [UV_BIN, "tool", "install", "ty"],
            [
                UV_BIN,
                "tool",
                "install",
                "--with-executables-from",
                "ansible-core",
                "ansible",
            ],
            [
                UV_BIN,
                "tool",
                "install",
                "--with",
                "molecule-plugins[podman]",
                "molecule",
            ],
        ],
        "each missing tool runs the single-tool install command",
    )
    # One read for the batch, plus the single-tool path's confirmation read
    # after each of the three installs.
    assert_equal(fake_uv.inventory_reads, 4, "no per-tool inventory read")


def test_batch_of_installed_tools_is_unchanged_and_runs_nothing(
    fake_uv: _Uv,
) -> None:
    """Report no change and invoke no command when every tool is installed."""
    result = run_module(uv_tool, {"tools": [{"name": "ruff"}]})

    assert_is(result["changed"], False, "an installed tool is current")
    assert_equal(fake_uv.commands, [], "nothing to run")
    assert_equal(fake_uv.inventory_reads, 1, "one inventory read")


def test_batch_removal_uninstalls_only_installed_tools(fake_uv: _Uv) -> None:
    """Uninstall present tools and leave absent ones alone."""
    result = run_module(
        uv_tool,
        {"state": "absent", "tools": [{"name": "ruff"}, {"name": "nixie"}]},
    )

    assert_equal(
        [entry["changed"] for entry in result["results"]],
        [True, False],
        "only the installed tool is removed",
    )
    assert_equal(
        fake_uv.commands,
        [[UV_BIN, "tool", "uninstall", "ruff"]],
        "one uninstall",
    )


def test_names_shorthand_matches_tools_with_only_names(fake_uv: _Uv) -> None:
    """Expand bare names to name-only entries with the single-tool defaults."""
    result = run_module(uv_tool, {"names": ["ty", "ruff"]})

    assert_equal(_names(result["results"]), ["ty", "ruff"], "names keep their order")
    assert_equal(
        fake_uv.commands, [[UV_BIN, "tool", "install", "ty"]], "ruff is current"
    )


def test_batch_check_mode_reports_commands_without_running_them(
    fake_uv: _Uv,
) -> None:
    """Plan every install in check mode and execute none."""
    result = run_module(
        uv_tool,
        {"_ansible_check_mode": True, "tools": [{"name": "ty"}, {"name": "ruff"}]},
    )

    assert_is(result["changed"], True, "a pending install is a change")
    assert_equal(
        result["results"][0]["cmd"],
        [UV_BIN, "tool", "install", "ty"],
        "check mode reports the command",
    )
    assert_equal(fake_uv.commands, [], "check mode runs nothing")


def test_batch_failure_names_the_tool_and_keeps_earlier_results(
    fake_uv: _Uv,
) -> None:
    """Stop at the first failing tool and report what converged before it."""
    fake_uv.failing.add("broken")
    set_module_args({
        "tools": [{"name": "ty"}, {"name": "broken"}, {"name": "never-reached"}]
    })

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    payload = exc.value.args[0]
    assert_equal(payload["failed_tool"], "broken", "the failing tool is named")
    assert_equal(
        payload["msg"], "Failed to install uv tool broken", "single-tool message"
    )
    assert_equal(payload["rc"], 86, "the exit status is kept")
    assert_equal(_names(payload["results"]), ["ty"], "earlier results are kept")
    assert_equal(
        [cmd[-1] for cmd in fake_uv.commands],
        ["ty", "broken"],
        "later tools are not attempted",
    )


@pytest.mark.parametrize(
    ("tools", "message"),
    [
        ([], "tools must list at least one entry"),
        ([{"name": " "}], "tools[0].name must not be empty"),
        (
            [{"name": "ty"}, {"name": "ty"}],
            "tools[1].name 'ty' repeats tools[0]",
        ),
    ],
)
def test_malformed_vector_fails_before_any_side_effect(
    fake_uv: _Uv, tools: list[dict[str, str]], message: str
) -> None:
    """Reject a bad vector before reading the inventory or running uv."""
    set_module_args({"tools": tools})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert message in exc.value.args[0]["msg"], "failure names the bad entry"
    assert_equal(fake_uv.commands, [], "nothing ran")
    assert_equal(fake_uv.inventory_reads, 0, "the inventory was never read")


def test_invalid_later_entry_blocks_valid_earlier_entries(fake_uv: _Uv) -> None:
    """Change nothing when only the last of several entries is malformed."""
    set_module_args({"tools": [{"name": "ty"}, {"name": "molecule"}, {"name": ""}]})

    with pytest.raises(AnsibleFailJsonError):
        uv_tool.main()

    assert_equal(fake_uv.commands, [], "the earlier valid entries did not run")
    assert_equal(fake_uv.inventory_reads, 0, "no inventory read")


@pytest.mark.parametrize(
    "extra",
    [
        {"name": "ty"},
        {"version": "1"},
        {"spec": "ty"},
        {"force": True},
        {"names": ["ty"]},
    ],
)
def test_tools_exclude_the_single_tool_options(
    fake_uv: _Uv, extra: dict[str, object]
) -> None:
    """Refuse a request that mixes the vector with a single-tool option."""
    set_module_args({"tools": [{"name": "ruff"}], **extra})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert "mutually exclusive" in exc.value.args[0]["msg"], "mixing is refused"


def test_a_tool_or_a_vector_is_required(fake_uv: _Uv) -> None:
    """Refuse a request with neither a name nor a vector."""
    set_module_args({})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert "name, names, tools" in exc.value.args[0]["msg"], "one of them is required"


PARITY_REQUESTS = (
    pytest.param({"name": "ty", "version": "1.2.3"}, id="version"),
    pytest.param({"name": "ty", "spec": "git+https://example.invalid/ty"}, id="spec"),
    pytest.param({"name": "ruff", "force": True}, id="force"),
    pytest.param({"name": "ruff", "reinstall": True}, id="reinstall"),
    pytest.param(
        {"name": "ty", "python": "3.13", "with_packages": ["extra"]}, id="python-with"
    ),
)


def _reset(uv: _Uv) -> None:
    """Return the scripted uv to its starting inventory with no history."""
    uv.installed = {"ruff": "0.14.0"}
    uv.commands.clear()
    uv.inventory_reads = 0


@pytest.mark.parametrize("request_entry", PARITY_REQUESTS)
def test_batch_entry_matches_the_single_tool_call(
    fake_uv: _Uv, request_entry: dict[str, object]
) -> None:
    """Run the same command and report the same result as a single call."""
    single = run_module(uv_tool, dict(request_entry))
    single_commands = list(fake_uv.commands)
    _reset(fake_uv)

    batch = run_module(uv_tool, {"tools": [dict(request_entry)]})

    assert_equal(fake_uv.commands, single_commands, "the same uv commands run")
    (entry,) = batch["results"]
    for key in ("changed", "cmd", "stdout", "stderr"):
        assert_equal(
            entry.get(key), single.get(key), f"{key} must match the single call"
        )


def test_batch_removal_failure_matches_the_single_tool_failure(fake_uv: _Uv) -> None:
    """Report an uninstall failure with the single call's diagnostics."""
    fake_uv.failing.add("ruff")
    set_module_args({"name": "ruff", "state": "absent"})
    with pytest.raises(AnsibleFailJsonError) as single_exc:
        uv_tool.main()
    single = single_exc.value.args[0]
    _reset(fake_uv)
    fake_uv.failing.add("ruff")

    set_module_args({"tools": [{"name": "ruff"}], "state": "absent"})
    with pytest.raises(AnsibleFailJsonError) as batch_exc:
        uv_tool.main()

    batch = batch_exc.value.args[0]
    for key in ("msg", "rc", "stdout", "stderr", "cmd"):
        assert_equal(batch.get(key), single.get(key), f"{key} must match")
    assert_equal(batch["results"], [], "nothing converged before the failure")
