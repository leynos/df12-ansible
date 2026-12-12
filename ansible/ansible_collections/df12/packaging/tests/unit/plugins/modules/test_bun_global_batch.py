"""Test the ``packages`` vector of the df12.packaging bun_global module.

A batch must make the same decisions and run the same commands as one
single-package call per entry. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_bun_global_batch.py
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

BUN = "/usr/bin/bun"


class _FakeBun:
    """Scripted bun: an installed-version table and a command log."""

    def __init__(self, installed: dict[str, str]) -> None:
        """Start with the given installed versions and no commands run."""
        self.installed = dict(installed)
        self.commands: list[list[str]] = []
        self.failing: set[str] = set()

    def read_version(self, pkg_json: object) -> str | None:
        """Return the installed version for the package directory named."""
        package = (
            str(pkg_json)
            .rsplit("node_modules/", maxsplit=1)[-1]
            .rsplit("/package.json", 1)[0]
        )
        return self.installed.get(package)

    def run(
        self,
        _module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Record an install, apply it to the table and report success."""
        self.commands.append(cmd)
        name = (
            cmd[-1].rsplit("@", 1)[0]
            if cmd[-1].count("@") > cmd[-1].startswith("@")
            else cmd[-1]
        )
        if name in self.failing:
            return 2, "", f"forced failure for {name}"
        if cmd[1:3] == ["install", "-g"]:
            self.installed[name] = "1.0.0"
        return 0, "", ""


@pytest.fixture
def fake_bun(monkeypatch: pytest.MonkeyPatch) -> _FakeBun:
    """Replace bun resolution, version reads and execution with a scripted bun."""
    bun = _FakeBun({"already": "1.0.0"})
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: BUN)
    monkeypatch.setattr(bun_common, "read_installed_version", bun.read_version)
    monkeypatch.setattr(bun_common, "run", bun.run)
    return bun


def _args(
    tmp_path: Path, packages: list[dict[str, object]], **extra: object
) -> dict[str, object]:
    """Return batch arguments rooted in ``tmp_path``."""
    return {
        "packages": packages,
        "global_dir": str(tmp_path / "global"),
        "global_bin_dir": str(tmp_path / "bin"),
        **extra,
    }


def test_batch_installs_missing_skips_installed_and_disabled(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Install only what is missing and never touch a disabled entry."""
    result = run_module(
        bun_global,
        _args(
            tmp_path,
            [
                {"name": "already"},
                {"name": "fresh"},
                {"name": "off", "enabled": False},
                {"name": "pinned", "version": "2.0.0"},
            ],
        ),
    )

    assert_is(result["changed"], True, "a new package is a change")
    assert_equal(
        [(entry["name"], entry["changed"]) for entry in result["results"]],
        [("already", False), ("fresh", True), ("off", False), ("pinned", True)],
        "results follow request order",
    )
    assert_is(result["results"][2]["skipped"], True, "a disabled entry is skipped")
    assert_equal(
        fake_bun.commands,
        [[BUN, "install", "-g", "fresh"], [BUN, "install", "-g", "pinned@2.0.0"]],
        "each missing package runs the single-package install",
    )


def test_trust_reason_is_echoed_in_the_result(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Keep the stated reason for trusting scripts next to the outcome."""
    result = run_module(
        bun_global,
        _args(
            tmp_path,
            [
                {
                    "name": "already",
                    "trust_postinstall": True,
                    "trust_postinstall_reason": "Installs the wrapper.",
                }
            ],
            _ansible_check_mode=True,
        ),
    )

    assert_equal(
        result["results"][0]["trust_postinstall_reason"],
        "Installs the wrapper.",
        "the reason is recorded",
    )
    assert_equal(fake_bun.commands, [], "check mode runs nothing")
    assert_equal(
        result["results"][0]["changed"], True, "the pending trust is a planned change"
    )
    assert_equal(
        result["results"][0]["trust_cmd"],
        [BUN, "pm", "trust", "already"],
        "check mode reports the trust command it would run",
    )


def test_failure_names_the_package_and_keeps_earlier_results(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Stop at the first failing package and report what converged before it."""
    fake_bun.failing.add("broken")
    set_module_args(
        _args(tmp_path, [{"name": "fresh"}, {"name": "broken"}, {"name": "never"}])
    )

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    payload = exc.value.args[0]
    assert_equal(payload["failed_package"], "broken", "the failing package is named")
    assert_equal(
        payload["msg"], "Failed to install Bun global package broken", "message"
    )
    assert_equal(payload["rc"], 2, "the exit status is kept")
    assert_equal(
        [entry["name"] for entry in payload["results"]], ["fresh"], "earlier results"
    )
    assert_equal(len(fake_bun.commands), 2, "later packages are not attempted")


@pytest.mark.parametrize(
    ("packages", "message"),
    [
        ([], "packages must list at least one entry"),
        ([{"name": " "}], "packages[0].name must not be empty"),
        ([{"name": "a"}, {"name": "a"}], "packages[1].name 'a' repeats packages[0]"),
    ],
)
def test_malformed_vector_fails_before_any_side_effect(
    tmp_path: Path,
    fake_bun: _FakeBun,
    packages: list[dict[str, object]],
    message: str,
) -> None:
    """Reject a bad vector before running bun."""
    set_module_args(_args(tmp_path, packages))

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    assert message in exc.value.args[0]["msg"], "failure names the bad entry"
    assert_equal(fake_bun.commands, [], "nothing ran")


def test_spec_and_version_stay_exclusive_inside_an_entry(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Refuse an entry that carries both a spec and a version."""
    set_module_args(_args(tmp_path, [{"name": "a", "spec": "a@git", "version": "1"}]))

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    assert "mutually exclusive" in exc.value.args[0]["msg"], "both are refused"


@pytest.mark.parametrize("extra", [{"name": "a"}, {"version": "1"}, {"spec": "a"}])
def test_packages_exclude_the_single_package_options(
    tmp_path: Path, fake_bun: _FakeBun, extra: dict[str, object]
) -> None:
    """Refuse a request that mixes the vector with a single-package option."""
    set_module_args(_args(tmp_path, [{"name": "a"}], **extra))

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    assert "mutually exclusive" in exc.value.args[0]["msg"], "mixing is refused"


def test_a_package_or_a_vector_is_required(fake_bun: _FakeBun) -> None:
    """Refuse a request with neither a name nor a vector."""
    set_module_args({})

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    assert "name, packages" in exc.value.args[0]["msg"], "one of them is required"


def test_failure_keeps_disabled_entries_and_reasons_that_precede_it(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Report every earlier entry in order, skipped ones and trust reasons too."""
    fake_bun.failing.add("broken")
    set_module_args(
        _args(
            tmp_path,
            [
                {"name": "off", "enabled": False},
                {"name": "already", "trust_postinstall_reason": "Wrapper."},
                {"name": "broken"},
            ],
        )
    )

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    results = exc.value.args[0]["results"]
    assert_equal(
        [entry["name"] for entry in results], ["off", "already"], "request order kept"
    )
    assert_is(results[0]["skipped"], True, "the disabled entry is reported")
    assert_equal(
        results[1]["trust_postinstall_reason"], "Wrapper.", "the reason is kept"
    )


def test_blank_version_in_a_later_entry_fails_before_any_package_changes(
    tmp_path: Path, fake_bun: _FakeBun
) -> None:
    """Validate every enabled entry before the first install runs."""
    set_module_args(_args(tmp_path, [{"name": "fresh"}, {"name": "x", "version": " "}]))

    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()

    assert "packages[1]" in exc.value.args[0]["msg"], "the bad entry is named"
    assert_equal(fake_bun.commands, [], "no earlier package was installed")
