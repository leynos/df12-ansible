"""Tests for the fixture-only ``systemd-user`` PAM profile writer.

The user-manager bootstrap replaces the profile's password-expiry account
check so a container whose PAM stack cannot execute the setuid shadow helper
still starts the manager. These tests pin the two properties that keep the
fixture honest: the whole vendor session stack survives, and an image without
an account phase gets no stale override.

The writer is a fixture script, not an importable package, so it is loaded by
path from the support role's ``files`` directory.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_rocky10_bootstrap_contract import REPO_ROOT

WRITER_PATH = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles"
    / "molecule_support/files/relaxed_systemd_user_pam.py"
)
VENDOR_PROFILE = """\
# SPDX-License-Identifier: LGPL-2.1-or-later
account  sufficient pam_unix.so no_pass_expiry
account  include    system-auth

session  required   pam_selinux.so close
session  required   pam_loginuid.so
session  optional   pam_keyinit.so force revoke
session  required   pam_namespace.so
session  optional   pam_umask.so silent
session  include    system-auth
"""

# The spellings a vendor image may use for its account phase: PAM ignores
# leading whitespace, and a leading ``-`` marks a module whose absence is
# tolerated rather than a different phase.
ACCOUNT_DIRECTIVES = st.sampled_from([
    "account required pam_unix.so",
    "account sufficient pam_unix.so no_pass_expiry",
    "account include system-auth",
    "-account required pam_unix.so",
    "\t-account include system-auth",
    "   account optional pam_faildelay.so delay=2000000",
])
OTHER_DIRECTIVES = st.sampled_from([
    "# SPDX-License-Identifier: LGPL-2.1-or-later",
    "auth     required   pam_env.so",
    "password requisite  pam_pwquality.so try_first_pass",
    "session  required   pam_selinux.so close",
    "session  required   pam_loginuid.so",
    "session  optional   pam_keyinit.so force revoke",
    "session  required   pam_namespace.so",
    "session  include    system-auth",
    # A longer word spelled like the phase is not the phase.
    "accounting required pam_unix.so",
])
GENERATED_PROFILES = st.lists(
    st.one_of(ACCOUNT_DIRECTIVES, OTHER_DIRECTIVES), min_size=0, max_size=12
)


def _names_the_phase(line: str, phase: str) -> bool:
    """Return whether *line*'s first token names *phase*, optional or not."""
    tokens = line.split()
    return bool(tokens) and tokens[0].removeprefix("-") == phase


def _load_writer() -> ModuleType:
    """Load the support role's profile writer by path."""
    spec = importlib.util.spec_from_file_location(
        "relaxed_systemd_user_pam", WRITER_PATH
    )
    assert spec is not None, f"cannot load {WRITER_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None, f"{WRITER_PATH} has no loader"
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name="writer", scope="module")
def writer_fixture() -> ModuleType:
    """Return the loaded profile writer."""
    return _load_writer()


def test_the_account_phase_is_replaced_exactly_once(writer: ModuleType) -> None:
    """Both vendor account lines go; one permissive account line remains."""
    profile = writer.build_profile(VENDOR_PROFILE)
    assert profile is not None, "a vendor profile with an account phase is replaced"
    account_lines = [
        line for line in profile.splitlines() if line.startswith("account")
    ]

    assert account_lines == ["account sufficient pam_permit.so"], (
        "the overlay must carry exactly one account line"
    )


def test_the_vendor_session_stack_is_preserved_verbatim(writer: ModuleType) -> None:
    """Session registration and hardening behave as on a real host."""
    profile = writer.build_profile(VENDOR_PROFILE)
    assert profile is not None, "a vendor profile with an account phase is replaced"
    session_lines = [
        line for line in VENDOR_PROFILE.splitlines() if line.startswith("session")
    ]

    assert session_lines, "the vendor fixture must carry session lines"
    assert all(line in profile.splitlines() for line in session_lines), (
        "the overlay must keep every vendor session line unchanged"
    )


def test_a_profile_without_an_account_phase_needs_no_override(
    writer: ModuleType,
) -> None:
    """A future image that drops the account phase gets no stale overlay."""
    assert writer.build_profile("session required pam_loginuid.so\n") is None, (
        "an image without an account phase must not receive an override"
    )


@settings(max_examples=40, deadline=None)
@given(lines=GENERATED_PROFILES)
def test_generated_profiles_carry_one_account_phase(
    writer: ModuleType, lines: list[str]
) -> None:
    """Ordering, spacing and duplication never change what the overlay does.

    The overlay is a whole-file rewrite, so every input line has to fall on
    exactly one side of the rule: an account directive, in any spelling or
    repetition, is replaced once; everything else -- including the session
    stack the fixture depends on -- survives verbatim and in order. A profile
    with no account directive must still produce no override at all.
    """
    vendor_lines = [line for line in lines if not _names_the_phase(line, "account")]
    session_lines = [line for line in lines if _names_the_phase(line, "session")]

    profile = writer.build_profile("".join(f"{line}\n" for line in lines))

    if len(vendor_lines) == len(lines):
        assert profile is None, (
            "a generated profile with no account phase must need no override"
        )
        return
    assert profile is not None, "a generated profile with an account phase is replaced"
    result = profile.splitlines()
    assert profile.startswith(writer.HEADER), (
        "the generated override must open with the fixture header"
    )
    assert result.count(writer.REPLACEMENT) == 1, (
        "the replacement account line must be written exactly once"
    )
    assert [line for line in result if _names_the_phase(line, "account")] == [
        writer.REPLACEMENT
    ], "every generated account directive must be replaced, leaving one account line"
    assert [
        line for line in result if _names_the_phase(line, "session")
    ] == session_lines, (
        "the session stack must survive verbatim and in its original order"
    )
    assert result == [
        *writer.HEADER.rstrip("\n").splitlines(),
        writer.REPLACEMENT,
        *vendor_lines,
    ], "every non-account line must be kept verbatim and in order"


@pytest.mark.parametrize(
    "vendor_text",
    [
        "   account required pam_unix.so\n",
        "-account required pam_unix.so\n",
    ],
    ids=["padded", "optional-module"],
)
def test_a_normalized_account_directive_is_still_replaced(
    writer: ModuleType, vendor_text: str
) -> None:
    """A padded line, or one whose module is optional, still names the phase.

    PAM ignores leading whitespace, and a leading ``-`` marks a module whose
    absence is tolerated rather than a different phase, so neither form may
    escape the overlay.
    """
    profile = writer.build_profile(vendor_text)

    assert profile is not None, "a padded or optional account line is the account phase"
    assert "pam_unix.so" not in profile, (
        "the vendor account directive must not survive the overlay"
    )
    assert "account sufficient pam_permit.so" in profile.splitlines(), (
        "the permissive account line must replace the vendor directive"
    )


def test_a_longer_word_spelled_like_account_is_kept(writer: ModuleType) -> None:
    """The match is on a whole token, not a prefix of a longer word."""
    preserved = "accounting required pam_unix.so"

    profile = writer.build_profile(
        f"{preserved}\naccount required pam_unix.so\nsession required pam_loginuid.so\n"
    )

    assert profile is not None, "a genuine account line must still be replaced"
    assert preserved in profile.splitlines(), (
        "a word merely starting with 'account' must be preserved"
    )


def test_writing_refuses_an_overlay_path_that_is_a_link(
    writer: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``write_text`` would follow a link and edit a file the fixture does not own.

    ``is_file`` follows links, so a link to a regular file would pass a plain
    regular-file guard. The target must be left untouched and the writer must
    report a refusal.

    Both profiles are pinned: the vendor profile decides whether there is
    anything to write at all, and an image whose profile has no account phase
    makes the writer take the removal path, which legitimately succeeds. Only
    a pinned vendor profile makes this test specify the refusal rather than
    the runner's ``/usr/lib/pam.d/systemd-user``.
    """
    vendor = tmp_path / "vendor-systemd-user"
    vendor.write_text(VENDOR_PROFILE, encoding="utf-8")
    target = tmp_path / "pam-target"
    target.write_text("vendor\n", encoding="utf-8")
    overlay = tmp_path / "systemd-user"
    overlay.symlink_to(target)
    assert overlay.is_symlink(), "the fixture must present a link at the overlay path"
    monkeypatch.setattr(writer, "VENDOR_PROFILE", vendor)
    monkeypatch.setattr(writer, "OVERRIDE_PROFILE", overlay)

    exit_code = writer.main([])

    assert exit_code == 1, "a link at the overlay path must be refused"
    assert target.read_text(encoding="utf-8") == "vendor\n", (
        "the link's target must be left exactly as it was"
    )
    assert overlay.is_symlink(), "the refusal must not replace the link either"


def test_removing_deletes_the_link_and_leaves_its_target(
    writer: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removal restores the default profile without editing the link's target."""
    target = tmp_path / "pam-target"
    target.write_text("vendor\n", encoding="utf-8")
    overlay = tmp_path / "systemd-user"
    overlay.symlink_to(target)
    assert overlay.is_symlink(), "the fixture must present a link at the overlay path"
    monkeypatch.setattr(writer, "OVERRIDE_PROFILE", overlay)

    exit_code = writer.main(["--remove"])

    assert exit_code == 0, "removing a link must succeed"
    assert not overlay.is_symlink() and not overlay.exists(), (
        "the link itself must be gone"
    )
    assert target.read_text(encoding="utf-8") == "vendor\n", (
        "the link's target must survive the removal"
    )
