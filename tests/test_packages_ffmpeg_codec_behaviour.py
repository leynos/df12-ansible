"""Exercise the packages scenario's FFmpeg codec assertion.

``verify.yml`` parses the encoder and decoder listings and compares the names
against the fixture codec set. The structural contract in
``test_packages_scenario_contract.py`` pins the task, its predicates and its
expressions, but cannot show that those expressions reject an incomplete
listing. This module renders the production variable expressions and evaluates
every predicate with Ansible's own templar, so a complete listing passes while
a listing that omits a required codec, or a command that fails, does not. A
Hypothesis property covers generated listings whose descriptions also mention
codec names, which the parser must not mistake for codec entries.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, play_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES_VERIFY = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10/verify.yml"
)
ASSERT_TASK = "Assert FFmpeg and ffprobe provide the real-media fixture codecs"
FIXTURE_ENCODERS = ("mpeg4", "ppm", "rawvideo")
FIXTURE_DECODERS = ("mpeg4",)
EXTRA_CODECS = ("ffv1", "mjpeg", "bmp", "tiff")
ALL_CODECS = FIXTURE_ENCODERS + EXTRA_CODECS
NAME_EXPRESSIONS = (
    "packages_ffmpeg_encoder_names",
    "packages_ffmpeg_decoder_names",
    "packages_ffmpeg_missing_encoders",
    "packages_ffmpeg_missing_decoders",
)
FFPROBE_VERSION = "ffprobe version 7.1.5"


@dataclasses.dataclass(frozen=True, slots=True)
class CodecObservation:
    """One synthetic observation of the FFmpeg and ffprobe probes."""

    encoder_names: tuple[str, ...] = FIXTURE_ENCODERS
    decoder_names: tuple[str, ...] = FIXTURE_DECODERS
    encoder_mentions: tuple[str, ...] = ()
    decoder_mentions: tuple[str, ...] = ()
    encoder_rc: int = 0
    decoder_rc: int = 0
    ffprobe_rc: int = 0
    ffprobe_stdout: str = FFPROBE_VERSION


def _listing(*codecs: str, mentions: tuple[str, ...] = ()) -> str:
    """Return an FFmpeg codec listing that contains *codecs*.

    Parameters
    ----------
    *codecs : str
        Codec names to place at the start of each line.
    mentions : tuple[str, ...]
        Names to mention in the description text. The parser must read only
        the first token, so a mentioned name is not a codec entry.

    Returns
    -------
    str
        The listing, including the legend lines the real commands print.
    """
    lines = ["Encoders:", " V..... = Video", " A..... = Audio", " ------"]
    for index, codec in enumerate(codecs):
        mention = mentions[index % len(mentions)] if mentions else "synthetic"
        lines.append(f" V....D {codec:<20} {mention} wrapper (codec {codec})")
    return "\n".join(lines) + "\n"


def _render(expression: str, variables: dict[str, object]) -> object:
    """Render one production expression with Ansible's templar."""
    templar = Templar(loader=DataLoader(), variables=variables)
    return templar.template(expression)


def _task_contract() -> tuple[dict[str, object], dict[str, object]]:
    """Return the codec assertion's cells and its task variables."""
    task = find_yaml_task(play_tasks(PACKAGES_VERIFY), ASSERT_TASK)
    cells = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    variables = typ.cast("dict[str, object]", task["vars"])
    return cells, variables


def derive_codec_variables(observation: CodecObservation) -> dict[str, object]:
    """Render the production codec variables for one observation.

    Parameters
    ----------
    observation : CodecObservation
        The synthetic command results and listing descriptions.

    Returns
    -------
    dict[str, object]
        The registered results, the fixture lists and every derived variable,
        including the parsed names and the missing codec lists.
    """
    _cells, variables = _task_contract()
    context: dict[str, object] = {
        "packages_ffmpeg_encoders": {
            "rc": observation.encoder_rc,
            "stdout": _listing(
                *observation.encoder_names, mentions=observation.encoder_mentions
            ),
        },
        "packages_ffmpeg_decoders": {
            "rc": observation.decoder_rc,
            "stdout": _listing(
                *observation.decoder_names, mentions=observation.decoder_mentions
            ),
        },
        "packages_ffprobe_version": {
            "rc": observation.ffprobe_rc,
            "stdout": observation.ffprobe_stdout,
        },
        "packages_ffmpeg_fixture_encoders": variables[
            "packages_ffmpeg_fixture_encoders"
        ],
        "packages_ffmpeg_fixture_decoders": variables[
            "packages_ffmpeg_fixture_decoders"
        ],
    }
    # Each derived variable reads the ones before it, as Ansible resolves them
    # in the task's variable order.
    for name in NAME_EXPRESSIONS:
        context[name] = _render(str(variables[name]), context)
    return context


def evaluate_assertion(observation: CodecObservation) -> list[bool]:
    """Evaluate every production predicate against one observation.

    Parameters
    ----------
    observation : CodecObservation
        The synthetic command results to feed the assertion.

    Returns
    -------
    list[bool]
        One verdict per ``that`` predicate, in the play's order. The last two
        entries report a complete encoder set and a complete decoder set.
    """
    cells, _variables = _task_contract()
    context = derive_codec_variables(observation)
    predicates = typ.cast("list[str]", cells["that"])
    return [
        bool(_render(f"{{{{ {predicate} }}}}", context)) for predicate in predicates
    ]


def test_complete_listing_satisfies_every_predicate() -> None:
    """The pinned fixture codecs pass the assertion as shipped."""
    verdicts = evaluate_assertion(CodecObservation())

    assert all(verdicts), f"a complete listing must pass, got {verdicts!r}"


@pytest.mark.parametrize("missing_encoder", list(FIXTURE_ENCODERS))
def test_missing_fixture_encoder_fails_only_the_encoder_check(
    missing_encoder: str,
) -> None:
    """Removing any single fixture encoder fails the missing-encoder predicate."""
    observation = CodecObservation(
        encoder_names=tuple(
            name for name in FIXTURE_ENCODERS if name != missing_encoder
        )
    )

    verdicts = evaluate_assertion(observation)

    assert verdicts[-2] is False, (
        f"an encoder listing without {missing_encoder} must fail the "
        "missing-encoder check"
    )
    assert verdicts[-1] is True, "the decoder listing is still complete"
    assert not all(verdicts), "the assertion must reject an incomplete encoder set"


def test_missing_fixture_decoder_fails_only_the_decoder_check() -> None:
    """Dropping mpeg4 from the decoders fails the missing-decoder predicate."""
    observation = CodecObservation(decoder_names=("ppm",))

    verdicts = evaluate_assertion(observation)

    assert verdicts[-1] is False, (
        "a decoder listing without mpeg4 must fail the missing-decoder check"
    )
    assert verdicts[-2] is True, "the encoder listing is still complete"
    assert not all(verdicts), "the assertion must reject an incomplete decoder set"


@settings(max_examples=50, deadline=None)
@given(
    encoders=st.sets(st.sampled_from(ALL_CODECS)),
    decoders=st.sets(st.sampled_from(ALL_CODECS)),
    mentions=st.lists(st.sampled_from(ALL_CODECS), max_size=4),
)
def test_missing_codec_lists_match_the_parsed_first_tokens(
    encoders: set[str],
    decoders: set[str],
    mentions: list[str],
) -> None:
    """Generated listings yield exactly the fixture names they omit."""
    observation = CodecObservation(
        encoder_names=tuple(sorted(encoders)),
        decoder_names=tuple(sorted(decoders)),
        encoder_mentions=tuple(mentions),
        decoder_mentions=tuple(mentions),
    )

    context = derive_codec_variables(observation)

    assert set(typ.cast("list[str]", context["packages_ffmpeg_encoder_names"])) == (
        encoders | {"="}
    ), "the parser must take codec names from the first token, not descriptions"
    expected_missing_encoders = {
        name for name in FIXTURE_ENCODERS if name not in encoders
    }
    # Ansible's ``difference`` is set-based, so it promises membership, not
    # order; the play only reads the list's length.
    assert (
        set(typ.cast("list[str]", context["packages_ffmpeg_missing_encoders"]))
        == expected_missing_encoders
    ), "the missing-encoder list must be the fixture set minus the parsed names"
    expected_missing_decoders = {
        name for name in FIXTURE_DECODERS if name not in decoders
    }
    assert (
        set(typ.cast("list[str]", context["packages_ffmpeg_missing_decoders"]))
        == expected_missing_decoders
    ), "the missing-decoder list must be the fixture set minus the parsed names"
    verdicts = evaluate_assertion(observation)
    assert verdicts[-2] is (not expected_missing_encoders), (
        "the missing-encoder predicate must agree with the derived list"
    )
    assert verdicts[-1] is (not expected_missing_decoders), (
        "the missing-decoder predicate must agree with the derived list"
    )


def test_failed_ffmpeg_command_fails_the_assertion() -> None:
    """A non-zero encoder command fails even when its output lists every codec."""
    observation = CodecObservation(encoder_rc=1)

    verdicts = evaluate_assertion(observation)

    assert verdicts[0] is False, "a non-zero encoder command must fail the assertion"
    assert not all(verdicts), "the assertion must not accept a failed command"


def test_failed_ffprobe_command_fails_the_assertion() -> None:
    """A failed ffprobe command fails the assertion."""
    observation = CodecObservation(ffprobe_rc=1)

    verdicts = evaluate_assertion(observation)

    assert verdicts[2] is False, "a non-zero ffprobe command must fail the assertion"
    assert not all(verdicts), "the assertion must not accept a failed ffprobe"


def test_ffprobe_output_must_report_a_version() -> None:
    """A successful exit without version text is not proof the binary works."""
    observation = CodecObservation(ffprobe_stdout="")

    verdicts = evaluate_assertion(observation)

    assert verdicts[3] is False, "empty ffprobe output must fail the version check"
    assert not all(verdicts), "the assertion must require ffprobe version text"
