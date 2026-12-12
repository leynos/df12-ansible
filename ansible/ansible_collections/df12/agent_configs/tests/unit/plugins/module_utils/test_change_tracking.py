"""Tests for change-set tracking and resource slug generation.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_change_tracking.py
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    assert_equal,
)


def test_change_set_tracks_unique_changed_paths_and_details() -> None:
    """ChangeSet should track unique changed paths and latest details."""
    changes = common.ChangeSet()

    changes.note(changed=False, path="/var/lib/test/ignored", ignored=True)
    changes.note(changed=True, path="/var/lib/test/a", reason="created")
    changes.note(changed=True, path="/var/lib/test/a")
    changes.note(changed=True, path="/var/lib/test/b", reason="updated")

    assert changes.changed is True, (
        f"changes.changed expected True, got {changes.changed}"
    )
    assert changes.paths == ["/var/lib/test/a", "/var/lib/test/b"], (
        f"changes.paths expected ['/var/lib/test/a', '/var/lib/test/b'], "
        f"got {changes.paths}"
    )
    assert changes.details == {"ignored": True, "reason": "updated"}, (
        "changes.details expected {'ignored': True, 'reason': 'updated'}, "
        f"got {changes.details}"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Release checklist", "release-checklist"),
        ("  ../Bad Name!!  ", "bad-name"),
        ("", "resource"),
    ],
)
def test_slugify_normalizes_resource_names(raw: str, expected: str) -> None:
    """Slugify should normalize display names into stable resource slugs."""
    assert_equal(
        common.slugify(raw), expected, "common.slugify should normalize resource name"
    )
