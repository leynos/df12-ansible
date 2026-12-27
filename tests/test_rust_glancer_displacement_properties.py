"""Property tests for the displacement record, rollback and the classifier.

The rules are small but their input space is not: any mix of plugin entries
with any values, across repeated runs. Generated entries check that the record
never loses what the user had and that rollback never touches anything else.
"""

from __future__ import annotations

import json
import typing as typ

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rust_glancer_expression_support import (
    ANALYZER_PLUGINS,
    GLANCER,
    displacement_record,
    plugin_states,
    rollback_plan,
)
from rust_lsp_plugins_support import (
    PYTHON,
    RUST,
    load_helper,
    write_json,
    write_settings,
)

PROFILE = settings(
    max_examples=40,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
PLUGIN_IDS = st.sampled_from([
    *ANALYZER_PLUGINS,
    "rust-tools@third",
    "other@third",
    "x@y",
    GLANCER,
])
# What a user may write: true, false, null, or an array of version constraints.
VALUES = st.one_of(
    st.just(True),
    st.just(False),
    st.none(),
    st.lists(
        st.text("0123456789.<>=^", min_size=1, max_size=6), min_size=1, max_size=2
    ),
)
ENTRIES = st.dictionaries(PLUGIN_IDS, VALUES, max_size=6)


@PROFILE
@given(entries=ENTRIES)
def test_the_record_is_json_and_covers_every_configured_identifier(
    entries: dict[str, object],
) -> None:
    """The record can be written, and names the identifiers the role switches off.

    Parameters
    ----------
    entries : dict[str, object]
        The ``enabledPlugins`` map the user starts with.
    """
    record = displacement_record(entries, None)

    assert json.loads(json.dumps(record)) == record, "the record must survive JSON"
    assert set(ANALYZER_PLUGINS) <= set(record), "configured identifiers are recorded"
    assert GLANCER not in record, "the plugin the role enables is never recorded"


@PROFILE
@given(entries=ENTRIES)
def test_a_second_displacement_changes_nothing(entries: dict[str, object]) -> None:
    """After the role has switched entries off, running it again keeps the record.

    Parameters
    ----------
    entries : dict[str, object]
        The ``enabledPlugins`` map the user starts with.
    """
    first = displacement_record(entries, None)
    switched_off = {**entries, **dict.fromkeys(first, False)}

    assert displacement_record(switched_off, first) == first, (
        "recorded states must never be overwritten by the role's own edit"
    )


@PROFILE
@given(entries=ENTRIES)
def test_rollback_after_displacement_restores_exactly_what_was_enabled(
    entries: dict[str, object],
) -> None:
    """Enabled entries return as written, absent ones are removed, none else move.

    Parameters
    ----------
    entries : dict[str, object]
        The ``enabledPlugins`` map the user starts with.
    """
    record = displacement_record(entries, None)
    switched_off = {**entries, **dict.fromkeys(record, False)}
    states = plugin_states(entries)

    plan = {item["id"]: item for item in rollback_plan(switched_off, record)}

    for plugin_id in record:
        before = states.get(plugin_id, "absent")
        match before:
            case "enabled":
                assert plan[plugin_id]["value"] == entries[plugin_id], (
                    f"{plugin_id} must come back as the user wrote it"
                )
            case "absent":
                assert plan[plugin_id]["before"] == "absent", (
                    f"{plugin_id} was never there, so it is removed"
                )
            case _:
                assert plugin_id not in plan, f"{plugin_id} was the user's own disable"
    assert set(plan) <= set(record), "rollback touches nothing the role did not record"


@PROFILE
@given(entries=ENTRIES, changed=PLUGIN_IDS)
def test_rollback_keeps_an_entry_the_user_changed_since(
    entries: dict[str, object], changed: str
) -> None:
    """An entry that no longer reads false is not restored.

    Parameters
    ----------
    entries : dict[str, object]
        The ``enabledPlugins`` map the user starts with.
    changed : str
        The identifier the user has changed since.
    """
    record = displacement_record(entries, None)
    now = {**dict.fromkeys(record, False), changed: True}

    assert changed not in {item["id"] for item in rollback_plan(now, record)}, (
        "a change the user made since must be kept"
    )


@PROFILE
@given(
    declared=st.sampled_from(["rust", "python", "none"]),
    layout=st.sampled_from(["local", "remote", "missing"]),
)
def test_classify_never_reports_other_without_reading_the_plugin_files(
    tmp_path_factory: object, declared: str, layout: str
) -> None:
    """A plugin is other only when its entry and its own files were both read.

    Parameters
    ----------
    tmp_path_factory : object
        Pytest's factory, so each generated case has its own directory.
    declared : str
        Which language the plugin declares, if any.
    layout : str
        Where the plugin's own files are.
    """
    base = typ.cast("typ.Any", tmp_path_factory).mktemp("classify")
    helper = load_helper()
    servers = {"rust": RUST, "python": PYTHON}.get(declared)
    entry: dict[str, object] = {"name": "p"}
    match layout:
        case "local":
            entry["source"] = "./p"
            (base / "m/p").mkdir(parents=True)
        case "remote":
            entry["source"] = {"source": "github", "repo": "x/y"}
        case _:
            entry["source"] = "./p"
    if servers is not None:
        entry["lspServers"] = servers
    write_json(
        base / "m/.claude-plugin/marketplace.json", {"name": "m", "plugins": [entry]}
    )
    settings_file = write_settings(
        base,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(base / "m")}}
        },
    )

    report = helper.classify(base, [settings_file], frozenset())

    buckets = [report["serving_rust"], report["other"], report["unidentified"]]
    assert sum(len(bucket) for bucket in buckets) == 1, "exactly one bucket holds it"
    if declared == "rust":
        assert report["serving_rust"] == ["p@m"], "a declared Rust server is found"
    elif layout != "local":
        assert report["unidentified"] == ["p@m"], (
            "a plugin whose own files were not read must be unidentified"
        )
    else:
        assert report["other"] == ["p@m"], "a fully read plugin with no Rust is other"
