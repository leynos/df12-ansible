"""Test the ``crates`` and ``names`` vectors of the df12.packaging cargo_binstall module.

A batch must make the same decisions and run the same commands as one
single-crate call per entry. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_cargo_binstall_batch.py
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.packaging.plugins.modules import cargo_binstall
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)

CARGO = "/usr/bin/cargo"


class _FakeCargo:
    """Scripted cargo: an installed table behind ``install --list`` and a log."""

    def __init__(self, installed: dict[str, str]) -> None:
        """Start with the given installed versions and no commands run."""
        self.installed = dict(installed)
        self.commands: list[list[str]] = []
        self.failing: set[str] = set()

    def run(
        self, _module: object, cmd: list[str], env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        """Answer ``install --list`` from the table and apply other commands."""
        if cmd[1:3] == ["install", "--list"]:
            listing = "".join(
                f"{n} v{v}:\n    {n}\n" for n, v in self.installed.items()
            )
            return 0, listing, ""
        self.commands.append(cmd)
        name = cmd[-1].split("@")[0]
        if name in self.failing:
            return 101, "", f"forced failure for {name}"
        if cmd[1] == "uninstall":
            self.installed.pop(cmd[-1], None)
        else:
            self.installed[name] = "1.0.0"
        return 0, "", ""


@pytest.fixture
def fake_cargo(monkeypatch: pytest.MonkeyPatch) -> _FakeCargo:
    """Replace cargo resolution and execution with a scripted cargo."""
    cargo = _FakeCargo({"present": "1.0.0"})
    monkeypatch.setattr(cargo_binstall, "resolve_binary", lambda _module, _value: CARGO)
    monkeypatch.setattr(cargo_binstall, "run", cargo.run)
    return cargo


def test_names_install_only_missing_crates_in_order(fake_cargo: _FakeCargo) -> None:
    """Skip the installed crate and binstall the others, in request order."""
    result = run_module(cargo_binstall, {"names": ["present", "eza", "srgn"]})

    assert_is(result["changed"], True, "a new crate is a change")
    assert_equal(
        [(entry["name"], entry["changed"]) for entry in result["results"]],
        [("present", False), ("eza", True), ("srgn", True)],
        "results follow request order",
    )
    assert_equal(
        fake_cargo.commands,
        [
            [CARGO, "binstall", "--no-confirm", "eza"],
            [CARGO, "binstall", "--no-confirm", "srgn"],
        ],
        "each missing crate runs the single-crate binstall command",
    )


def test_crates_carry_per_entry_options_and_share_the_rest(
    fake_cargo: _FakeCargo,
) -> None:
    """Honour per-entry version, git and force while sharing no_confirm."""
    result = run_module(
        cargo_binstall,
        {
            "no_confirm": False,
            "crates": [
                {"name": "pinned", "version": "2.0.0"},
                {
                    "name": "mcp",
                    "git": "https://example.invalid/mcp.git",
                    "tag": "v1",
                    "locked": True,
                    "force": True,
                },
            ],
        },
    )

    assert_is(result["changed"], True, "both crates install")
    assert_equal(
        fake_cargo.commands,
        [
            [CARGO, "binstall", "pinned@2.0.0"],
            [
                CARGO,
                "install",
                "--git",
                "https://example.invalid/mcp.git",
                "--tag",
                "v1",
                "--locked",
                "--force",
                "mcp",
            ],
        ],
        "per-entry options reach the single-crate commands",
    )


def test_absent_batch_uninstalls_only_installed_crates(fake_cargo: _FakeCargo) -> None:
    """Uninstall present crates and leave absent ones alone."""
    result = run_module(
        cargo_binstall, {"state": "absent", "names": ["present", "never-installed"]}
    )

    assert_equal(
        [entry["changed"] for entry in result["results"]],
        [True, False],
        "only the installed crate is removed",
    )
    assert_equal(
        fake_cargo.commands,
        [[CARGO, "uninstall", "--package", "present"]],
        "one uninstall",
    )


def test_check_mode_plans_without_running_cargo(fake_cargo: _FakeCargo) -> None:
    """Report the planned commands in check mode and execute none."""
    result = run_module(
        cargo_binstall, {"_ansible_check_mode": True, "names": ["eza", "present"]}
    )

    assert_is(result["changed"], True, "a pending install is a change")
    assert_equal(
        result["results"][0]["cmd"],
        [CARGO, "binstall", "--no-confirm", "eza"],
        "check mode reports the command",
    )
    assert_equal(fake_cargo.commands, [], "check mode runs nothing")


def test_failure_names_the_crate_and_keeps_earlier_results(
    fake_cargo: _FakeCargo,
) -> None:
    """Stop at the first failing crate and report what converged before it."""
    fake_cargo.failing.add("broken")
    set_module_args({"names": ["eza", "broken", "never-reached"]})

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    payload = exc.value.args[0]
    assert_equal(payload["failed_crate"], "broken", "the failing crate is named")
    assert_equal(
        payload["msg"], "Failed to install Cargo package broken", "single-crate message"
    )
    assert_equal(payload["rc"], 101, "the exit status is kept")
    assert_equal(
        [entry["name"] for entry in payload["results"]], ["eza"], "earlier results"
    )
    assert_equal(len(fake_cargo.commands), 2, "later crates are not attempted")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"names": []}, "crates must list at least one entry"),
        ({"crates": [{"name": " "}]}, "crates[0].name must not be empty"),
        ({"names": ["a", "a"]}, "crates[1].name 'a' repeats crates[0]"),
    ],
)
def test_malformed_vector_fails_before_any_side_effect(
    fake_cargo: _FakeCargo, args: dict[str, object], message: str
) -> None:
    """Reject a bad vector before running cargo."""
    set_module_args(args)

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    assert message in exc.value.args[0]["msg"], "failure names the bad entry"
    assert_equal(fake_cargo.commands, [], "nothing ran")


@pytest.mark.parametrize(
    "args",
    [
        {"crates": [{"name": "a", "version": "1", "git": "u", "tag": "t"}]},
        {"crates": [{"name": "a", "git": "u"}]},
    ],
)
def test_entry_options_keep_the_single_crate_rules(
    fake_cargo: _FakeCargo, args: dict[str, object]
) -> None:
    """Apply version/git exclusivity and git/tag pairing inside each entry."""
    set_module_args(args)

    with pytest.raises(AnsibleFailJsonError):
        cargo_binstall.main()

    assert_equal(fake_cargo.commands, [], "nothing ran")


@pytest.mark.parametrize(
    "extra", [{"name": "a"}, {"version": "1"}, {"crates": [{"name": "b"}]}]
)
def test_names_exclude_the_other_forms(
    fake_cargo: _FakeCargo, extra: dict[str, object]
) -> None:
    """Refuse a request that mixes ``names`` with another form."""
    set_module_args({"names": ["a"], **extra})

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    assert "mutually exclusive" in exc.value.args[0]["msg"], "mixing is refused"


def test_a_crate_or_a_vector_is_required(fake_cargo: _FakeCargo) -> None:
    """Refuse a request with neither a name nor a vector."""
    set_module_args({})

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    assert "name, names, crates" in exc.value.args[0]["msg"], "one is required"
