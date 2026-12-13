"""Structure of the CodeGraph alert rules and the metric contract they rely on.

``make rules-check`` runs promtool over the rules and its unit tests; these
tests pin what promtool cannot see: that every alert names a runbook that
exists, that every alert has a unit test, that no rule reads a series the
sampler does not publish, and that the ADR names every published family.

Run with::

    make test
"""

from __future__ import annotations

import operator
import re
import typing as typ

import pytest
import yaml
from codegraph_resources_support import sample
from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import pathlib

RULES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph.rules.yml"
)
RULE_TESTS = REPO_ROOT / "tests/prometheus/codegraph_rules_test.yml"
USERS_GUIDE = REPO_ROOT / "docs/users-guide.md"
ADR = REPO_ROOT / "docs/adrs/adr-0027-codegraph-telemetry-path.md"
SEVERITIES = {"warning", "critical"}
# Series another exporter publishes that a rule may read.
EXTERNAL_SERIES = {"node_textfile_mtime_seconds"}


def _alerts() -> list[dict[str, typ.Any]]:
    """Return every alerting rule in the file.

    Returns
    -------
    list[dict[str, typ.Any]]
        The rules that define an ``alert``.
    """
    document = yaml.safe_load(RULES.read_text())
    return [
        rule
        for group in document["groups"]
        for rule in group["rules"]
        if "alert" in rule
    ]


def _anchors() -> set[str]:
    """Return the users' guide's heading anchors as GitHub renders them.

    Returns
    -------
    set[str]
        Anchor slugs.
    """
    slugs = set()
    for line in USERS_GUIDE.read_text().splitlines():
        if re.match(r"#{1,6} ", line):
            title = line.lstrip("#").strip().lower()
            slugs.add(re.sub(r"[^a-z0-9 _-]", "", title).replace(" ", "-"))
    return slugs


ALERTS = _alerts()


@pytest.mark.parametrize("alert", ALERTS, ids=operator.itemgetter("alert"))
def test_every_alert_has_a_severity_a_summary_and_a_resolvable_runbook(
    alert: dict[str, typ.Any],
) -> None:
    """An operator paged by an alert can find what to do about it."""
    assert alert["labels"]["severity"] in SEVERITIES, "severity is warning or critical"
    annotations = alert["annotations"]
    assert annotations["summary"].strip(), "a summary is required"
    assert annotations["description"].strip(), "a description is required"
    runbook = annotations["runbook"]
    path, _, anchor = runbook.partition("#")
    assert path == "docs/users-guide.md", "runbooks live in the users' guide"
    assert anchor in _anchors(), f"{runbook} must name a heading in the users' guide"


@pytest.mark.parametrize("alert", ALERTS, ids=operator.itemgetter("alert"))
def test_every_alert_has_a_promtool_unit_test(alert: dict[str, typ.Any]) -> None:
    """A rule that was never asserted to fire is a rule that may never fire."""
    names = set(re.findall(r"alertname: (\w+)", RULE_TESTS.read_text()))
    assert alert["alert"] in names, f"{alert['alert']} needs a promtool test"


def test_every_series_a_rule_reads_is_one_the_sampler_publishes(
    tmp_path: pathlib.Path,
) -> None:
    """A rule over a renamed or misspelt series would silently never fire."""
    published = set(
        re.findall(r"^# TYPE (\w+) ", sample(tmp_path).read_text(), flags=re.MULTILINE)
    )
    for alert in ALERTS:
        read = set(re.findall(r"\b((?:codegraph|node)_\w+)", alert["expr"]))
        assert read <= published | EXTERNAL_SERIES, (
            f"{alert['alert']} reads {sorted(read - published - EXTERNAL_SERIES)}, "
            "which the sampler does not publish"
        )


def test_the_adr_names_every_published_family(tmp_path: pathlib.Path) -> None:
    """Adding a family means documenting it in ADR 0027."""
    published = re.findall(
        r"^# TYPE (\w+) ", sample(tmp_path).read_text(), flags=re.MULTILINE
    )
    adr = ADR.read_text()
    missing = [name for name in published if f"`{name}`" not in adr]
    assert not missing, f"ADR 0027 must name {missing}"
