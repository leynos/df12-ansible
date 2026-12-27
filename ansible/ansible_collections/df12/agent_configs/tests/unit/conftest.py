"""Run the df12.agent_configs unit tests without Hypothesis's per-example deadline.

The collection registers the profile itself, so that its tests behave the same
for somebody who has only the collection.
"""

from hypothesis import settings

# Hypothesis fails an example that takes more than 200 ms of wall time, which on
# a loaded host measures the load and not the code. Naming no parent keeps the
# settings already in force, such as those Hypothesis chooses on a CI host.
settings.register_profile("df12-ansible", deadline=None)
settings.load_profile("df12-ansible")
