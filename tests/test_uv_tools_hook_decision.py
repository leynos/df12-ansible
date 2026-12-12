"""Check the receipt-driven reinstall decision of the pinned hook.

The role decides whether to reinstall the post-turn quality hook from three
facts: what the uv receipt records, which console script it names, and what
that script is on disk. These tests render the role's own Jinja expressions, so
a weaker predicate fails here without a role run. The receipt, install-path and
script states are a small finite set that is covered deterministically with
``parametrize``; Hypothesis varies the commits, which are unbounded. Role-level
convergence is checked in ``test_uv_tools_hook_converge``.
"""

import base64
import itertools
import re
import typing as typ

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from hypothesis import given, settings
from hypothesis import strategies as st
from test_uv_tools_hook_pin import HOOK_NAME, HOOK_REPOSITORY, OTHER_REPOSITORY
from test_uv_tools_role import UV_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

SCRIPT = f"/home/op/.local/bin/{HOOK_NAME}"
COMMIT_RE = re.compile(r"[0-9a-f]{40}")

type Receipt = typ.Literal[
    "absent", "pinned", "other_rev", "other_repository", "unpinned"
]
type InstallPath = typ.Literal["valid", "missing", "other_name"]
type Script = typ.Literal["executable", "missing", "not_executable", "not_regular"]

RECEIPTS: tuple[Receipt, ...] = typ.get_args(Receipt.__value__)
INSTALL_PATHS: tuple[InstallPath, ...] = typ.get_args(InstallPath.__value__)
SCRIPTS: tuple[Script, ...] = typ.get_args(Script.__value__)
STATES = list(itertools.product(RECEIPTS, INSTALL_PATHS, SCRIPTS))
STATS: dict[Script, dict[str, bool]] = {
    "executable": {"exists": True, "isreg": True, "xusr": True},
    "missing": {"exists": False},
    "not_executable": {"exists": True, "isreg": True, "xusr": False},
    "not_regular": {"exists": True, "isreg": False, "xusr": True},
}
ENTRYPOINTS: dict[InstallPath, str] = {
    "valid": f'entrypoints = [{{ name = "{HOOK_NAME}", install-path = "{SCRIPT}" }}]',
    "missing": "",
    "other_name": 'entrypoints = [{ name = "x", install-path = "/home/op/.local/bin/x" }]',
}

# Valid by construction: exactly 40 lower-case hex digits.
commits = st.text(alphabet="0123456789abcdef", min_size=40, max_size=40)
_ODD_CHARACTERS = "0123456789abcdefABCDEFgx\n \t"
# Invalid by construction, one boundary at a time: a valid commit is the base,
# and each strategy breaks exactly one rule.
invalid_commits = st.one_of(
    commits.flatmap(lambda c: st.sampled_from([c[:39], c[:7], c + "0", c + "\n"])),
    commits.flatmap(
        lambda c: st.integers(0, 39).map(lambda i: c[:i] + "G" + c[i + 1 :])
    ),
    commits.flatmap(
        lambda c: st.integers(0, 39).map(lambda i: c[:i] + "A" + c[i + 1 :])
    ),
    st.text(alphabet=_ODD_CHARACTERS, max_size=45).filter(
        lambda s: not COMMIT_RE.fullmatch(s)
    ),
)


def _task_expression(task_name: str, fact: str) -> str:
    """Return the Jinja expression one role set_fact task assigns to ``fact``."""
    task = find_yaml_task(load_yaml_tasks(UV_TOOLS_TASKS), task_name)
    facts = typ.cast("dict[str, str]", task["ansible.builtin.set_fact"])
    return facts[fact]


def _receipt_text(
    receipt: Receipt, install_path: InstallPath, pinned: str, other: str
) -> str:
    """Build a receipt in the layout uv writes; an absent receipt reads as empty."""
    if receipt == "absent":
        return ""
    sources = {
        "pinned": f"{HOOK_REPOSITORY}?rev={pinned}",
        "other_rev": f"{HOOK_REPOSITORY}?rev={other}",
        "other_repository": f"{OTHER_REPOSITORY}?rev={pinned}",
        "unpinned": HOOK_REPOSITORY,
    }
    lines = [f'requirements = [{{ name = "{HOOK_NAME}", git = "{sources[receipt]}" }}]']
    entrypoint = ENTRYPOINTS[install_path]
    if entrypoint:
        lines.append(entrypoint)
    return "\n".join(lines) + "\n"


def _needs_install(
    state: tuple[Receipt, InstallPath, Script], pinned: str, other: str
) -> bool:
    """Render the role's two decision expressions for one host state."""
    receipt, install_path, script = state
    text = _receipt_text(receipt, install_path, pinned, other)
    variables: dict[str, object] = {
        "uv_tools_post_turn_hook_repository": HOOK_REPOSITORY,
        "uv_tools_post_turn_hook_rev": pinned,
        "uv_tools_hook_receipt": {
            "content": base64.b64encode(text.encode()).decode() if text else ""
        },
        "uv_tools_hook_receipt_text": text,
    }
    path = Templar(loader=DataLoader(), variables=variables).template(
        _task_expression(
            "Locate the console script recorded in the receipt",
            "uv_tools_hook_script_path",
        )
    )
    variables["uv_tools_hook_script_path"] = path
    if path:
        variables["uv_tools_hook_script"] = {"stat": STATS[script]}
    decision = Templar(loader=DataLoader(), variables=variables).template(
        _task_expression(
            "Decide whether the post-turn quality hook needs installing",
            "uv_tools_hook_needs_install",
        )
    )
    return str(decision).strip() == "True"


def _is_stale_or_broken(state: tuple[Receipt, InstallPath, Script]) -> bool:
    """State the policy independently of the Jinja that implements it."""
    receipt, install_path, script = state
    names_pin = receipt == "pinned"
    has_script = install_path == "valid" and receipt != "absent"
    return not names_pin or not has_script or script != "executable"


@pytest.mark.parametrize("state", STATES, ids=["-".join(s) for s in STATES])
@settings(max_examples=5, deadline=None)
@given(pinned=commits, other=commits)
def test_reinstall_happens_if_and_only_if_the_host_is_stale_or_broken(
    state: tuple[Receipt, InstallPath, Script], pinned: str, other: str
) -> None:
    """Decide a reinstall for every stale or broken state and for no other."""
    if other == pinned:
        other = pinned[:-1] + ("0" if pinned[-1] != "0" else "1")

    assert _needs_install(state, pinned, other) is _is_stale_or_broken(state), (
        f"the role's decision disagrees with the policy for {state}"
    )


def test_the_only_current_state_is_a_pinned_receipt_with_a_runnable_script() -> None:
    """Never reinstall a current host, and name the single state that is."""
    pinned, other = "a" * 40, "b" * 40
    current = [s for s in STATES if not _needs_install(s, pinned, other)]

    assert current == [("pinned", "valid", "executable")], (
        f"only a pinned receipt with a runnable script is current, got {current}"
    )


def _pin_check_accepts(rev: str) -> bool:
    """Render the role's first pin assertion for ``rev``."""
    task = find_yaml_task(
        load_yaml_tasks(UV_TOOLS_TASKS),
        "Require a pinned post-turn quality hook source",
    )
    condition = typ.cast("dict[str, list[str]]", task["ansible.builtin.assert"])[
        "that"
    ][0]
    templar = Templar(
        loader=DataLoader(), variables={"uv_tools_post_turn_hook_rev": rev}
    )
    # Evaluate the condition the way Ansible does for `assert`, as an `if` test:
    # `{{ }}` handles the pattern's backslashes differently.
    rendered = templar.template(
        "{% if " + condition + " %}True{% else %}False{% endif %}"
    )
    return str(rendered) == "True"


@settings(max_examples=50, deadline=None)
@given(rev=commits)
def test_pin_validation_accepts_every_full_lower_case_commit(rev: str) -> None:
    """Accept any 40-digit lower-case hex commit."""
    assert _pin_check_accepts(rev), f"a valid commit was rejected: {rev!r}"


@settings(max_examples=100, deadline=None)
@given(rev=invalid_commits)
def test_pin_validation_rejects_every_near_miss(rev: str) -> None:
    """Reject short, long, upper-case, non-hex and newline-terminated values."""
    assert not _pin_check_accepts(rev), f"an invalid pin was accepted: {rev!r}"


def test_role_never_asks_uv_to_remove_the_hook() -> None:
    """Keep uninstall out of the role's tasks, whatever the host state."""
    assert "uninstall" not in UV_TOOLS_TASKS.read_text(encoding="utf-8"), (
        "the role must replace the hook in place, never run uv tool uninstall"
    )
    hook_task = find_yaml_task(
        load_yaml_tasks(UV_TOOLS_TASKS), "Install the pinned post-turn quality hook"
    )
    module_args = typ.cast("dict[str, object]", hook_task["df12.packaging.uv_tool"])
    assert "state" not in module_args, (
        "the hook task must leave the module's default state, present"
    )
