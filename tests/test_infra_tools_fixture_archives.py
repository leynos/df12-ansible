"""Static contracts for the infrastructure fixture archive rebuilds.

Each local archive is rebuilt only when its root member no longer matches its
source, so a changed fixture version cannot keep serving an older archive.
These checks pin that structure without executing Ansible; the runtime
behaviour is exercised by the Molecule scenarios and by
`tests/test_infra_tools_retained_prepare_behaviour.py`.
"""

import typing as typ

import pytest
from infra_tools_fixture_prepare_contract import (
    BUILD_TASK,
    FIXTURE_ARCHIVES,
    MEMBER_TASK,
    PUBLISH_TASK,
    SHARED_PREPARE,
    SOURCE_TASK,
    STAGING_TASK,
    STALE_TASK,
    STRUCTURE_TASK,
    archive_specs,
    shared_tasks,
    task_index,
)
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module


def _commands(spec: dict[str, object], key: str) -> list[str]:
    """Return the argument vector an archive specification declares.

    Returns
    -------
    list[str]
        Declared command words, asserted to be present and textual.
    """
    command = spec.get(key)
    assert isinstance(command, list), f"each archive must declare {key!r}"
    assert all(isinstance(word, str) for word in command), (
        f"{key!r} must be a list of command words"
    )
    return typ.cast("list[str]", command)


@pytest.mark.parametrize(
    ("earlier", "later"),
    [
        (SOURCE_TASK, MEMBER_TASK),
        (MEMBER_TASK, STRUCTURE_TASK),
        (STRUCTURE_TASK, STALE_TASK),
        (STALE_TASK, STAGING_TASK),
        (STAGING_TASK, BUILD_TASK),
        (BUILD_TASK, PUBLISH_TASK),
    ],
)
def test_preparation_orders_its_archive_steps(earlier: str, later: str) -> None:
    """Each archive decision must follow the observation it depends on."""
    tasks = shared_tasks()
    assert task_index(tasks, earlier) < task_index(tasks, later), (
        f"{earlier!r} must run before {later!r}"
    )


def test_preparation_hashes_each_archive_member_with_pipefail() -> None:
    """A missing, corrupt, or partial archive must be detected as stale."""
    tasks = shared_tasks()

    source = find_yaml_task(tasks, SOURCE_TASK)
    assert task_module(source, "ansible.builtin.stat").get("checksum_algorithm") == (
        "sha256"
    ), "the source must be hashed with SHA-256"

    member = find_yaml_task(tasks, MEMBER_TASK)
    assert member.get("changed_when") is False, "reading an archive makes no change"
    assert member.get("failed_when") is False, (
        "an unreadable archive must be treated as stale, not fail preparation"
    )
    argv = task_module(member, "ansible.builtin.command").get("argv")
    assert isinstance(argv, list), "the member read must use an argument vector"
    assert argv[:4] == ["/bin/bash", "-o", "pipefail", "-c"], (
        "the member pipeline must run under bash's pipefail"
    )
    assert "sha256sum" in str(argv[-1]), "the member must be hashed with SHA-256"


def test_preparation_judges_each_archive_independently() -> None:
    """A failed member read, or a changed source, must mark only its archive."""
    stale = find_yaml_task(shared_tasks(), STALE_TASK)
    expression = task_module(stale, "ansible.builtin.set_fact").get(
        "infra_tools_fixture_stale_archives"
    )
    assert isinstance(expression, str), "staleness must be recorded as a fact"
    assert "[item.name] if stale else []" in expression, (
        "each archive must be judged independently"
    )

    decision = stale.get("vars")
    assert isinstance(decision, dict), "the stale decision must be named in vars"
    stale_clause = str(decision.get("stale"))
    required = ("member.rc", "structure.rc", "source.checksum")
    missing = [fragment for fragment in required if fragment not in stale_clause]
    assert not missing, (
        "the stale decision must require every failed observation and the "
        f"source comparison; missing {missing}"
    )


def test_preparation_validates_archive_structure_and_member_type() -> None:
    """Matching bytes must not excuse an unusable member or container."""
    tasks = shared_tasks()
    verify = find_yaml_task(tasks, STRUCTURE_TASK)
    assert verify.get("changed_when") is False, "a structure check makes no change"
    assert verify.get("failed_when") is False, (
        "a malformed archive must be treated as stale, not fail preparation"
    )
    argv = task_module(verify, "ansible.builtin.command").get("argv")
    assert isinstance(argv, list), "the structure check must use an argument vector"
    assert argv[:4] == ["/bin/bash", "-o", "pipefail", "-c"], (
        "the structure check must run under bash's pipefail"
    )
    # The archive path and member travel as positional arguments, so a fixture
    # root containing spaces is never word-split into a false staleness verdict.
    assert argv[4] == "{{ item.verify_command }}", (
        "the structure command must come from the archive declaration"
    )
    assert argv[6:] == [
        "{{ infra_tools_fixture_root }}/{{ item.name }}",
        "{{ item.member }}",
    ], "the structure check must receive the archive path and member as arguments"

    tflint, conftest = archive_specs()
    tflint_verify = str(tflint.get("verify_command"))
    for fragment in (
        'test "$(unzip -Z1 "$1")" = "$2"',
        'unzip -tqq "$1"',
        'unzip -Z -l "$1" "$2"',
        "grep -Eq '^-[rwx-]{2}x'",
    ):
        assert fragment in tflint_verify, (
            f"the TFLint structure check must require {fragment!r}"
        )

    conftest_verify = str(conftest.get("verify_command"))
    for fragment in (
        'test "$(tar -tzf "$1")" = "$2"',
        'tar -tvzf "$1" "$2"',
        "grep -Eq '^-[rwx-]{2}x'",
        'gzip -dc "$1"',
        "tail -c 1024",
        "tr -d",
        "test -z",
    ):
        assert fragment in conftest_verify, (
            f"the Conftest structure check must require {fragment!r}"
        )

    # Both readers concatenate every entry carrying the member name, so a
    # second entry could satisfy the source hash while extraction used the
    # first. The exact single-member listing must therefore be tested before
    # the digest can be compared.
    for spec in (tflint, conftest):
        command = str(spec.get("verify_command"))
        listing = command.find('test "$(')
        digest_type = command.find("grep -Eq '^-[rwx-]{2}x'")
        assert 0 <= listing < digest_type, (
            f"{spec.get('name')!r} must reject a duplicate root member before "
            "it accepts the member type"
        )

    # An interpolated root would be expanded by the shell before `bash -c` saw
    # it, splitting at any space and defeating the positional form above.
    for spec in (tflint, conftest):
        assert "infra_tools_fixture_root" not in str(spec.get("verify_command")), (
            f"{spec.get('name')!r} must not interpolate the fixture root into its "
            "shell command"
        )


def test_preparation_publishes_each_rebuild_through_a_staging_file() -> None:
    """A rebuild must be built beside the archive and renamed over it."""
    tasks = shared_tasks()

    staging = find_yaml_task(tasks, STAGING_TASK)
    assert task_module(staging, "ansible.builtin.file").get("state") == "absent", (
        "a leftover staging file must be cleared before rebuilding"
    )

    build = find_yaml_task(tasks, BUILD_TASK)
    assert build.get("changed_when") is True, "a rebuild must report its change"
    assert task_module(build, "ansible.builtin.command").get("argv") == (
        "{{ item.build_command }}"
    ), "the archive must be built from its declared command"

    publish = find_yaml_task(tasks, PUBLISH_TASK)
    argv = task_module(publish, "ansible.builtin.command").get("argv")
    assert isinstance(argv, list), "the publication must use an argument vector"
    assert argv[:2] == ["mv", "-f"], "the staging file must be renamed over the archive"
    assert "{{ item.staging }}" in argv[2], "the rename must move the staging file"
    assert "{{ item.name }}" in argv[3], "the rename must publish the archive path"

    for task_name in (STAGING_TASK, BUILD_TASK, PUBLISH_TASK):
        task = find_yaml_task(tasks, task_name)
        assert task.get("when") == "item.name in infra_tools_fixture_stale_archives", (
            f"{task_name!r} must act only on a stale archive"
        )


def test_declared_archives_keep_their_paths_members_and_commands() -> None:
    """Both archives must keep their published names, members and toolchain."""
    tflint, conftest = archive_specs()
    assert (tflint.get("name"), conftest.get("name")) == (
        "tflint.zip",
        "conftest.tar.gz",
    ), "the published archive names must not change"
    assert (tflint.get("member"), conftest.get("member")) == ("tflint", "conftest"), (
        "the archive root members must keep their names"
    )
    assert tflint.get("staging") == "tflint.new.zip", (
        "the TFLint staging file must keep a .zip suffix so zip does not rename it"
    )
    assert conftest.get("staging") == "conftest.new.tar.gz", (
        "the Conftest staging file must keep its archive suffix"
    )


# The archive root every declared command reads and writes. Each command must
# derive it from this variable, so overriding the fixture root moves the whole
# archive contract with it rather than splitting it across two directories.
ROOT = "{{ infra_tools_fixture_root }}"


@pytest.mark.parametrize(
    ("archive_index", "key", "expected"),
    [
        (0, "member_command", ["unzip", "-p", f"{ROOT}/tflint.zip", "tflint"]),
        (1, "member_command", ["tar", "-xOzf", f"{ROOT}/conftest.tar.gz", "conftest"]),
        (
            0,
            "build_command",
            ["zip", "-j", f"{ROOT}/tflint.new.zip", f"{ROOT}/tflint"],
        ),
        (
            1,
            "build_command",
            ["tar", "-czf", f"{ROOT}/conftest.new.tar.gz", "-C", ROOT, "conftest"],
        ),
    ],
    ids=["tflint-read", "conftest-read", "tflint-build", "conftest-build"],
)
def test_declared_archive_commands_keep_their_existing_shape(
    archive_index: int, key: str, expected: list[str]
) -> None:
    """Each read and rebuild must keep the toolchain shape it already used."""
    archive = archive_specs()[archive_index]
    assert _commands(archive, key) == expected, (
        f"{archive.get('name')!r} must keep its declared {key}"
    )


def test_published_archives_supply_the_selected_checksums() -> None:
    """The converge fixture must serve the rebuilt archives' own checksums."""
    tasks = load_yaml_tasks(FIXTURE_ARCHIVES)
    stat = find_yaml_task(tasks, "Read the local fixture archive checksums")
    assert task_module(stat, "ansible.builtin.stat").get("checksum_algorithm") == (
        "sha256"
    ), "the selected checksums must be SHA-256 digests of the published archives"
    assert stat.get("loop") == ["tflint.zip", "conftest.tar.gz"], (
        "the helper must read both published archives"
    )

    select = find_yaml_task(tasks, "Select the checksummed local fixture releases")
    selected = task_module(select, "ansible.builtin.set_fact")
    assert selected.get("infra_tools_tflint_checksum") == (
        "sha256:{{ infra_tools_fixture_archives.results[0].stat.checksum }}"
    ), "TFLint must use the published archive's checksum"
    assert selected.get("infra_tools_conftest_checksum") == (
        "sha256:{{ infra_tools_fixture_archives.results[1].stat.checksum }}"
    ), "Conftest must use the published archive's checksum"
    assert selected.get("infra_tools_tflint_download_url") == (
        "file:///opt/infra-tools-fixture/tflint.zip"
    ), "TFLint must be served from the fixture archive"
    assert selected.get("infra_tools_conftest_download_url") == (
        "file:///opt/infra-tools-fixture/conftest.tar.gz"
    ), "Conftest must be served from the fixture archive"


def test_shared_preparation_is_the_only_source_of_the_archive_contract() -> None:
    """Both scenarios must share one preparation rather than duplicate it."""
    assert SHARED_PREPARE.is_file(), "the shared preparation must exist"
    assert archive_specs(), "the shared preparation must declare its archives"
