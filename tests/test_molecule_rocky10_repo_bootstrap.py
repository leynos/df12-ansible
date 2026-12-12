"""Contract tests for the shared Rocky 10 repository bootstrap.

Every DNF-using Rocky 10 ``prepare.yml`` must include the shared
``df12.agent_configs.molecule_support`` bootstrap before its first DNF
transaction. Fixtures are discovered by
:mod:`molecule_rocky10_bootstrap_contract`, so adding a scenario cannot quietly
escape the contract, and synthetic fixture trees under ``tmp_path`` prove the
validator still rejects a non-compliant fixture.

The shared task file's own behaviour -- locating ``rocky*.repo`` and rewriting
``mirrorlist=`` to ``baseurl=`` -- is proven once against the implementation
instead of being restated per fixture. The Podman-backed Molecule suite
(``make test-podman``) provides end-to-end coverage against live Rocky hosts.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
import yaml
from molecule_rocky10_bootstrap_contract import (
    PREPARE_GLOB,
    REPO_ROOT,
    SHARED_TASKS_FILE,
    bootstrap_contract_violations,
    bootstrap_replacements,
    discover_dnf_using_fixtures,
    discover_rocky10_prepare_files,
    expected_collections_root,
    is_bootstrap_include,
    load_shared_tasks,
    module_args,
    play_tasks,
)

DNF_FIXTURES = discover_dnf_using_fixtures(REPO_ROOT)


def _fixture_id(path: Path) -> str:
    """Return a readable parametrisation id for a discovered fixture."""
    return str(path.relative_to(REPO_ROOT))


def test_dnf_using_fixtures_are_discovered() -> None:
    """Discovery must find the DNF-using Rocky 10 fixtures to validate."""
    assert DNF_FIXTURES, (
        f"no DNF-using Rocky 10 prepare fixtures matched {PREPARE_GLOB!r}; "
        "the bootstrap contract would silently validate nothing"
    )


@pytest.mark.parametrize("prepare_path", DNF_FIXTURES, ids=_fixture_id)
def test_dnf_fixture_includes_shared_bootstrap_before_dnf(prepare_path: Path) -> None:
    """Each discovered DNF-using fixture satisfies the shared bootstrap contract."""
    violations = bootstrap_contract_violations(prepare_path)

    assert not violations, "\n".join(
        f"{_fixture_id(prepare_path)} {problem}" for problem in violations
    )


@pytest.mark.parametrize("prepare_path", DNF_FIXTURES, ids=_fixture_id)
def test_dnf_fixture_prioritizes_workspace_collection(prepare_path: Path) -> None:
    """Each fixture resolves the support role from this worktree first."""
    config = yaml.safe_load(
        (prepare_path.parent / "molecule.yml").read_text(encoding="utf-8")
    )
    assert isinstance(config, dict), f"{_fixture_id(prepare_path)} needs molecule.yml"
    provisioner = typ.cast("dict[str, object]", config).get("provisioner")
    assert isinstance(provisioner, dict), "molecule.yml must configure a provisioner"
    env = typ.cast("dict[str, object]", provisioner).get("env")
    assert isinstance(env, dict), "the provisioner must configure env"
    collection_path = typ.cast("dict[str, object]", env).get("ANSIBLE_COLLECTIONS_PATH")
    assert isinstance(collection_path, str), "must set ANSIBLE_COLLECTIONS_PATH"

    expected = expected_collections_root(prepare_path)
    assert collection_path.split(":", maxsplit=1)[0] == expected, (
        f"{_fixture_id(prepare_path)} must prioritize {expected}, got "
        f"{collection_path!r}"
    )


def test_non_dnf_fixtures_omit_the_bootstrap_include() -> None:
    """Fixtures that never run DNF must not carry the repository bootstrap."""
    dnf_using = set(DNF_FIXTURES)
    offenders = [
        _fixture_id(path)
        for path in discover_rocky10_prepare_files(REPO_ROOT)
        if path not in dnf_using
        and any(is_bootstrap_include(task) for task in play_tasks(path))
    ]

    assert not offenders, (
        "fixtures without a DNF transaction must not include the Rocky "
        f"repository bootstrap: {offenders}"
    )


_SAMPLE_ROCKY_REPO = """\
[baseos]
name=Rocky Linux $releasever - BaseOS
mirrorlist=https://mirrors.rockylinux.org/mirrorlist?arch=$basearch&repo=BaseOS-$releasever
#baseurl=https://dl.rockylinux.org/$contentdir/$releasever/BaseOS/$basearch/os/
gpgcheck=1

[appstream]
name=Rocky Linux $releasever - AppStream
mirrorlist=https://mirrors.rockylinux.org/mirrorlist?arch=$basearch&repo=AppStream-$releasever
#baseurl=https://dl.rockylinux.org/$contentdir/$releasever/AppStream/$basearch/os/
gpgcheck=1
"""


def test_shared_bootstrap_finds_and_rewrites_rocky_repos() -> None:
    """The shared task file must find rocky*.repo and swap its repo sources."""
    tasks = load_shared_tasks()
    find_tasks = [task for task in tasks if "ansible.builtin.find" in task]
    assert len(find_tasks) == 1, (
        f"{SHARED_TASKS_FILE} must contain exactly one find task, "
        f"found {len(find_tasks)}"
    )
    find_args = module_args(find_tasks[0], "ansible.builtin.find")

    assert find_args.get("paths") == "/etc/yum.repos.d", (
        "the bootstrap must search the DNF repository directory"
    )
    assert find_args.get("patterns") == "rocky*.repo", (
        "the bootstrap must select the Rocky repository definitions"
    )
    assert find_tasks[0].get("register") == "molecule_support_rocky_repo_files", (
        "the bootstrap must register the discovered repository files"
    )
    assert set(bootstrap_replacements()) == {
        ("^mirrorlist=", "#mirrorlist="),
        ("^#baseurl=", "baseurl="),
    }, "the bootstrap must disable mirrorlists and enable direct baseurls"


def test_shared_bootstrap_rewrites_sample_repo() -> None:
    """The shared regexps disable mirrorlists and enable direct baseurls."""
    content = _SAMPLE_ROCKY_REPO
    for regexp, replace in bootstrap_replacements():
        content = re.sub(regexp, replace, content, flags=re.MULTILINE)

    assert re.search(r"^#mirrorlist=", content, re.MULTILINE), (
        "every mirrorlist entry must be commented out"
    )
    assert not re.search(r"^mirrorlist=", content, re.MULTILINE), (
        "no active mirrorlist entry may survive the rewrite"
    )
    assert re.search(r"^baseurl=", content, re.MULTILINE), (
        "the direct baseurl must be enabled"
    )
    assert not re.search(r"^#baseurl=", content, re.MULTILINE), (
        "no commented baseurl may survive the rewrite"
    )
