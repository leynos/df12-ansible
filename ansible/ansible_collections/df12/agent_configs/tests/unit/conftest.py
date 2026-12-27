"""Run the df12.agent_configs unit tests without Hypothesis's per-example deadline.

The collection registers the profile itself, so that its tests behave the same
for somebody who has only the collection.
"""

from hypothesis import HealthCheck, settings

# Hypothesis fails an example that takes more than 200 ms of wall time, and a
# property whose inputs are slow to draw (HealthCheck.too_slow). On a loaded host
# both measure the load and not the code. Naming no parent keeps the other
# settings already in force, and the health checks already suppressed, such as
# those Hypothesis chooses on a CI host, stay suppressed.
settings.register_profile(
    "df12-ansible",
    deadline=None,
    suppress_health_check={
        *settings().suppress_health_check,
        HealthCheck.too_slow,
    },
)
settings.load_profile("df12-ansible")
