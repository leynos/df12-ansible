"""Example tests for the guard's pure building blocks.

These pin the path-pattern syntax, the deny-list and allowlist file formats,
the violation finder and the classifier on small handwritten cases. The
generated-tree properties live in ``test_public_boundary_properties.py`` and
the command line in ``test_public_boundary_cli.py``.
"""

from __future__ import annotations

import pytest
from public_boundary import classify, classify_paths, parse_lists
from public_boundary_fixtures import (
    ALPHA,
    BETA,
    DENYLIST,
    MANIFEST,
    PRIVATE_PATHS,
    SPLIT_PENDING,
)
from public_boundary_globs import matches_any, parse_path_list
from public_boundary_rules import (
    Violation,
    find_violations,
    parse_allowlist,
    parse_denylist,
)


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("docs/guide.md", "docs/guide.md", True),
        ("docs/guide.md", "docs/guide.mdx", False),
        ("docs/guide.md", "other/docs/guide.md", False),
        ("docs/*.md", "docs/guide.md", True),
        ("docs/*.md", "docs/nested/guide.md", False),
        ("docs/*", "docs/.hidden", True),
        ("docs/**", "docs/nested/deeper/guide.md", True),
        ("docs/**", "docs", False),
        ("docs/", "docs/nested/guide.md", True),
        ("docs/", "docs.md", False),
        ("**/guide.md", "guide.md", True),
        ("**/guide.md", "a/b/guide.md", True),
        ("a/**/z.txt", "a/z.txt", True),
        ("a/**/z.txt", "a/b/c/z.txt", True),
        ("file?.txt", "file1.txt", True),
        ("file?.txt", "file/.txt", False),
        ("a+b(1).txt", "a+b(1).txt", True),
        ("a+b(1).txt", "aab1.txt", False),
        ("/rooted.txt", "rooted.txt", True),
    ],
)
def test_path_pattern_syntax(pattern: str, path: str, *, expected: bool) -> None:
    """Patterns are anchored at the root and ``*`` never crosses a separator."""
    assert matches_any(path, parse_path_list(pattern)) is expected, (
        f"{pattern!r} against {path!r} must be {expected}"
    )


def test_path_lists_skip_comments_and_blank_lines() -> None:
    """A list file holds one pattern per line, with ``#`` comments."""
    patterns = parse_path_list("# heading\n\n  a.txt  \n# b.txt\n")

    assert [pattern.text for pattern in patterns] == ["a.txt"], (
        "only the uncommented, trimmed line must become a pattern"
    )


def test_path_lists_reject_negation() -> None:
    """Negation would make classification order-dependent, so it is refused."""
    with pytest.raises(ValueError, match="negat") as excinfo:
        parse_path_list("a.txt\n!b.txt\n")

    assert "line 2" in str(excinfo.value), "the error must name the offending line"


def test_denylist_assigns_each_pattern_the_class_above_it() -> None:
    """A ``# class:`` comment names every pattern until the next one."""
    patterns = parse_denylist(DENYLIST)

    assert [(pattern.label, pattern.regex.pattern) for pattern in patterns] == [
        ("alpha", "ZQX-ALPHA-[0-9]+"),
        ("beta", "ZQX-BETA"),
    ], "labels must follow the nearest preceding class comment"


def test_denylist_labels_patterns_before_any_class_as_unclassified() -> None:
    """A pattern with no class still reports, under a visible placeholder."""
    (pattern,) = parse_denylist("ZQX-ORPHAN\n")

    assert pattern.label == "unclassified", "orphan patterns must not be dropped"


def test_denylist_rejects_an_invalid_regular_expression() -> None:
    """A broken pattern must stop the gate rather than silently match nothing."""
    with pytest.raises(ValueError, match="line 2"):
        parse_denylist("# class: broken\n(unclosed\n")


def test_allowlist_requires_a_reason_for_every_entry() -> None:
    """The reason is mandatory and must say something."""
    entry = 'path = "pub/x.txt"\nclass = "alpha"\n'
    with pytest.raises(ValueError, match="reason"):
        parse_allowlist(f"[[allow]]\n{entry}")
    with pytest.raises(ValueError, match="reason"):
        parse_allowlist(f'[[allow]]\n{entry}reason = "   "\n')


@pytest.mark.parametrize("missing", ["path", "class"])
def test_allowlist_requires_a_path_and_a_class(missing: str) -> None:
    """An entry covers one path glob and one class, never a wildcard default."""
    fields = {"path": '"pub/x.txt"', "class": '"alpha"', "reason": '"fixture"'}
    del fields[missing]
    body = "".join(f"{key} = {value}\n" for key, value in fields.items())

    with pytest.raises(ValueError, match=missing):
        parse_allowlist(f"[[allow]]\n{body}")


def test_an_empty_allowlist_is_valid() -> None:
    """The allowlist starts empty, so an empty file must parse."""
    assert not parse_allowlist(""), "no entries means no exceptions"


def test_find_violations_reports_each_line_and_class_once() -> None:
    """A line is reported once per class, however often the pattern repeats."""
    text = f"clean\n{ALPHA} and {ALPHA} and {BETA}\nclean\n{BETA}\n"
    found = find_violations({"pub/a.txt": text}, parse_denylist(DENYLIST), ())

    summary = " ".join(f"{v.line}{v.label[0]}" for v in found)
    assert summary == "2a 2b 4b", (
        "findings must be one per (line, class), in line order; "
        "'2a' reads line 2, class alpha"
    )


def test_find_violations_scans_the_path_as_line_zero() -> None:
    """A private name in a file name leaks as surely as one in its body."""
    found = find_violations(
        {f"pub/{BETA}.txt": "clean\n"}, parse_denylist(DENYLIST), ()
    )

    assert found == [Violation(f"pub/{BETA}.txt", 0, "beta", BETA)], (
        "a path match must be reported at line 0"
    )


def test_find_violations_skips_the_content_of_undecodable_files() -> None:
    """Binary files cannot be read as lines, but their names are still checked."""
    found = find_violations({f"pub/{ALPHA}.bin": None}, parse_denylist(DENYLIST), ())

    assert [(v.line, v.label) for v in found] == [(0, "alpha")], (
        "only the path of an unreadable file may be scanned"
    )


def test_an_allowlist_entry_covers_one_class_on_matching_paths_only() -> None:
    """The exception must not widen to another class or another path."""
    allowlist = parse_allowlist(
        '[[allow]]\npath = "pub/ok/**"\nclass = "alpha"\nreason = "fixture"\n'
    )
    files = {
        "pub/ok/a.txt": f"{ALPHA} {BETA}\n",
        "pub/other/a.txt": f"{ALPHA}\n",
    }
    found = find_violations(files, parse_denylist(DENYLIST), allowlist)

    assert [(v.path, v.label) for v in found] == [
        ("pub/ok/a.txt", "beta"),
        ("pub/other/a.txt", "alpha"),
    ], "only alpha under pub/ok may be excused"


def test_classify_names_every_list_a_path_matches() -> None:
    """A path may match zero, one or several of the three lists."""
    lists = parse_lists(MANIFEST, PRIVATE_PATHS, SPLIT_PENDING)

    assert classify("pub/a.txt", lists) == ("public",), "pub/ is public-bound"
    assert classify("priv/a.txt", lists) == ("private",), "priv/ is private"
    assert classify("pend/a.txt", lists) == ("split-pending",), "pend/ is pending"
    assert not classify("stray.txt", lists), "an unlisted path matches nothing"


def test_totality_reports_unclassified_and_ambiguous_paths() -> None:
    """Every tracked path must match exactly one list, or the gate fails."""
    lists = parse_lists(MANIFEST + "priv/shared.txt\n", PRIVATE_PATHS, SPLIT_PENDING)
    paths = ["pub/a.txt", "priv/shared.txt", "stray.txt", "pend/a.txt"]

    result = classify_paths(paths, lists)

    assert result.unclassified == ["stray.txt"], "stray.txt matches no list"
    assert result.ambiguous == [("priv/shared.txt", ("public", "private"))], (
        "priv/shared.txt matches two lists and must name both"
    )
